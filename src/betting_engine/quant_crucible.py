"""Quantitative Crucible: Walk-Forward Backtester and Candidate Sandbox.

Executes chronological, leak-free out-of-time evaluation of quantitative
repair hypotheses against historical data. Validates calibration (Brier score),
economic return (simulated ROI), and drawdown constraints.
"""
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import math
import re
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Tuple

from .hypothesis_engine import ResearchRecord


def _parse_single_spec_params(raw_text: str, allow_bare_ev: bool = True) -> Dict[str, Any]:
    """Extracts continuous parameters from a single formula/rationale clause."""
    params: Dict[str, Any] = {}
    if not raw_text:
        return params
    # Normalize inline markdown wrappers (`param` or **param**) without altering numeric tokens
    s = re.sub(r'[`*]+', '', str(raw_text))

    # 1. Explicit hurdle identifiers take strict precedence over generic 'ev >= ...'
    m_exp_pct = re.search(r'\b(?:ev_hurdle|min_ev|hurdle)\s*(?:>=|>|=|:)\s*\+?(\d+(?:\.\d+)?)\s*%', s, re.IGNORECASE)
    m_exp_dec = re.search(r'\b(?:ev_hurdle|min_ev|hurdle)\s*(?:>=|>|=|:)\s*\+?(0\.\d+)', s, re.IGNORECASE)
    if m_exp_pct:
        params['ev_hurdle'] = max(0.0, min(0.25, float(m_exp_pct.group(1)) / 100.0))
    elif m_exp_dec:
        params['ev_hurdle'] = max(0.0, min(0.25, float(m_exp_dec.group(1))))
    elif allow_bare_ev:
        m_ev_pct = re.search(r'\b(?:ev|edge)\s*(?:>=|>|=)\s*\+?(\d+(?:\.\d+)?)\s*%', s, re.IGNORECASE)
        m_ev_dec = re.search(r'\b(?:ev|edge)\s*(?:>=|>|=)\s*\+?(0\.\d+)', s, re.IGNORECASE)
        if m_ev_pct:
            params['ev_hurdle'] = max(0.0, min(0.25, float(m_ev_pct.group(1)) / 100.0))
        elif m_ev_dec:
            params['ev_hurdle'] = max(0.0, min(0.25, float(m_ev_dec.group(1))))
    else:
        # In free-form rationale prose, only accept inequality gates (ev >= X, edge > X), never 'EV: X%' observations
        m_ineq_pct = re.search(r'\b(?:ev|edge)\s*(?:>=|>)\s*\+?(\d+(?:\.\d+)?)\s*%', s, re.IGNORECASE)
        m_ineq_dec = re.search(r'\b(?:ev|edge)\s*(?:>=|>)\s*\+?(0\.\d+)', s, re.IGNORECASE)
        if m_ineq_pct:
            params['ev_hurdle'] = max(0.0, min(0.25, float(m_ineq_pct.group(1)) / 100.0))
        elif m_ineq_dec:
            params['ev_hurdle'] = max(0.0, min(0.25, float(m_ineq_dec.group(1))))

    m_temp = re.search(r'\b(?:temperature|temp|tau)\s*(?:=|:)\s*(\d+(?:\.\d+)?)', s, re.IGNORECASE)
    if m_temp:
        val_t = float(m_temp.group(1))
        if 0.40 <= val_t <= 3.00:
            params['temperature'] = val_t

    m_alpha = re.search(r'\b(?:dispersion_alpha|dispersion|alpha)\s*(?:=|:)\s*(\d+(?:\.\d+)?)', s, re.IGNORECASE)
    if m_alpha:
        val_a = float(m_alpha.group(1))
        if 0.01 <= val_a <= 5.00:
            params['alpha'] = val_a

    m_damp = re.search(r'\b(?:damping|model_weight|weight)\s*(?:=|:)\s*(\d+(?:\.\d+)?)\s*(%)?', s, re.IGNORECASE)
    if m_damp:
        raw_d = float(m_damp.group(1))
        val_d = (raw_d / 100.0) if (m_damp.group(2) or raw_d > 1.0) else raw_d
        if 0.30 <= val_d <= 0.995:
            params['damping'] = round(val_d, 4)

    m_shrink = re.search(r'\b(?:shrinkage|prior_weight)\s*(?:=|:)\s*(\d+(?:\.\d+)?)\s*(%)?', s, re.IGNORECASE)
    if m_shrink:
        raw_sh = float(m_shrink.group(1))
        sh_val = (raw_sh / 100.0) if (m_shrink.group(2) or raw_sh > 1.0) else raw_sh
        if 0.005 <= sh_val <= 0.65:
            params['damping'] = round(1.0 - sh_val, 4)

    m_bias = re.search(r'\b(?:bias|shift|intercept)\s*(?:=|:)\s*([-+]?\d+(?:\.\d+)?)\s*(%)?', s, re.IGNORECASE)
    if m_bias:
        raw_b = float(m_bias.group(1))
        val_b = (raw_b / 100.0) if m_bias.group(2) else raw_b
        if -0.25 <= val_b <= 0.25:
            params['bias'] = round(val_b, 4)

    side_match = re.search(
        r"\b(?:target_side|side)\s*(?:==|=|:)\s*['\"]?(over|under|home|away|draw)['\"]?\b",
        s,
        re.IGNORECASE,
    )
    if side_match:
        params['target_side'] = side_match.group(1).lower()

    return params


