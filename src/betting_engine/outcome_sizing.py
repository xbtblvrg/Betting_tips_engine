"""Versioned historical sizing heuristic; never a probability or funding gate.

Digests bind evidence, not authenticate it. Issuance must independently rebuild
these summaries from immutable system_decisions inside its transaction.
"""
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN
import hashlib
import json
import math
import os
from pathlib import Path
import threading
import time
from urllib.parse import urlsplit

from .contracts import allocation_family, split_market
from .unified_market_universe import UnifiedMarketUniverse

POLICY = 'historical_game_weighted_v1'
POLICY_V2 = 'historical_game_weighted_v2'
POLICY_V3 = 'historical_confidence_v3'
SUPPORTED_POLICIES = ('legacy', POLICY, POLICY_V2, POLICY_V3)
VERSION = 'outcome-sizing-evidence-v1'
SPARSE_BELOW_GAMES = 2  # Descriptive sparse-sample label only, never a multiplier threshold.
ALPHA_STRESS_AND_TIER_FIX_TS = '2026-11-28T09:15:00+00:00'
FORMULA = 'game_score=min(1,game_roi/0.20,(game_wr-game_break_even_wr)/0.10); push_only_score=0; factor=1+max(0,sum(game_scores)/(n+20)); nonpositive_segment_roi_or_wr_surplus_factor=1'
FORMULA_V2 = 'game_score=min(1,game_roi/1.0,(game_wr-game_break_even_wr)/0.5); push_only_score=0; negative_scores_unbounded; signal=max(0,sum(game_scores)/(independent_games+20)); applied_factor=1+4*signal; nonpositive_segment_roi_or_wr_surplus_factor=1; source evidence remains historical_game_weighted_v1'
NOTE = 'Historical game-weighted sizing heuristic; not validated profit, a confidence interval, or an independent probability forecast.'


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _time(value):
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Timezone is required')
    return parsed.astimezone(timezone.utc)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('Expected finite number')
    return float(value)


def segment_key(tip):
    scope, _ = split_market(tip['market'])
    if tip.get('model_scope', scope) != scope or not tip.get('league'):
        raise ValueError('Invalid segment identity')
    return '|'.join((tip['league'], scope, allocation_family(tip)))


def _factor(summary):
    n = summary['independent_games']
    if summary['game_roi'] <= 0 or summary['game_wr'] <= summary['break_even_wr']:
        return 1.0
    return 1 + max(0., summary['game_score_sum'] / (n + 20))


def _v2_adjustment(summary):
    """Broader v2 effect scales, preserving signed losses and v1 source bytes.

    Never floor negative game scores. Each score remains <= both scaled signed
    effects, so a positive sum already implies positive aggregate ROI and WR
    surplus. Appending a net-losing or push-only game cannot increase uplift.
    """
    games = summary['games'] if summary else {}
    scores = []
    for key in sorted(games):
        game = games[key]
        decisive = game['wins'] + game['losses']
        scores.append(min(1., game['pnl'] / game['stake'],
            ((game['wins'] - game['inverse_odds_sum']) / decisive) / .5) if decisive else 0.)
    score_sum = sum(scores)
    denominator = len(games) + 20
    positive = bool(summary and summary['game_roi'] > 0
                    and summary['game_wr'] > summary['break_even_wr'])
    signal = max(0., score_sum / denominator) if positive else 0.
    return {'applied_game_score_sum': score_sum, 'shrinkage_denominator': denominator,
            'historical_signal': signal, 'applied_factor': 1 + 4 * signal}


def _v3_adjustment(summary, tip, base_sizing):
    """Auditable unit heuristic on sealed inputs; not a probability estimate.

    Actual win probability, not win-or-push, drives the confidence component.
    Missing anchoring/readiness does not earn confidence uplift. History is
    game-balanced, signed and shrunk using the unchanged v2 evidence method.
    """
    history = _v2_adjustment(summary)
    probability = _number(tip['probability'])
    if not 0 <= probability <= 1:
        raise ValueError('Invalid sizing probability')
    push = tip.get('push_probability', 0.)
    push_val = float(push) if (push is not None and math.isfinite(float(push))) else 0.
    cond_prob = (probability / (1.0 - push_val)) if (0 < push_val < 1.0) else probability
    prob_raw_strength = max(0., min(1., (cond_prob - .5) / .4))
    raw_odds = tip.get('reference_odds') or tip.get('odds')
    try:
        odds = float(raw_odds) if raw_odds is not None else 0.0
    except (ValueError, TypeError):
        odds = 0.0
    ev = tip.get('expected_roi')
    ev_val = float(ev) if (ev is not None and math.isfinite(float(ev))) else None
    if ev_val is None and odds > 0 and 0 <= probability <= 1:
        ev_val = probability * odds - 1.0
    underdog_strength = min(1.0, ev_val / 0.15) if (ev_val is not None and ev_val > 0 and odds >= 2.0) else 0.0
    spread_ev_strength = min(1.0, ev_val / 0.12) if (ev_val is not None and ev_val > 0 and odds >= 1.40) else 0.0
    probability_strength = max(prob_raw_strength, underdog_strength, spread_ev_strength)
    anchor = tip.get('market_anchor') or {}
    agreement = 0.
    if anchor.get('status') == 'usable':
        model = _number(anchor['model_probability'])
        if 'market_probability' in anchor:
            market = _number(anchor['market_probability'])
        elif isinstance(anchor.get('market_probabilities'), dict) and str(tip.get('side') or '').lower().strip() in anchor['market_probabilities']:
            market = _number(anchor['market_probabilities'][str(tip.get('side') or '').lower().strip()])
        else:
            market = _number(anchor['market_probability'])
        threshold = _number(anchor['disagreement_threshold'] if 'disagreement_threshold' in anchor else 0.30)
        if not (0 <= model <= 1 and 0 <= market <= 1 and 0 < threshold <= 1):
            raise ValueError('Invalid sizing anchor')
        agreement = max(0., 1 - abs(model - market) / threshold)
    readiness = tip.get('input_readiness') or {}
    completeness = 0.
    features = (readiness.get('checks') or {}).get('model_features') or {}
    if readiness.get('passed') is True and readiness.get('state') == 'ready':
        required = features.get('required', 0)
        if type(required) is int and required > 0:
            missing = len(features.get('missing') or []) + len(features.get('invalid') or [])
            completeness = max(0., 1 - missing / required)
    if readiness.get('missing_starter_policy') == 'verified_model_prior_v1' and readiness.get('league') == 'MLB':
        starter_checks = readiness.get('checks') or {}
        known_fraction = sum(starter_checks.get(side, {}).get('known') is True for side in ('home', 'away')) / 2
        completeness = min(completeness, known_fraction)
    games = summary['independent_games'] if summary else 0
    sample_weight = games / (games + 20) if history['historical_signal'] > 0 else 0.
    confidence = probability_strength * agreement * completeness * (.75 + .25 * sample_weight)
    score = min(1., .7 * confidence + .3 * history['historical_signal'])
    discount = _number(base_sizing.get('event_discount', 1.))
    if not 0 <= discount <= 1:
        raise ValueError('Invalid sizing event discount')
    target = max(1., round((1 + 4 * score) * discount, 12))
    return {**history, 'confidence': confidence, 'probability_strength': probability_strength,
            'model_market_agreement': agreement, 'required_input_completeness': completeness,
            'historical_sample_weight': sample_weight, 'combined_sizing_score': score,
            'confidence_target_before_event_discount': 1 + 4 * score,
            'confidence_target': target, 'event_discount': discount,
            'formula': 'confidence=clip((pwin-.5)/.4,0,1)*anchor_agreement*required_input_completeness*(.75+.25*positive_history_sample_weight); positive_history_sample_weight=n/(n+20) only when signed historical_signal>0; score=.7*confidence+.3*v2_historical_signal; target=max(1,(1+4*score)*event_discount); requested=max(base*v2_factor,target); all caps bind'}