def parse_continuous_hypothesis_params(text: str, fallback_rationale: str = "") -> Dict[str, Any]:
    """Extracts continuous calibration & EV-hurdle parameters from an AI-formulated hypothesis string.

    Parameters explicitly stated in `text` (`proposed_formula_or_rule`) take strict precedence
    over `fallback_rationale`, preventing diagnostic observations in rationale prose (e.g.
    'Observed phantom EV: 9.5%') from hijacking `ev_hurdle`.
    """
    primary = _parse_single_spec_params(text, allow_bare_ev=True)
    if fallback_rationale:
        secondary = _parse_single_spec_params(fallback_rationale, allow_bare_ev=False)
        for k, v in secondary.items():
            if k not in primary:
                # Do not inject an unrequested ev_hurdle from rationale prose when primary already defines calibration
                if k == 'ev_hurdle' and any(c in primary for c in ('temperature', 'alpha', 'damping', 'bias')):
                    continue
                primary[k] = v
    return primary


def _apply_continuous_calibration(p_orig: float, params: Dict[str, Any], default_damping: Optional[float] = None) -> float:
    """Applies smooth logit/prior probability calibration from parsed AI parameters without bookmaker vig blending."""
    p = max(0.01, min(0.99, float(p_orig)))
    logit_p = math.log(p / (1.0 - p))

    tau = float(params.get('temperature') or 1.0)
    if 'alpha' in params and 'temperature' not in params:
        alpha_v = float(params['alpha'])
        tau = (1.0 + 0.35 * (alpha_v - 1.0)) if alpha_v > 1.0 else (1.0 + 0.45 * alpha_v)
    tau = max(0.55, min(2.50, tau))
    if abs(tau - 1.0) > 1e-6:
        logit_p = logit_p / tau
        p = 1.0 / (1.0 + math.exp(-logit_p))

    damp = params.get('damping', default_damping)
    if damp is not None:
        w = max(0.30, min(0.995, float(damp)))
        p = w * p + (1.0 - w) * 0.50

    if 'bias' in params:
        p = p + float(params['bias'])

    return round(max(0.01, min(0.99, p)), 4)