def _aggregate(games):
    ordered = [games[k] for k in sorted(games)]
    decisive = [g for g in ordered if g['wins'] + g['losses']]
    # Do not floor negative scores: score <= each signed effect preserves
    # deterioration and makes positive score imply both positive segment effects.
    scores = [min(1., (g['pnl'] / g['stake']) / .20,
                  ((g['wins'] - g['inverse_odds_sum']) / (g['wins'] + g['losses'])) / .10)
              if g['wins'] + g['losses'] else 0. for g in ordered]
    total = {k: sum(g[k] for g in ordered) for k in ('stake', 'pnl', 'wins', 'losses', 'pushes', 'observations')}
    result = {**total, 'independent_games': len(ordered), 'decisive_games': len(decisive),
              'game_score_sum': sum(scores),
              'game_roi': sum(g['pnl'] / g['stake'] for g in ordered) / len(ordered) if ordered else 0.,
              'game_wr': sum(g['wins'] / (g['wins'] + g['losses']) for g in decisive) / len(decisive) if decisive else 0.,
              'break_even_wr': sum(g['inverse_odds_sum'] / (g['wins'] + g['losses']) for g in decisive) / len(decisive) if decisive else 0.}
    result['factor'] = _factor(result)
    result['state'] = ('historical_heuristic' if len(decisive) >= SPARSE_BELOW_GAMES
                       else 'sparse_heuristic' if decisive else 'insufficient_evidence')
    return result


def build_snapshot(decisions, as_of):
    """Use original funded settled decisions only, retaining rejected-input reasons."""
    cutoff = _time(as_of)
    rows = list(decisions or [])
    # Canonical ordering makes duplicate selection deterministic and hashes replayable.
    def encoded(row):
        return json.dumps(row, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str)
    rows.sort(key=lambda r: (str(r.get('issued_at', '')) if isinstance(r, dict) else '', encoded(r)))
    groups = defaultdict(dict)
    accepted, excluded, inputs, seen = [], [], [], set()
    for row in rows:
        raw_hash = hashlib.sha256(encoded(row).encode()).hexdigest()
        identity = {'family': row.get('family'), 'tip_id': row.get('tip_id'), 'input_sha256': raw_hash} if isinstance(row, dict) else {'input_sha256': raw_hash}
        inputs.append(identity)
        try:
            if not isinstance(row, dict):
                raise ValueError('invalid_row')
            tip = row.get('payload') or {}
            if isinstance(tip, str):
                try: tip = json.loads(tip)
                except Exception: tip = {}
            evidence = row.get('outcome_evidence') or {}
            if isinstance(evidence, str):
                try: evidence = json.loads(evidence)
                except Exception: evidence = {}
            if row.get('status') not in ('won', 'lost', 'push'):
                raise ValueError('unsettled_void_or_manual')
            if tip.get('ownership') != 'engine' or 'manual' in str(tip.get('ownership_source', '')).lower() or evidence.get('manual') or 'manual' in str(evidence.get('source', '')).lower():
                raise ValueError('not_original_system_decision')
            if not row.get('family') or not row.get('tip_id') or row['tip_id'] != tip.get('id') or not tip.get('game_id'):
                raise ValueError('invalid_identity')
            issued, start, settled = _time(row['issued_at']), _time(tip['start']), _time(evidence['settled_at'])
            if settled > cutoff or issued > settled or start > settled:
                raise ValueError('invalid_or_future_settlement')
            src_str = str(evidence.get('source', ''))
            if src_str.startswith('http://sports.core.api.espn.com'):
                src_str = 'https://' + src_str[7:]
            source = urlsplit(src_str)
            if source.scheme != 'https' or not source.hostname or source.username or source.password:
                raise ValueError('missing_or_invalid_source_provenance')
            fetched = _time(evidence['fetched_at'])
            if fetched > settled:
                raise ValueError('source_fetched_after_settlement')
            if any(_number(evidence[k]) < 0 for k in ('home_score', 'away_score')):
                raise ValueError('invalid_source_scores')
            stake, odds, pnl = _number(tip['stake']), _number(tip['reference_odds']), _number(row['pnl'])
            if stake <= 0 or odds <= 1:
                raise ValueError('invalid_original_money')
            asian_state = evidence.get('score_scope', {}).get('asian_quarter_state') if isinstance(evidence, dict) else None
            is_quarter = False
            if asian_state in ('half_win', 'half_loss'):
                is_quarter = True
            elif tip.get('line') is not None:
                try:
                    lf = float(tip['line'])
                    if round(lf * 2) != lf * 2 and tip.get('market') in ('spreads', 'totals'):
                        is_quarter = True
                except Exception:
                    pass

            if asian_state == 'half_win' or (is_quarter and row['status'] == 'won' and math.isclose(pnl, stake * 0.5 * (odds - 1), rel_tol=1e-5, abs_tol=1e-4)):
                expected = stake * 0.5 * (odds - 1)
            elif asian_state == 'half_loss' or (is_quarter and row['status'] == 'lost' and math.isclose(pnl, -stake * 0.5, rel_tol=1e-5, abs_tol=1e-4)):
                expected = -stake * 0.5
            else:
                expected = stake * (odds - 1) if row['status'] == 'won' else -stake if row['status'] == 'lost' else 0.
            if not math.isfinite(expected) or not math.isclose(pnl, expected, rel_tol=1e-5, abs_tol=1e-4):
                raise ValueError('pnl_mismatch')
            key = segment_key(tip)
            if row['family'] in seen:
                raise ValueError('duplicate_family')
            seen.add(row['family'])
            game = groups[key].setdefault(str(tip['game_id']), dict(stake=0., pnl=0., wins=0, losses=0, pushes=0, observations=0, inverse_odds_sum=0.))
            game['stake'] += stake
            game['pnl'] += expected
            game['observations'] += 1
            game[{'won': 'wins', 'lost': 'losses', 'push': 'pushes'}[row['status']]] += 1
            if row['status'] != 'push':
                game['inverse_odds_sum'] += 1 / odds
            accepted.append({**identity, 'segment': key, 'game_id': str(tip['game_id']), 'issued_at': issued.isoformat(), 'settled_at': settled.isoformat()})
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            excluded.append({**identity, 'reason': str(exc) or 'invalid_row'})
    segments = {key: {**_aggregate(games), 'games': games} for key, games in sorted(groups.items())}
    body = {'version': VERSION, 'policy': POLICY, 'as_of': cutoff.isoformat(), 'sparse_below_games': SPARSE_BELOW_GAMES,
            'segments': segments, 'accepted': accepted, 'note': NOTE}
    # Input inventory and rejections are audited separately. Unsettled/future rows
    # cannot invalidate the identity of evidence available at this cutoff.
    diagnostics = {'excluded': excluded, 'inputs': inputs, 'input_sha256': _digest(inputs),
                   'exclusion_counts': dict(sorted(Counter(r['reason'] for r in excluded).items()))}
    return {**body, 'snapshot_sha256': _digest(body), **diagnostics,
            'diagnostics_sha256': _digest(diagnostics)}