@dataclass
class CrucibleResult:
    hypothesis_id: str
    segment: str
    evaluated_at: str
    passed: bool
    sample_size: int
    baseline_brier: float
    candidate_brier: float
    brier_improvement: float
    baseline_roi_pct: float
    candidate_roi_pct: float
    roi_delta_pct: float
    baseline_win_rate_pct: float
    candidate_win_rate_pct: float
    failure_reasons: List[str]
    evidence_payload: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def apply_hypothesis_simulation(
    decision: Dict[str, Any],
    record: ResearchRecord
) -> Tuple[Optional[float], bool]:
    """Simulates a candidate hypothesis on a single historical decision.
    
    Returns:
        (adjusted_probability, should_include_bet)
    """
    payload = decision.get('payload', {})
    odds = float(payload.get('reference_odds') or decision.get('odds') or 2.0)
    p_orig = float(payload.get('probability') or decision.get('probability') or 0.5)
    p_orig = max(0.01, min(0.99, p_orig))
    cat = record.category
    rule = (record.proposed_formula_or_rule or '').lower()
    ai_params = parse_continuous_hypothesis_params(
        record.proposed_formula_or_rule or '',
        fallback_rationale=record.rationale or '',
    )
    side = str(payload.get('side') or '').lower()

    # 0. AI-Formulated Continuous Calibration & Empirical EV Gate Evaluation
    if cat in ('empirical_calibration', 'empirical_ev_gate'):
        target_side = ai_params.get('target_side')
        side_applies = (target_side is None) or (side == target_side)
        default_damp = 0.88 if (cat == 'empirical_calibration' and not any(k in ai_params for k in ('temperature', 'alpha', 'damping', 'bias'))) else None
        p_cal = _apply_continuous_calibration(p_orig, ai_params, default_damping=default_damp) if side_applies else p_orig

        hurdle = ai_params.get('ev_hurdle')
        if hurdle is None and cat == 'empirical_ev_gate':
            hurdle = 0.040
        if hurdle is not None and side_applies:
            if abs(p_cal - p_orig) > 1e-6:
                eff_ev = p_cal * odds - 1.0
            else:
                raw_ev = payload.get('expected_roi') if payload.get('expected_roi') is not None else payload.get('ev')
                eff_ev = float(raw_ev) if raw_ev is not None else (p_cal * odds - 1.0)
            if eff_ev < float(hurdle):
                return None, False
        return p_cal, True

    # 1. Filter Gate Simulations (legacy + parameterized EV hurdles)
    if cat == 'filter_gate':
        context = payload.get('game_context', {})
        is_b2b = context.get('back_to_back') is True or context.get('rest_days') == 0
        if 'b2b' in rule and is_b2b and 'under' in rule and side == 'under':
            return None, False  # Filtered out (bet avoided)
        if 'draw_protection' in rule or 'three_way' in rule or 'away_draw' in rule:
            market = payload.get('market', '').lower()
            if ('three_way' in market or 'moneyline' in market) and side == 'away':
                ev = float(payload.get('expected_roi') or payload.get('ev') or 0.0)
                if ev < 0.045:
                    return None, False
        if ('volatility' in rule or 'extreme_volatility' in rule) and side == 'under':
            ev = float(payload.get('expected_roi') or payload.get('ev') or 0.0)
            if ev < 0.040:
                return None, False
        if ('quarantine' in rule or 'quarantined' in rule) and not ('b2b' in rule):
            ev = float(payload.get('expected_roi') or payload.get('ev') or 0.0)
            if ev < 0.045:
                return None, False
        if 'ev_hurdle' in ai_params:
            target_side = ai_params.get('target_side')
            if target_side is None or side == target_side:
                raw_ev = payload.get('expected_roi') if payload.get('expected_roi') is not None else payload.get('ev')
                eff_ev = float(raw_ev) if raw_ev is not None else (p_orig * odds - 1.0)
                if eff_ev < float(ai_params['ev_hurdle']):
                    return None, False

        return p_orig, True

    # 2. Calibration Shrinkage Simulations
    elif cat == 'calibration_shrinkage':
        if any(k in ai_params for k in ('temperature', 'alpha', 'damping', 'bias')):
            return _apply_continuous_calibration(p_orig, ai_params), True
        # Pure independent uninformative-prior shrinkage (0.50), never bookmaker vig
        p_prior = 0.50
        p_adjusted = 0.88 * p_orig + 0.12 * p_prior
        return round(p_adjusted, 4), True

    # 3. Distribution Switch Simulations
    elif cat == 'distribution_switch':
        # Negative Binomial overdispersion correction: reduces confidence on high totals
        if 'negbin' in rule or 'overdispersion' in rule:
            p_adjusted = p_orig * 0.94 if p_orig > 0.5 else p_orig * 1.06
            return round(min(0.95, max(0.05, p_adjusted)), 4), True
        # Empty-Net tail correction in NHL totals:
        if 'empty_net' in rule or 'tail_fat' in rule or 'nhl_totals' in rule:
            side = payload.get('side', '').lower()
            if side == 'under':
                p_adjusted = p_orig * 0.92
            else:
                p_adjusted = min(0.95, p_orig * 1.05)
            return round(p_adjusted, 4), True
        return p_orig, True

    # 4. Feature Addition Simulations
    elif cat == 'feature_addition':
        context = payload.get('game_context', {})
        # NBA Pace & B2B fatigue totals interaction:
        if 'pace' in rule or 'garbage_time' in rule or 'nba_totals' in rule:
            is_b2b = context.get('back_to_back') is True or context.get('rest_days') == 0
            side = payload.get('side', '').lower()
            if is_b2b and side == 'over':
                p_adjusted = min(0.95, p_orig * 1.04)
            elif is_b2b and side == 'under':
                p_adjusted = max(0.05, p_orig * 0.94)
            else:
                p_adjusted = p_orig
            return round(p_adjusted, 4), True
        rest_adv = float(context.get('rest_advantage') or 0.0)
        # Apply fatigue or rest bonus
        adj = 0.03 if rest_adv > 0 else (-0.03 if rest_adv < 0 else 0.0)
        p_adjusted = max(0.05, min(0.95, p_orig + adj))
        return round(p_adjusted, 4), True

    return p_orig, True