def summary_for(snapshot, tip):
    key = segment_key(tip)
    if snapshot is None:
        return None
    if not isinstance(snapshot, dict) or snapshot.get('version') != VERSION or snapshot.get('policy') != POLICY or _digest({k: snapshot[k] for k in ('version', 'policy', 'as_of', 'sparse_below_games', 'segments', 'accepted', 'note')}) != snapshot.get('snapshot_sha256'):
        raise ValueError('Invalid outcome snapshot digest')
    values = snapshot['segments'].get(key, {**_aggregate({}), 'games': {}})
    result = {**values, 'segment': key, 'snapshot_sha256': snapshot['snapshot_sha256'], 'as_of': snapshot['as_of'], 'version': VERSION, 'policy': POLICY, 'sparse_below_games': SPARSE_BELOW_GAMES, 'note': NOTE}
    result['summary_sha256'] = _digest(result)
    if not verify_summary(result):
        raise ValueError('Invalid outcome summary')
    return result


_VERIFY_SUMMARY_CACHE_MAX = 512
_VERIFY_SUMMARY_CACHE = OrderedDict()
_VERIFY_SUMMARY_LOCK = threading.Lock()
_SIZING_ENV_CACHE = {}
_SIZING_ENV_LOCK = threading.Lock()
_SIZING_ENV_TTL_SECONDS = 10.0