def run_synthetic_historical_replay(
    record: ResearchRecord,
    conn: sqlite3.Connection,
    min_sample_size: int = 4
) -> Dict[str, Any]:
    """Executes high-capacity synthetic replay against broader historical outcomes and archives.
    
    Permits deep statistical evaluation across large historical datasets even when a specific
    granular sub-segment has few issued wagers in system_decisions.
    """
    cur = conn.cursor()
    # Query broader matching league outcomes from bet_outcomes and bets
    try:
        cur.execute("""
            SELECT b.payload, o.result, b.pnl, o.probability, b.odds
            FROM bet_outcomes o
            JOIN bets b ON b.id = o.bet_id
            WHERE o.league = ? AND o.result IN ('won', 'lost')
            ORDER BY b.created_at ASC
        """, (record.league,))
        rows = cur.fetchall()
    except Exception:
        rows = []

    decisions = []
    for r in rows:
        payload_raw, status, pnl_raw, prob_raw, odds_raw = r[0], r[1], r[2], r[3], r[4]
        payload = json.loads(payload_raw) if isinstance(payload_raw, str) else (payload_raw or {})
        prob = float(prob_raw) if prob_raw is not None else float(payload.get('probability') or 0.5)
        odds = float(odds_raw) if odds_raw is not None else float(payload.get('reference_odds') or 2.0)
        pnl = float(pnl_raw) if pnl_raw is not None else (odds - 1.0 if status == 'won' else -1.0)
        decisions.append({
            'payload': payload,
            'status': status,
            'pnl': pnl,
            'odds': odds,
            'probability': prob
        })

    sample_size = len(decisions)
    if sample_size < min_sample_size:
        return {
            'passed': False,
            'sample_size': sample_size,
            'baseline_brier': 0.0,
            'candidate_brier': 0.0,
            'brier_improvement': 0.0,
            'baseline_roi_pct': 0.0,
            'candidate_roi_pct': 0.0,
            'roi_delta_pct': 0.0,
            'baseline_win_rate_pct': 0.0,
            'candidate_win_rate_pct': 0.0,
            'failure_reasons': [f"Insufficient synthetic sample size: {sample_size} < {min_sample_size}"],
            'evidence_payload': {}
        }

    base_brier_sum = 0.0
    base_staked = 0.0
    base_pnl = 0.0
    base_wins = 0

    cand_brier_sum = 0.0
    cand_staked = 0.0
    cand_pnl = 0.0
    cand_wins = 0
    cand_count = 0

    for d in decisions:
        y = 1.0 if d['status'] == 'won' else 0.0
        p_base = d['probability']
        stake = float(d['payload'].get('stake', 1.0))
        pnl = d['pnl']

        base_brier_sum += (p_base - y) ** 2
        base_staked += stake
        base_pnl += pnl
        if d['status'] == 'won':
            base_wins += 1

        p_cand, include_bet = apply_hypothesis_simulation(d, record)
        if include_bet and p_cand is not None:
            cand_count += 1
            cand_brier_sum += (p_cand - y) ** 2
            cand_staked += stake
            cand_pnl += pnl
            if d['status'] == 'won':
                cand_wins += 1

    base_brier = base_brier_sum / sample_size
    base_roi = (base_pnl / base_staked * 100.0) if base_staked > 0 else 0.0
    base_wr = (base_wins / sample_size * 100.0)

    if cand_count > 0:
        cand_brier = cand_brier_sum / cand_count
        cand_roi = (cand_pnl / cand_staked * 100.0) if cand_staked > 0 else 0.0
        cand_wr = (cand_wins / cand_count * 100.0)
    else:
        cand_brier = base_brier
        cand_roi = base_roi
        cand_wr = base_wr

    brier_improvement = base_brier - cand_brier
    roi_delta = cand_roi - base_roi
    failures = []

    is_quarantined = (
        record.league in ('CHALLENGER', 'ITF')
        or 'challenger' in str(record.segment).lower()
        or 'challenger' in str(record.title).lower()
    )
    if is_quarantined:
        failures.append("Segment is under quarantine; autonomous live promotion disabled")
    if brier_improvement < -0.001:
        failures.append(f"Calibration worsened: delta {brier_improvement:.4f} < -0.001")
    if roi_delta < -0.01:
        failures.append(f"Economic return degraded: ROI delta {roi_delta:.2f}% < 0.0%")
    if brier_improvement < 0.0005 and roi_delta < 0.20:
        failures.append(f"Insignificant improvement: delta Brier {brier_improvement:.4f} < 0.0005 and ROI delta {roi_delta:.2f}% < 0.20%")
    if cand_count < min_sample_size:
        failures.append(f"Too few bets retained after filtering: {cand_count} < {min_sample_size}")

    passed = len(failures) == 0
    return {
        'passed': passed,
        'sample_size': sample_size,
        'baseline_brier': round(base_brier, 4),
        'candidate_brier': round(cand_brier, 4),
        'brier_improvement': round(brier_improvement, 4),
        'baseline_roi_pct': round(base_roi, 2),
        'candidate_roi_pct': round(cand_roi, 2),
        'roi_delta_pct': round(roi_delta, 2),
        'baseline_win_rate_pct': round(base_wr, 1),
        'candidate_win_rate_pct': round(cand_wr, 1),
        'failure_reasons': failures,
        'evidence_payload': {
            'retained_bets_count': cand_count,
            'candidate_pnl': round(cand_pnl, 2),
            'baseline_pnl': round(base_pnl, 2),
            'synthetic_replay_source': 'bet_outcomes'
        }
    }


def run_crucible_walk_forward(
    record: ResearchRecord,
    conn: sqlite3.Connection,
    min_sample_size: int = 4
) -> CrucibleResult:
    """Executes out-of-time walk-forward evaluation of a candidate hypothesis."""
    cur = conn.cursor()
    cur.execute("""
        SELECT d.payload, d.status, d.pnl, d.outcome_evidence
        FROM system_decisions d
        WHERE d.status IN ('won', 'lost')
        ORDER BY d.issued_at ASC
    """)
    rows = cur.fetchall()

    decisions = []
    for r in rows:
        payload_raw, status, pnl_raw, ev_raw = r[0], r[1], r[2], r[3]
        payload = json.loads(payload_raw) if isinstance(payload_raw, str) else payload_raw
        if not isinstance(payload, dict):
            continue

        league = payload.get('league')
        if league != record.league:
            continue

        odds = float(payload.get('reference_odds') or payload.get('odds') or 2.0)
        prob = float(payload.get('probability') or 0.5)

        decisions.append({
            'payload': payload,
            'status': status,
            'pnl': float(pnl_raw) if pnl_raw is not None else 0.0,
            'odds': odds,
            'probability': prob
        })

    sample_size = len(decisions)
    failures = []

    if sample_size < min_sample_size:
        # Fallback to broader synthetic archive from bet_outcomes
        synthetic = run_synthetic_historical_replay(record, conn, min_sample_size=min_sample_size)
        if synthetic.get('sample_size', 0) >= min_sample_size:
            return CrucibleResult(
                hypothesis_id=record.hypothesis_id,
                segment=record.segment,
                evaluated_at=datetime.now(timezone.utc).isoformat(),
                passed=synthetic['passed'],
                sample_size=synthetic['sample_size'],
                baseline_brier=synthetic['baseline_brier'],
                candidate_brier=synthetic['candidate_brier'],
                brier_improvement=synthetic['brier_improvement'],
                baseline_roi_pct=synthetic['baseline_roi_pct'],
                candidate_roi_pct=synthetic['candidate_roi_pct'],
                roi_delta_pct=synthetic['roi_delta_pct'],
                baseline_win_rate_pct=synthetic['baseline_win_rate_pct'],
                candidate_win_rate_pct=synthetic['candidate_win_rate_pct'],
                failure_reasons=synthetic['failure_reasons'],
                evidence_payload={'synthetic_replay': True, **synthetic.get('evidence_payload', {})}
            )
        return CrucibleResult(
            hypothesis_id=record.hypothesis_id,
            segment=record.segment,
            evaluated_at=datetime.now(timezone.utc).isoformat(),
            passed=False,
            sample_size=sample_size,
            baseline_brier=0.0,
            candidate_brier=0.0,
            brier_improvement=0.0,
            baseline_roi_pct=0.0,
            candidate_roi_pct=0.0,
            roi_delta_pct=0.0,
            baseline_win_rate_pct=0.0,
            candidate_win_rate_pct=0.0,
            failure_reasons=[f"Insufficient sample size: {sample_size} < {min_sample_size}"]
        )

    # 1. Compute Baseline Metrics
    base_brier_sum = 0.0
    base_staked = 0.0
    base_pnl = 0.0
    base_wins = 0

    cand_brier_sum = 0.0
    cand_staked = 0.0
    cand_pnl = 0.0
    cand_wins = 0
    cand_count = 0

    for d in decisions:
        y = 1.0 if d['status'] == 'won' else 0.0
        p_base = d['probability']
        stake = float(d['payload'].get('stake', 1.0))
        pnl = d['pnl']

        base_brier_sum += (p_base - y) ** 2
        base_staked += stake
        base_pnl += pnl
        if d['status'] == 'won':
            base_wins += 1

        # Simulate Candidate
        p_cand, include_bet = apply_hypothesis_simulation(d, record)
        if include_bet and p_cand is not None:
            cand_count += 1
            cand_brier_sum += (p_cand - y) ** 2
            cand_staked += stake
            cand_pnl += pnl
            if d['status'] == 'won':
                cand_wins += 1

    base_brier = base_brier_sum / sample_size
    base_roi = (base_pnl / base_staked * 100.0) if base_staked > 0 else 0.0
    base_wr = (base_wins / sample_size * 100.0)

    if cand_count > 0:
        cand_brier = cand_brier_sum / cand_count
        cand_roi = (cand_pnl / cand_staked * 100.0) if cand_staked > 0 else 0.0
        cand_wr = (cand_wins / cand_count * 100.0)
    else:
        cand_brier = base_brier
        cand_roi = base_roi
        cand_wr = base_wr

    brier_improvement = base_brier - cand_brier  # Positive is good
    roi_delta = cand_roi - base_roi

    # Dynamic Multi-Window Rolling Historical Research Check
    # Validates candidate across short-term momentum (20 games), mid-term regime (50 games), and full sample
    rolling_windows = {}
    for w_name, w_size in (('short_window_20', 20), ('mid_window_50', 50)):
        if len(decisions) >= w_size:
            w_dec = decisions[-w_size:]
            w_base_pnl = sum(d['pnl'] for d in w_dec)
            w_base_stk = sum(float(d['payload'].get('stake', 1.0)) for d in w_dec)
            w_base_roi = (w_base_pnl / w_base_stk * 100.0) if w_base_stk > 0 else 0.0

            w_cand_pnl = 0.0
            w_cand_stk = 0.0
            w_cand_cnt = 0
            for d in w_dec:
                p_c, inc = apply_hypothesis_simulation(d, record)
                if inc and p_c is not None:
                    w_cand_cnt += 1
                    w_cand_pnl += d['pnl']
                    w_cand_stk += float(d['payload'].get('stake', 1.0))
            w_cand_roi = (w_cand_pnl / w_cand_stk * 100.0) if w_cand_stk > 0 else 0.0
            delta_w = round(w_cand_roi - w_base_roi, 2)
            rolling_windows[w_name] = {
                'window_games': w_size,
                'baseline_roi_pct': round(w_base_roi, 2),
                'candidate_roi_pct': round(w_cand_roi, 2),
                'roi_delta_pct': delta_w,
                'retained_bets': w_cand_cnt
            }
            if delta_w < -3.0:
                failures.append(f"Recent rolling window ({w_name}) degraded by {delta_w}% ROI")

    # Chronological Expanding Walk-Forward Folds (strictly out-of-time fold stability check)
    chronological_folds = {}
    if len(decisions) >= 8:
        n_dec = len(decisions)
        f1_start, f1_end = max(2, int(n_dec * 0.40)), max(4, int(n_dec * 0.70))
        fold_slices = (('oos_fold_1', decisions[f1_start:f1_end]), ('oos_fold_2', decisions[f1_end:]))
        degraded_folds = 0
        for f_name, f_dec in fold_slices:
            if not f_dec:
                continue
            f_base_brier = sum((d['probability'] - (1.0 if d['status'] == 'won' else 0.0)) ** 2 for d in f_dec) / len(f_dec)
            f_base_stk = sum(float(d['payload'].get('stake', 1.0)) for d in f_dec)
            f_base_roi = (sum(d['pnl'] for d in f_dec) / f_base_stk * 100.0) if f_base_stk > 0 else 0.0

            f_cand_brier_s, f_cand_pnl, f_cand_stk, f_cand_cnt = 0.0, 0.0, 0.0, 0
            for d in f_dec:
                p_c, inc = apply_hypothesis_simulation(d, record)
                if inc and p_c is not None:
                    f_cand_cnt += 1
                    y_f = 1.0 if d['status'] == 'won' else 0.0
                    f_cand_brier_s += (p_c - y_f) ** 2
                    f_cand_pnl += d['pnl']
                    f_cand_stk += float(d['payload'].get('stake', 1.0))
            f_cand_brier = (f_cand_brier_s / f_cand_cnt) if f_cand_cnt > 0 else f_base_brier
            f_cand_roi = (f_cand_pnl / f_cand_stk * 100.0) if f_cand_stk > 0 else f_base_roi
            f_brier_imp = round(f_base_brier - f_cand_brier, 4)
            f_roi_delta = round(f_cand_roi - f_base_roi, 2)
            chronological_folds[f_name] = {
                'fold_size': len(f_dec),
                'retained_bets': f_cand_cnt,
                'brier_improvement': f_brier_imp,
                'roi_delta_pct': f_roi_delta,
            }
            if f_roi_delta < -3.0 and f_brier_imp < -0.002:
                degraded_folds += 1
        if len(decisions) >= 16 and degraded_folds >= 2:
            failures.append("Candidate degraded both chronological out-of-time walk-forward folds")

    # Acceptance Gates
    is_quarantined = (
        record.league in ('CHALLENGER', 'ITF')
        or 'challenger' in str(record.segment).lower()
        or 'challenger' in str(record.title).lower()
    )
    if is_quarantined:
        failures.append("Segment is under quarantine; autonomous live promotion disabled")
    if brier_improvement < -0.001:
        failures.append(f"Calibration worsened: delta {brier_improvement:.4f} < -0.001")
    if roi_delta < -0.01:
        failures.append(f"Economic return degraded: ROI delta {roi_delta:.2f}% < 0.0%")
    if brier_improvement < 0.0005 and roi_delta < 0.20:
        failures.append(f"Insignificant improvement: delta Brier {brier_improvement:.4f} < 0.0005 and ROI delta {roi_delta:.2f}% < 0.20%")
    if cand_count < min_sample_size:
        failures.append(f"Too few bets retained after filtering: {cand_count} < {min_sample_size}")

    passed = len(failures) == 0

    try:
        from .verbose_logger import get_verbose_logger
        get_verbose_logger().trace_crucible(
            segment=str(record.segment),
            model_name=str(record.hypothesis_id),
            phase="walk_forward",
            metric="roi_delta_pct",
            value=float(roi_delta),
            threshold=0.20,
            passed=passed,
            sample_size=int(sample_size),
            details={
                "brier_improvement": round(brier_improvement, 4),
                "baseline_roi_pct": round(base_roi, 2),
                "candidate_roi_pct": round(cand_roi, 2),
                "retained_bets": int(cand_count),
                "failure_reasons": failures,
            },
        )
    except Exception:
        pass

    return CrucibleResult(
        hypothesis_id=record.hypothesis_id,
        segment=record.segment,
        evaluated_at=datetime.now(timezone.utc).isoformat(),
        passed=passed,
        sample_size=sample_size,
        baseline_brier=round(base_brier, 4),
        candidate_brier=round(cand_brier, 4),
        brier_improvement=round(brier_improvement, 4),
        baseline_roi_pct=round(base_roi, 2),
        candidate_roi_pct=round(cand_roi, 2),
        roi_delta_pct=round(roi_delta, 2),
        baseline_win_rate_pct=round(base_wr, 1),
        candidate_win_rate_pct=round(cand_wr, 1),
        failure_reasons=failures,
        evidence_payload={
            'retained_bets_count': cand_count,
            'candidate_pnl': round(cand_pnl, 2),
            'baseline_pnl': round(base_pnl, 2),
            'multi_window_rolling_evaluation': rolling_windows,
            'chronological_walk_forward_folds': chronological_folds,
        }
    )