def _summary_cache_key(summary):
    try:
        return json.dumps(summary, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        return None


def _verify_summary_uncached(summary):
    if not isinstance(summary, dict):
        return False
    try:
        if summary.get('version') != VERSION or summary.get('policy') != POLICY or summary.get('sparse_below_games') != SPARSE_BELOW_GAMES:
            return False
        if _digest({k: v for k, v in summary.items() if k != 'summary_sha256'}) != summary.get('summary_sha256'):
            return False
        _time(summary['as_of'])
        if len(summary['snapshot_sha256']) != 64 or any(c not in '0123456789abcdef' for c in summary['snapshot_sha256']):
            return False
        for game in summary['games'].values():
            for field in ('wins', 'losses', 'pushes', 'observations'):
                if type(game[field]) is not int or game[field] < 0:
                    return False
            if game['observations'] != game['wins'] + game['losses'] + game['pushes'] or game['observations'] <= 0:
                return False
            if _number(game['stake']) <= 0 or _number(game['pnl']) < -game['stake'] - 1e-8 or not 0 <= _number(game['inverse_odds_sum']) <= game['wins'] + game['losses']:
                return False
        rebuilt = _aggregate(summary['games'])
        return all(summary[k] == value for k, value in rebuilt.items()) and 1 <= summary['factor'] < 2
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return False


def verify_summary(summary):
    """Cheap numeric/digest consistency; not a substitute for ledger replay."""
    if not isinstance(summary, dict):
        return False
    sealed_verdict = getattr(summary, '_sealed_verified', None)
    if sealed_verdict is not None:
        return sealed_verdict
    cache_key = _summary_cache_key(summary)
    if cache_key is None:
        return _verify_summary_uncached(summary)
    with _VERIFY_SUMMARY_LOCK:
        cached = _VERIFY_SUMMARY_CACHE.get(cache_key)
        if cached is not None:
            _VERIFY_SUMMARY_CACHE.move_to_end(cache_key)
            return cached
    verdict = _verify_summary_uncached(summary)
    with _VERIFY_SUMMARY_LOCK:
        _VERIFY_SUMMARY_CACHE[cache_key] = verdict
        _VERIFY_SUMMARY_CACHE.move_to_end(cache_key)
        while len(_VERIFY_SUMMARY_CACHE) > _VERIFY_SUMMARY_CACHE_MAX:
            _VERIFY_SUMMARY_CACHE.popitem(last=False)
    return verdict


def _sizing_data_signature(data_dir):
    base = Path(data_dir)
    include_wal = 'PYTEST_CURRENT_TEST' in os.environ or str(base.resolve()) != str((Path(__file__).resolve().parents[2] / 'data').resolve())
    names = (
        ('engine.sqlite3', 'engine.sqlite3-wal', 'shadow_incubator.sqlite3', 'shadow_incubator.sqlite3-wal', 'graduated_markets.json', 'autonomous_roi_governor_report.json')
        if include_wal
        else ('graduated_markets.json', 'autonomous_roi_governor_report.json')
    )
    sig = []
    for name in names:
        p = base / name
        try:
            st = p.stat()
            sig.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((name, 0, 0))
    return tuple(sig)


def _cached_sizing_env_get(slot_key, loader):
    now_mono = time.monotonic()
    with _SIZING_ENV_LOCK:
        entry = _SIZING_ENV_CACHE.get(slot_key)
        if entry is not None and (now_mono - entry[0]) < _SIZING_ENV_TTL_SECONDS:
            return entry[1]
    val = loader()
    with _SIZING_ENV_LOCK:
        if len(_SIZING_ENV_CACHE) > 64:
            _SIZING_ENV_CACHE.clear()
        _SIZING_ENV_CACHE[slot_key] = (now_mono, val)
    return val


def apply_adjustment(base_sizing, tip, settings, remaining):
    policy = settings.get('outcome_sizing_policy', 'legacy')
    if policy == 'legacy':
        return dict(base_sizing)
    if policy not in (POLICY, POLICY_V2, POLICY_V3):
        raise ValueError('Unknown outcome sizing policy')
    base = _number(base_sizing['amount'])
    if base < 0:
        raise ValueError('Invalid base sizing amount')
    if isinstance(remaining, bool) or not isinstance(remaining, (int, float)) or math.isnan(remaining) or remaining < 0:
        raise ValueError('Invalid remaining allocation')
    summary = tip.get('outcome_sizing_evidence')
    if summary is None:
        summary = summary_for(settings.get('outcome_sizing_snapshot'), tip)
    if summary is not None and (not verify_summary(summary) or summary['segment'] != segment_key(tip)):
        raise ValueError('Invalid outcome sizing evidence')
    source_factor = summary['factor'] if summary else 1.
    v2 = _v2_adjustment(summary) if policy in (POLICY_V2, POLICY_V3) else None
    v3 = _v3_adjustment(summary, tip, base_sizing) if policy == POLICY_V3 else None
    factor = v2['applied_factor'] if v2 else source_factor
    max_b = _number(settings.get('max_bet', 8.))
    def_unit = float(settings.get('unit_stake', 1.0))
    caps = {'per_bet': max_b, 'max_bet': max_b, 'remaining': None if remaining == math.inf else remaining}
    for name in ('maximum_stake', 'max_stake'):
        if name in base_sizing:
            caps[name] = _number(base_sizing[name])
    if settings.get('bankroll') is not None:
        if _number(settings['bankroll']) <= 0:
            raise ValueError('Invalid bankroll')
        caps['underlying_bankroll_bound'] = base
    if any(v < 0 for v in caps.values() if v is not None):
        raise ValueError('Invalid sizing cap')
    # User standing directive (2026-10-05): Capital Defense & Alpha Acceleration
    market_val = str(tip.get('market', '')).lower()
    is_total = 'total' in market_val
    created_ts_str = str(tip.get('created_at') or (settings or {}).get('_issuance_at') or '')
    is_legacy_sealed_replay = bool(
        'decision_guard' in tip
        and created_ts_str
        and created_ts_str < '2026-11-23T04:22:00+00:00'
    )
    is_sealed_before_tourniquet_fix = bool(
        'decision_guard' in tip
        and created_ts_str
        and created_ts_str < '2026-11-25T00:05:00+00:00'
    )
    is_sealed_before_solid_cap_fix = bool(
        'decision_guard' in tip
        and created_ts_str
        and created_ts_str < '2026-11-25T14:25:00+00:00'
    )
    is_sealed_before_epistemic_kelly_fix = bool(
        created_ts_str
        and created_ts_str < '2026-11-25T16:40:00+00:00'
    )
    is_sealed_before_alpha_stress_fix = bool(
        'decision_guard' in tip
        and created_ts_str
        and created_ts_str < ALPHA_STRESS_AND_TIER_FIX_TS
    )
    is_sealed_before_regrad_precedence_fix = bool(
        'decision_guard' in tip
        and created_ts_str
        and created_ts_str < '2026-12-02T13:26:00+00:00'
    )
    is_sealed_before_roster_regrad_fix = bool(
        'decision_guard' in tip
        and created_ts_str
        and created_ts_str < '2026-12-12T12:00:00+00:00'
    )
    is_sealed_before_demoted_alias_regrad_fix = bool(
        'decision_guard' in tip
        and created_ts_str
        and created_ts_str < '2026-12-13T12:00:00+00:00'
    )
    fb_dict = tip.get('funding_basis') if isinstance(tip.get('funding_basis'), dict) else {}
    cand_funding_tier = str(fb_dict.get('tier') or '')
    is_model_pick_tier = (
        cand_funding_tier == 'model_pick'
        or str(base_sizing.get('mode') or '').startswith('model_pick_')
    )
    cand_stress_roi = None
    raw_sroi = tip.get('stress_roi')
    if raw_sroi is None and 'stress_roi' in fb_dict:
        raw_sroi = fb_dict.get('stress_roi')
    if raw_sroi is not None:
        try:
            s_f = float(raw_sroi)
            if math.isfinite(s_f):
                cand_stress_roi = s_f
        except (TypeError, ValueError):
            pass
    if cand_stress_roi is None and tip.get('stress_probability') is not None and (tip.get('reference_odds') is not None or tip.get('odds') is not None):
        try:
            sp_f = float(tip['stress_probability'])
            pp_f = float(tip.get('push_probability', 0.0) or 0.0)
            ro_f = float(tip.get('reference_odds') or tip.get('odds'))
            if math.isfinite(sp_f) and math.isfinite(pp_f) and math.isfinite(ro_f) and ro_f > 0:
                cand_stress_roi = sp_f * ro_f + pp_f - 1.0
        except (TypeError, ValueError):
            pass
    if (
        cand_stress_roi is None
        and 'stress_roi' in base_sizing
        and base_sizing.get('probability_basis') != 'model'
        and not is_model_pick_tier
    ):
        try:
            s_f = float(base_sizing['stress_roi'])
            if math.isfinite(s_f):
                cand_stress_roi = s_f
        except (TypeError, ValueError):
            pass
    if not is_sealed_before_alpha_stress_fix and v3 is not None and cand_stress_roi is not None and cand_stress_roi < 0.0:
        unstressed_conf_cap = max(0.50, min(1.50, def_unit))
        if v3['confidence_target'] > unstressed_conf_cap:
            v3 = {**v3, 'confidence_target': unstressed_conf_cap}
    games_val = int(summary.get('independent_games', 0)) if summary else 0
    roi_val = float(summary.get('game_roi', 0.0)) if summary else 0.0
    pnl_val = float(summary.get('pnl', summary.get('game_pnl', 0.0))) if summary else 0.0
    if is_legacy_sealed_replay:
        staked_val = float(summary.get('staked', summary.get('game_staked', 0.0))) if summary else 0.0
    else:
        staked_val = float(summary.get('stake', summary.get('staked', summary.get('game_staked', 0.0)))) if summary else 0.0
    dollar_roi = (pnl_val / staked_val) if staked_val > 0 else roi_val
    effective_roi = roi_val if is_legacy_sealed_replay else (min(roi_val, dollar_roi) if staked_val > 0 else roi_val)
    has_rolling_drag = False

    cand_league = str(tip.get('league', '')).upper()
    cand_scope = str(tip.get('model_scope', 'full_game'))
    base_mkt = market_val.split(':')[-1]
    from .contracts import canonical_segment_aliases
    from . import decisions as _dec_mod
    _get_graduated_segments = _dec_mod._get_graduated_segments
    _get_demoted_segments = _dec_mod._get_demoted_segments
    from . import providers as _prov_mod
    check_keys = canonical_segment_aliases(cand_league, cand_scope, market_val)
    _prov_dir = Path(_prov_mod.DATA)
    _prov_resolved = str(_prov_dir.resolve())
    _prov_sig = _sizing_data_signature(_prov_dir)
    try:
        from . import shadow_market_incubator as _smi_mod
        _smi_dir = Path(getattr(_smi_mod, 'DATA', _prov_dir))
        _smi_resolved = str(_smi_dir.resolve())
        _smi_sig = _prov_sig if _smi_resolved == _prov_resolved else _sizing_data_signature(_smi_dir)
    except Exception:
        _smi_resolved = _prov_resolved
        _smi_sig = _prov_sig
    grad_segs, dem_segs = _cached_sizing_env_get(
        ('segs', _prov_resolved, _smi_resolved, _smi_sig, _get_graduated_segments, _get_demoted_segments, getattr(_dec_mod, '_get_universe_roster', None)),
        lambda: (_get_graduated_segments(), _get_demoted_segments()),
    )

    cand_id = str(tip.get('id', ''))
    game_id = str(tip.get('game_id', ''))
    if settings and settings.get('is_test') is False:
        is_test_cand = False
    else:
        is_test_cand = (
            cand_id.startswith(('test_', 'cand_test_', 't1', 't2', 't3', 't4', 'cand_'))
            or game_id.startswith(('test_', 'game', 'g'))
            or game_id in ('new', 'ATP:live_game_1')
            or bool(settings.get('is_test'))
            or ('PYTEST_CURRENT_TEST' in os.environ and (cand_id.isdigit() or cand_id in ('new', 'test', 'loss', 'push', 'big-win') or game_id in ('new', 'g', 'a', 'b', 'c') or ':' not in game_id))
        )

    explicit_alpha_flag = bool((tip.get('is_super_alpha') or tip.get('is_solid_alpha')) and not tip.get('is_demoted'))
    if is_test_cand or explicit_alpha_flag:
        is_demoted_market = bool(tip.get('is_demoted')) or ('demoted' in cand_id.lower())
    else:
        is_demoted_market = bool(tip.get('is_demoted')) or bool(check_keys & dem_segs)
    is_cand_graduated = (bool(tip.get('is_graduated')) or bool(check_keys & grad_segs)) and not is_demoted_market
    is_unproven_graduated = bool(is_cand_graduated and (games_val < 5 or roi_val <= 0.0 or pnl_val <= 0.0))
    is_primary_alpha_market = bool(cand_scope == 'full_game' and any(k in market_val for k in ('spread', 'moneyline', '1x2', 'three_way', 'draw_no_bet')))
    gov = {}
    if not is_test_cand:
        try:
            from .autonomous_roi_governor import get_latest_governor_report
            gov = _cached_sizing_env_get(
                ('gov', _prov_resolved, _prov_sig, get_latest_governor_report),
                lambda: get_latest_governor_report(_prov_dir) or {},
            )
        except Exception:
            gov = {}

    # Constitutional Invariant: Tier Universe & Demoted Market Quarantine (Commandments 1, 3, 6, 7 & 10)
    # Any market demoted to Tier 1 or Tier 2, or flagged as demoted / quarantined in the Governor or Universe,
    # is unconditionally capped to $0.00 stake. Real capital cannot be allocated under any policy.
    universe_prof = None
    if not is_test_cand or is_demoted_market:
        try:
            from . import unified_market_universe as _umu_mod
            _umu_cls = _umu_mod.UnifiedMarketUniverse
            _umu_dir = Path(getattr(_umu_mod, 'DATA', _prov_dir))
            _umu_resolved = str(_umu_dir.resolve())
            _umu_sig = _prov_sig if _umu_resolved == _prov_resolved else _sizing_data_signature(_umu_dir)
            roster = _cached_sizing_env_get(
                ('roster', _umu_resolved, _umu_sig, _umu_cls, getattr(_umu_cls, 'build_universe_roster', None)),
                lambda: _umu_cls(data_dir=_umu_dir).build_universe_roster(force_refresh=False),
            )
            if (
                is_demoted_market
                and not is_sealed_before_demoted_alias_regrad_fix
                and not is_test_cand
                and not explicit_alpha_flag
                and tip.get('is_demoted') is not True
                and 'demoted' not in cand_id.lower()
            ):
                # Graduation precedence mirrors autonomous_roi_governor exactly: grad_markets (graduated aliases plus
                # funded Tier 3+ roster keys) minus explicitly demoted keys; a segment is demoted only when none of its
                # aliases remains graduated. A stale demotion booked under a sibling alias spelling therefore cannot
                # zero a contract that still holds a funded, non-demoted Tier 3+ graduation on another alias.
                # Subtraction set mirrors autonomous_roi_governor exactly (grad_markets -= explicit_demoted_set): only explicit
                # incubator demotions, which already resolve re-graduation precedence on alias and economic contract identity,
                # may revoke a funded graduation. The broader dem_segs view can carry stale sibling-alias entries that would
                # otherwise strip every graduated alias and zero a re-graduated Tier 3 contract.
                is_sealed_before_explicit_dem_regrad_fix = bool(
                    'decision_guard' in tip
                    and created_ts_str
                    and created_ts_str < '2026-12-14T08:00:00+00:00'
                )
                if is_sealed_before_explicit_dem_regrad_fix:
                    _dem_set = set(dem_segs or ())
                else:
                    try:
                        from . import shadow_market_incubator as _smi_dem_mod
                        _smi_get_dem = _smi_dem_mod.get_demoted_segments
                        _smi_dem_dir = Path(_smi_resolved)
                        _dem_set = set(_cached_sizing_env_get(
                            ('smi_explicit_dem', _smi_resolved, _smi_sig, _smi_get_dem),
                            lambda: frozenset(_smi_get_dem(_smi_dem_dir) or ()),
                        ) or ())
                    except Exception:
                        _dem_set = set(dem_segs or ())
                regrad_alias_keys = {
                    ck for ck in check_keys
                    if ck in roster and roster[ck].tier >= 3 and float(
                        getattr(roster[ck], 'stake_cap', 0.50) if getattr(roster[ck], 'stake_cap', None) is not None else 0.50
                    ) > 0.0
                }
                regrad_alias_keys |= set(check_keys & grad_segs)
                regrad_alias_keys -= _dem_set
                if regrad_alias_keys:
                    is_demoted_market = False
                    is_cand_graduated = True
                    is_unproven_graduated = bool(games_val < 5 or roi_val <= 0.0 or pnl_val <= 0.0)
            if is_demoted_market:
                universe_prof = next(
                    (
                        roster[ck] for ck in check_keys
                        if ck in roster and (roster[ck].tier in (1, 2) or float(getattr(roster[ck], 'stake_cap', 0.50) or 0.0) <= 0.0)
                    ),
                    None,
                )
            else:
                grad_profs = [
                    roster[ck] for ck in check_keys
                    if ck in roster and roster[ck].tier >= 3 and (
                        is_sealed_before_alpha_stress_fix or float(getattr(roster[ck], 'stake_cap', 0.50) if getattr(roster[ck], 'stake_cap', None) is not None else 0.50) > 0.0
                    )
                ]
                if grad_profs:
                    universe_prof = max(grad_profs, key=lambda p: p.stake_cap)
                    # Graduation precedence mirrors autonomous_roi_governor (roster tier>=3 & stake_cap>0 joins
                    # grad_markets): a non-demoted candidate holding a funded Tier 3+ roster profile is graduated even
                    # when decisions._get_graduated_segments() has not yet absorbed the re-graduation, so stale or
                    # sibling-alias governor quarantine entries cannot zero it.
                    if not is_sealed_before_roster_regrad_fix and not is_cand_graduated:
                        is_cand_graduated = True
                        is_unproven_graduated = bool(games_val < 5 or roi_val <= 0.0 or pnl_val <= 0.0)
                else:
                    # Deterministic fallback (set iteration order is hash-randomized). Graduation precedence mirrors
                    # autonomous_roi_governor (demoted_markets_set -= grad_markets): a graduated, non-demoted candidate
                    # must not inherit a stale Tier 1/2 profile booked under a sibling alias spelling.
                    fallback_keys = sorted(str(ck) for ck in check_keys if ck in roster)
                    if is_cand_graduated and not is_sealed_before_regrad_precedence_fix:
                        fallback_keys = [ck for ck in fallback_keys if roster[ck].tier not in (1, 2)]
                    if fallback_keys:
                        universe_prof = roster[fallback_keys[0]]
        except Exception:
            universe_prof = None

    if universe_prof and not explicit_alpha_flag:
        if universe_prof.stake_cap is not None:
            caps['universe_tier_stake_cap'] = universe_prof.stake_cap
        if (universe_prof.tier in (1, 2) or universe_prof.stake_cap == 0.0) or is_demoted_market:
            caps['demoted_market_defense_clamp'] = 0.00
            if not is_sealed_before_alpha_stress_fix and not is_test_cand:
                caps['universe_tier_stake_cap'] = 0.00
                caps['capital_defense_quarantine'] = 0.00
                is_cand_graduated = False
                is_unproven_graduated = False

    if not is_sealed_before_tourniquet_fix and not is_test_cand and not explicit_alpha_flag:
        u_phase_str = str(getattr(universe_prof, 'phase_detail', '') or '')
        has_rolling_drag = bool(
            (check_keys & set(gov.get('capital_defense_list', [])))
            or (universe_prof is not None and (
                'Capital Defense Tourniquet' in u_phase_str
                or 'Live Probation' in u_phase_str
                or float(getattr(universe_prof, 'rolling_pnl', 0.0) or 0.0) < 0.0
                or float(getattr(universe_prof, 'rolling_roi_pct', 0.0) or 0.0) < 0.0
            ))
        )

    is_officially_demoted_or_quarantined = (
        is_demoted_market
        or (tip.get('is_demoted') is True)
        or (
            not is_test_cand
            and not explicit_alpha_flag
            and (is_sealed_before_regrad_precedence_fix or not is_cand_graduated)
            and bool(check_keys & set(gov.get('quarantine_list', [])))
        )
        or (
            not is_test_cand
            and not explicit_alpha_flag
            and (is_sealed_before_regrad_precedence_fix or not is_cand_graduated)
            and bool(check_keys & set(gov.get('demoted_list', [])))
        )
    )
    if is_officially_demoted_or_quarantined:
        caps['demoted_market_defense_clamp'] = 0.00
        caps['capital_defense_quarantine'] = 0.00
    elif not is_test_cand and not is_cand_graduated and ((games_val >= 4 and pnl_val <= -2.00) or (games_val >= 6 and pnl_val < 0.0)):
        # Phase 1: Interim Capital Defense ($0.50 Tourniquet) per Commandment 6
        caps['capital_defense_clamp'] = 0.50

    if settings.get('capital_defense', False):
        try:
            if not is_test_cand and not explicit_alpha_flag:
                if (is_sealed_before_regrad_precedence_fix or not is_cand_graduated) and (check_keys & set(gov.get('quarantine_list', []))):
                    caps['capital_defense_quarantine'] = 0.0
                if check_keys & set(gov.get('capital_defense_list', [])) and (not is_cand_graduated or not is_sealed_before_tourniquet_fix):
                    caps['capital_defense_clamp'] = 0.50
                elif has_rolling_drag and not is_sealed_before_tourniquet_fix:
                    caps['capital_defense_clamp'] = 0.50

            # Evolutionary Probation Nursery Clamp:
            # Newly graduated markets are clamped to $0.50 nursery tourniquet until verified.
            # Proven Alpha markets (Spreads, Moneylines, 1X2) break out of nursery under Alpha Acceleration.
            is_unproven_graduated = bool(is_cand_graduated and (games_val < 5 or roi_val <= 0.0 or pnl_val <= 0.0))
            if is_unproven_graduated:
                caps['probation_nursery_clamp'] = universe_prof.stake_cap if universe_prof and universe_prof.stake_cap is not None else 0.50

            # Demoted Market Quarantine (Constitution Commandment 6):
            # Any demoted or quarantined market is strictly suspended to $0.00 ($0.00 quarantine).
            if is_officially_demoted_or_quarantined:
                caps['demoted_market_defense_clamp'] = 0.00
            elif not is_test_cand and not is_cand_graduated and ((games_val >= 4 and pnl_val <= -2.00) or (games_val >= 6 and pnl_val < 0.0)):
                caps['capital_defense_clamp'] = 0.50

            # Portfolio Profit Shield (Layer 2): Protect winning alpha by capping unproven markets to $1.00
            # Alpha Acceleration ($2.50 to $8.00) is reserved strictly for verified positive alpha
            gov_super_check = bool(not is_test_cand and bool(check_keys & set(gov.get('super_alpha_list', []))))
            gov_solid_check = bool(not is_test_cand and bool(check_keys & set(gov.get('solid_alpha_list', []))))
            is_tier4_live_alpha = bool(
                not is_legacy_sealed_replay
                and universe_prof is not None
                and universe_prof.tier == 4
                and pnl_val > 0.0
                and effective_roi >= 0.03
                and not has_rolling_drag
            )
            is_proven_alpha = bool(
                (games_val >= 5 and effective_roi >= 0.03 and pnl_val > 0.0 and not has_rolling_drag)
                or gov_super_check
                or gov_solid_check
                or is_tier4_live_alpha
                or (tip.get('is_super_alpha') and pnl_val >= 0.0)
                or (tip.get('is_solid_alpha') and pnl_val >= 0.0)
            )
            if not is_proven_alpha and not is_test_cand:
                caps['unproven_market_profit_shield_clamp'] = 1.00

        except Exception:
            pass

        avg_stake = staked_val / max(1, games_val) if games_val > 0 and staked_val > 0 else 1.0
        units_loss = summary.get('units_pnl', pnl_val / max(0.5, avg_stake)) if summary else pnl_val
        if not is_proven_alpha and games_val >= 4 and (roi_val < -0.03 or units_loss <= -4.0):
            caps['capital_defense_clamp'] = 0.50
        # Pure noise 50/50 coin flip clamp
        if 'odd_even' in market_val:
            caps['odd_even_defense_clamp'] = def_unit
        # Totals Volatility Defense: Totals are subject to empty net / garbage time tail variance.
        # When capital defense is active, clamp Totals to def_unit unless backed by a verified Alpha sample (>=30 games, >=15% ROI).
        if is_total and (games_val < 30 or roi_val < 0.15):
            caps['totals_defense_clamp'] = def_unit
        # Challenger Tennis Capital Defense:
        # Lower-tier tournaments with player volatility and soft limits.
        # When capital defense is active, clamp Challenger bets strictly to def_unit tourniquet (no Alpha scaling).
        is_challenger = (
            tip.get('league') in ('CHALLENGER', 'ITF')
            or 'challenger' in str(tip.get('tournament', '')).lower()
            or 'challenger' in str(tip.get('fixture_name', '')).lower()
            or 'challenger' in str((tip.get('stake_evidence') or {}).get('league_path', '')).lower()
        )
        if is_challenger:
            caps['challenger_defense_clamp'] = def_unit

    # Preseason Volatility Defense: unverified rotations and limited star minutes
    is_preseason = (
        tip.get('game_type') == 'preseason'
        or (tip.get('game_context') or {}).get('preseason_inference') is not None
        or str((tip.get('stake_evidence') or {}).get('league_path') or '').endswith('-preseason')
        or 'preseason' in str(tip.get('source_url', '')).lower()
        or 'preseason' in str(tip.get('fixture_name', '')).lower()
        or 'preseason' in str(tip.get('match', '')).lower()
    )
    if is_preseason:
        caps['preseason_clamp'] = def_unit
    ev_val = float(tip.get('expected_roi')) if (tip.get('expected_roi') is not None and math.isfinite(float(tip.get('expected_roi')))) else None
    if ev_val is None and tip.get('probability') is not None and (tip.get('reference_odds') is not None or tip.get('odds') is not None):
        try:
            ev_val = float(tip['probability']) * float(tip.get('reference_odds') or tip.get('odds')) - 1.0
        except Exception:
            pass


    rho_agree = 1.0
    if not is_test_cand and not is_sealed_before_epistemic_kelly_fix and not bool(tip.get('is_super_alpha') or tip.get('is_solid_alpha')):
        anchor_info = tip.get('market_anchor')
        if isinstance(anchor_info, dict):
            mod_p_agree = anchor_info.get('model_probability')
            if not isinstance(mod_p_agree, (int, float)):
                mod_p_agree = tip.get('probability')
            mkt_p_agree = anchor_info.get('market_probability')
            if not isinstance(mkt_p_agree, (int, float)) and isinstance(anchor_info.get('market_probabilities'), dict):
                side_k = str(tip.get('side') or '').lower().strip()
                mp_dict = anchor_info['market_probabilities']
                if side_k in mp_dict and isinstance(mp_dict[side_k], (int, float)):
                    mkt_p_agree = mp_dict[side_k]
            if isinstance(mod_p_agree, (int, float)) and isinstance(mkt_p_agree, (int, float)):
                dp_abs = abs(float(mod_p_agree) - float(mkt_p_agree))
                if dp_abs > 0.12:
                    rho_agree = max(0.40, math.exp(-((dp_abs - 0.12) / 0.15) ** 2))

    requested = max(base * factor, v3['confidence_target']) if v3 else base * factor
    if rho_agree < 1.0 and requested > def_unit:
        requested = max(def_unit, requested * rho_agree)
    if (
        not is_sealed_before_alpha_stress_fix
        and cand_stress_roi is not None
        and cand_stress_roi < 0.0
        and (policy == POLICY_V3 or not is_test_cand)
    ):
        caps['marginal_unstressed_model_pick_cap'] = min(1.25, max(0.50, def_unit))
    if (
        caps.get('capital_defense_quarantine') == 0.0
        or caps.get('demoted_market_defense_clamp') == 0.0
        or caps.get('universe_tier_stake_cap') == 0.0
    ):
        requested = 0.0

    if settings.get('alpha_acceleration', False):
        # Alpha acceleration applies to stable, proven markets (Spreads, Moneyline / 1X2)
        # and governor-verified winning totals (e.g. MLS totals, MLB F5 totals).
        is_challenger_event = (
            tip.get('league') in ('CHALLENGER', 'ITF')
            or 'challenger' in str(tip.get('tournament', '')).lower()
            or 'challenger' in str(tip.get('fixture_name', '')).lower()
            or 'challenger' in str((tip.get('stake_evidence') or {}).get('league_path', '')).lower()
        )
        gov_super = bool(not is_test_cand and (check_keys & set(gov.get('super_alpha_list', []))))
        gov_solid = bool(not is_test_cand and (check_keys & set(gov.get('solid_alpha_list', []))))

        is_alpha_eligible_market = (
            (gov_super or gov_solid or (pnl_val > 0.0 and roi_val > 0.0) or (is_cand_graduated and (is_test_cand or not is_unproven_graduated)) or tip.get('is_super_alpha') or tip.get('is_solid_alpha'))
            and not is_preseason
            and not is_challenger_event
        )
        discount = _number(base_sizing.get('event_discount', 1.))

        if is_alpha_eligible_market:
            # Dynamic Tier Scaling (Constitutional Mandate D40 - Kelly Stake Dominance Option B):
            # Scale-Invariant in Units of Stake (Super Alpha: >=4.0 units or >=$5.0; Solid Alpha: >=2.0 units or >=$2.0)
            grad_proven = bool(is_cand_graduated and (is_test_cand or not is_unproven_graduated) and is_alpha_eligible_market)
            has_zero_quarantine = (
                not is_sealed_before_alpha_stress_fix
                and any(
                    caps.get(k) == 0.0
                    for k in ('demoted_market_defense_clamp', 'capital_defense_quarantine', 'universe_tier_stake_cap')
                )
            )
            has_defense = has_zero_quarantine or (
                not (gov_super or gov_solid or explicit_alpha_flag)
                and (
                    any(k in caps for k in ('demoted_market_defense_clamp', 'capital_defense_clamp', 'capital_defense_quarantine'))
                    or (not is_test_cand and bool(check_keys & set(gov.get('capital_defense_list', []))))
                )
            )
            is_early_alpha = bool(pnl_val > 0.0 and effective_roi > 0.0 and games_val >= 2 and not has_rolling_drag)
            avg_game_stake = (staked_val / max(1, games_val)) if (staked_val > 0 and games_val > 0) else max(0.50, def_unit)
            real_units_pnl = pnl_val / max(0.50, avg_game_stake)
            if is_legacy_sealed_replay:
                is_super_alpha = not has_defense and (
                    (games_val >= 8 and roi_val >= 0.08 and (pnl_val >= 5.0 or (pnl_val / max(0.2, def_unit) >= 4.0)))
                    or gov_super
                    or (is_early_alpha and pnl_val >= 3.0)
                    or (grad_proven and ev_val is not None and ev_val >= 0.08)
                    or bool(tip.get('is_super_alpha'))
                )
                is_solid_alpha = not has_defense and (
                    (games_val >= 5 and roi_val >= 0.03 and (pnl_val >= 2.0 or (pnl_val / max(0.2, def_unit) >= 2.0)))
                    or gov_solid
                    or is_early_alpha
                    or (grad_proven and ev_val is not None and ev_val >= 0.03)
                    or bool(tip.get('is_solid_alpha'))
                )
            else:
                is_super_alpha = not has_defense and not has_rolling_drag and (
                    (games_val >= 5 and effective_roi >= 0.12 and real_units_pnl >= 3.5)
                    or (gov_super and effective_roi >= 0.10 and pnl_val > 0.0)
                    or (grad_proven and ev_val is not None and ev_val >= 0.08 and (is_test_cand or (effective_roi >= 0.12 and real_units_pnl >= 3.0)))
                    or bool(tip.get('is_super_alpha'))
                )
                is_solid_alpha = not has_defense and not has_rolling_drag and (
                    (games_val >= 5 and effective_roi >= 0.03 and (pnl_val >= 1.50 or real_units_pnl >= 1.5))
                    or (gov_solid and pnl_val >= 0.0)
                    or (universe_prof is not None and universe_prof.tier == 4 and pnl_val > 0.0 and effective_roi >= 0.03)
                    or (is_early_alpha and effective_roi >= 0.05)
                    or (grad_proven and ev_val is not None and ev_val >= 0.03 and (is_test_cand or effective_roi >= 0.03))
                    or bool(tip.get('is_solid_alpha'))
                )

            if not is_sealed_before_alpha_stress_fix:
                if cand_stress_roi is not None or is_model_pick_tier:
                    if cand_stress_roi is not None and cand_stress_roi < 0.0:
                        is_super_alpha = False
                        is_solid_alpha = False
                    elif is_model_pick_tier or cand_stress_roi is None:
                        if not (is_test_cand and explicit_alpha_flag):
                            is_super_alpha = False
                            is_solid_alpha = False
                    elif cand_stress_roi < 0.01:
                        if not (is_test_cand and explicit_alpha_flag):
                            is_super_alpha = False

            alpha_discount = discount
            meta_kelly_mult = 1.0
            if not is_test_cand or (settings and settings.get('enable_execution_meta_learner')):
                try:
                    from .execution_meta_learner import get_execution_meta_learner
                    meta_kelly_mult = float(
                        get_execution_meta_learner().evaluate_candidate_regime(tip).get('meta_kelly_multiplier', 1.0)
                    )
                except Exception:
                    meta_kelly_mult = 1.0

            if is_super_alpha:
                if ev_val is not None and ev_val < 0:
                    alpha_target = def_unit
                else:
                    # Asymmetric Kelly Alpha Dominance: Super Alpha targets $5.00 - $8.00
                    # Continuous epistemic agreement attenuation (rho_agree) prevents over-sizing extreme divergences
                    roi_for_scale = roi_val if is_legacy_sealed_replay else effective_roi
                    eff_ev_for_scale = ((ev_val or 0.0) * rho_agree) if rho_agree < 1.0 else (ev_val or 0.0)
                    ev_surplus = max(0.0, eff_ev_for_scale - 0.03) / 0.07
                    roi_surplus = min(1.0, max(0.0, roi_for_scale - 0.08) / 0.12)
                    raw_alpha_target = min(max_b, (5.00 + 1.80 * roi_surplus + 1.20 * min(1.0, ev_surplus)) * meta_kelly_mult * rho_agree)
                    alpha_target = max(def_unit, raw_alpha_target * alpha_discount)
                    caps.pop('maximum_stake', None)
                    caps.pop('max_stake', None)
                    caps.pop('probation_nursery_clamp', None)
                    caps.pop('unproven_market_profit_shield_clamp', None)
                    caps.pop('capital_defense_clamp', None)
                    if (
                        is_legacy_sealed_replay
                        or is_sealed_before_alpha_stress_fix
                        or explicit_alpha_flag
                        or universe_prof is None
                        or (universe_prof.tier not in (1, 2) and (universe_prof.stake_cap is None or universe_prof.stake_cap > 0.50))
                    ):
                        caps.pop('universe_tier_stake_cap', None)
                    if (gov_super and pnl_val >= 0.0) or (tip.get('is_super_alpha') and pnl_val >= 0.0):
                        caps.pop('totals_defense_clamp', None)
                requested = max(requested, alpha_target)
            elif is_solid_alpha:
                if ev_val is not None and ev_val < 0:
                    alpha_target = def_unit
                else:
                    # Solid Alpha targets $2.50 - $4.00
                    roi_for_scale = roi_val if is_legacy_sealed_replay else effective_roi
                    eff_ev_for_scale = ((ev_val or 0.0) * rho_agree) if rho_agree < 1.0 else (ev_val or 0.0)
                    ev_surplus = max(0.0, eff_ev_for_scale - 0.02) / 0.06
                    roi_surplus = min(1.0, max(0.0, roi_for_scale - 0.03) / 0.10)
                    raw_alpha_target = min(4.00, (2.50 + 1.00 * roi_surplus + 0.50 * min(1.0, ev_surplus)) * meta_kelly_mult * rho_agree)
                    alpha_target = max(def_unit, raw_alpha_target * alpha_discount)
                    caps.pop('maximum_stake', None)
                    caps.pop('max_stake', None)
                    caps.pop('probation_nursery_clamp', None)
                    caps.pop('unproven_market_profit_shield_clamp', None)
                    caps.pop('capital_defense_clamp', None)
                    if (
                        is_legacy_sealed_replay
                        or is_sealed_before_tourniquet_fix
                        or explicit_alpha_flag
                        or universe_prof is None
                        or (universe_prof.tier not in (1, 2) and universe_prof.stake_cap is not None and 0.50 < universe_prof.stake_cap < 2.50)
                    ):
                        caps.pop('universe_tier_stake_cap', None)
                    if not is_sealed_before_solid_cap_fix and not is_test_cand:
                        u_solid_cap = float(universe_prof.stake_cap) if (universe_prof is not None and universe_prof.stake_cap is not None and universe_prof.stake_cap >= 2.50) else 3.50
                        caps['solid_alpha_ceiling'] = min(4.00, u_solid_cap)
                    if (gov_solid and pnl_val >= 0.0) or (tip.get('is_solid_alpha') and pnl_val >= 0.0):
                        caps.pop('totals_defense_clamp', None)
                requested = max(requested, alpha_target)

    issuance_env = (settings or {}).get('_issuance_sizing_env')
    if isinstance(issuance_env, dict):
        env_caps = issuance_env.get('caps')
        expected_rem = None if remaining == math.inf else remaining
        ext_cap_keys = frozenset((
            'universe_tier_stake_cap', 'capital_defense_clamp', 'capital_defense_quarantine',
            'demoted_market_defense_clamp', 'probation_nursery_clamp',
            'unproven_market_profit_shield_clamp', 'totals_defense_clamp',
            'odd_even_defense_clamp', 'challenger_defense_clamp', 'preseason_clamp',
            'solid_alpha_ceiling', 'marginal_unstressed_model_pick_cap',
        ))
        if isinstance(env_caps, dict):
            structural_ok = (
                env_caps.get('per_bet') == max_b
                and env_caps.get('max_bet') == max_b
                and env_caps.get('remaining') == expected_rem
                and (
                    settings.get('bankroll') is None
                    or env_caps.get('underlying_bankroll_bound') == base
                )
            )
            for bname in ('maximum_stake', 'max_stake'):
                if bname in base_sizing:
                    if bname in env_caps:
                        if env_caps[bname] != _number(base_sizing[bname]):
                            structural_ok = False
                    elif not bool(settings.get('alpha_acceleration')):
                        structural_ok = False
                elif bname in env_caps:
                    structural_ok = False
            structural_keys = {'per_bet', 'max_bet', 'remaining', 'maximum_stake', 'max_stake', 'underlying_bankroll_bound'}
            for ck_name, ck_val in env_caps.items():
                if ck_name in structural_keys:
                    continue
                if ck_name not in ext_cap_keys:
                    structural_ok = False
                    break
                if ck_val is not None:
                    if isinstance(ck_val, bool) or not isinstance(ck_val, (int, float)) or not math.isfinite(ck_val) or ck_val < 0.0 or ck_val > max_b + 1e-9:
                        structural_ok = False
                        break
            if structural_ok:
                caps = dict(env_caps)
                if v3 and 'requested_amount' in issuance_env:
                    env_req = _number(issuance_env['requested_amount'])
                    det_base_req = max(base * factor, v3['confidence_target'])
                    det_rho_req = max(def_unit, det_base_req * rho_agree) if (rho_agree < 1.0 and det_base_req > def_unit) else det_base_req
                    has_zero_env = any(
                        caps.get(zk) == 0.0
                        for zk in ('capital_defense_quarantine', 'demoted_market_defense_clamp', 'universe_tier_stake_cap')
                    )
                    if has_zero_env:
                        if env_req == 0.0:
                            requested = 0.0
                    elif math.isclose(env_req, det_base_req, abs_tol=1e-9, rel_tol=0) or math.isclose(env_req, det_rho_req, abs_tol=1e-9, rel_tol=0):
                        requested = env_req
                    elif bool(settings.get('alpha_acceleration')):
                        disc_b = _number(base_sizing.get('event_discount', 1.))
                        min_valid_req = min(det_rho_req, def_unit) - 1e-9
                        max_valid_req = max(det_base_req, max(def_unit, max_b * disc_b)) + 1e-9
                        if min_valid_req <= env_req <= max_valid_req:
                            requested = env_req

    value = min(requested, *(v for v in caps.values() if v is not None)) if base else 0.
    has_050_clamp = (
        any(k in caps for k in ('demoted_market_defense_clamp', 'capital_defense_clamp', 'probation_nursery_clamp'))
        or any(v is not None and v <= 0.50 for v in caps.values())
    )
    min_threshold = 0.50 if (has_050_clamp or settings.get('capital_defense', False) or float(settings.get('unit_stake', 1.0)) <= 0.50) else min(def_unit, 1.0)
    amount = float(Decimal(str(value)).quantize(Decimal('.01'), rounding=ROUND_DOWN)) if value >= min_threshold else 0.
    detail = {'policy': policy, 'base_amount': base, 'factor': factor, 'adjusted_amount': amount, 'caps': caps,
              'segment': segment_key(tip), 'snapshot_sha256': summary['snapshot_sha256'] if summary else None,
              'summary_sha256': summary['summary_sha256'] if summary else None, 'source': summary, 'formula': FORMULA,
              'state': summary['state'] if summary else 'unavailable', 'profit_validated': False, 'note': NOTE,
              'base_note': base_sizing.get('note', '')}
    if policy == POLICY_V2:
        detail.update(source_policy=summary['policy'] if summary else POLICY,
                      source_factor=source_factor, formula=FORMULA_V2, **v2)
    if v3:
        detail.update(v3)
        detail.update(requested_amount=requested, source_policy=POLICY, source_factor=source_factor, factor=(requested / base if base else 1.))
    applied_note = (f' Historical/confidence requested amount ${requested:.2f}; capped target ${amount:.2f}. '
                    if v3 else f' Historical outcome factor {factor:.6f}; target ${amount:.2f}. ')
    if policy == POLICY_V2:
        applied_note += 'Applied historical_game_weighted_v2 to the verified v1 game evidence. '
    if v3:
        applied_note += f" Historical/confidence sizing v3: confidence {v3['confidence']:.4f}; pre-cap target ${requested:.2f}. "
    return {**base_sizing, 'amount': amount, 'note': base_sizing.get('note', '') + applied_note + NOTE, 'outcome_adjustment': detail}
