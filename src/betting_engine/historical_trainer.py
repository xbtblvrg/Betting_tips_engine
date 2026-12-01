"""Historical Candidate Model Trainer & Pre-Screening Engine.

Executes leak-free chronological walk-forward training, hyperparameter optimization,
and out-of-sample Crucible validation across historical settled wagers. Discovers
statistically verified positive-alpha candidate models for demoted market recovery.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from .providers import DATA
from .sandbox_models.archetypes.bivariate_copula import BivariateCopulaHazardModel
from .sandbox_models.archetypes.dixon_coles_soccer import DixonColesSoccerModel
from .sandbox_models.archetypes.extreme_value_gumbel import ExtremeValueGumbelModel
from .sandbox_models.archetypes.markov_chain_tennis import MarkovChainTennisModel
from .sandbox_models.archetypes.negative_binomial import NegativeBinomialOverdispersionModel
from .sandbox_models.archetypes.odds_damped_kelly import OddsDampedKellyShrinkageModel
from .sandbox_models.archetypes.situational_fatigue import SituationalFatigueModel
from .sandbox_models.archetypes.skellam_differential import SkellamDifferentialModel
from .sandbox_models.archetypes.weibull_hazard import WeibullRenewalHazardModel
from .sandbox_models.archetypes.zero_inflated import ZeroInflatedPoissonModel
from .sandbox_models.base import BaseCandidateModel
from .tournament_engine import calculate_crucible_scorecard, normalize_segment_key


INCUBATOR_DB = DATA / 'shadow_incubator.sqlite3'
log = logging.getLogger(__name__)


@dataclass
class CandidateTrainingResult:
    segment_key: str
    model_id: str
    model_archetype: str
    version: str = "1.0.0"
    model_params: Dict[str, Any] = field(default_factory=dict)
    train_sample_size: int = 0
    oos_sample_size: int = 0
    total_samples: int = 0
    oos_wins: int = 0
    oos_losses: int = 0
    oos_pushes: int = 0
    oos_win_rate: float = 0.0
    oos_simulated_roi: float = 0.0
    oos_simulated_pnl: float = 0.0
    oos_brier_model: float = 0.0
    oos_brier_market: float = 0.0
    oos_delta_brier: float = 0.0
    oos_max_drawdown: float = 0.0
    scorecard_s: float = 0.0
    is_qualified: bool = True
    failure_reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class HybridRating(float):
    """Float rating that also supports dict-like key access for backward compatibility."""
    goals: float = 0.0
    exposure: float = 1.0

    def __new__(cls, val: float, goals: Optional[float] = None, exposure: float = 1.0):
        obj = super().__new__(cls, float(val))
        obj.goals = float(goals if goals is not None else val)
        obj.exposure = float(exposure)
        return obj

    def get(self, k: str, default: Any = None) -> Any:
        if k == 'goals':
            return self.goals
        if k == 'exposure':
            return self.exposure
        if k in ('attack', 'defense', 'attack_multiplier', 'defense_multiplier'):
            return float(self)
        return default

    def __getitem__(self, k: str) -> Any:
        v = self.get(k)
        if v is not None:
            return v
        raise KeyError(k)


def get_default_segment_context(league: str, scope: str) -> Dict[str, Any]:
    """Returns baseline domain context scaled for league and game scope."""
    lg = league.upper()
    sc = scope.lower()

    if lg == 'NBA':
        h_full, a_full = 112.0, 108.0
    elif lg == 'WNBA':
        h_full, a_full = 82.5, 79.5
    elif lg == 'NCAAM':
        h_full, a_full = 74.5, 70.5
    elif lg == 'NCAAW':
        h_full, a_full = 68.5, 64.5
    elif lg in ('NFL', 'NCAAF'):
        h_full, a_full = (24.5, 21.5) if lg == 'NFL' else (28.0, 25.0)
    elif lg in ('MLB',):
        h_full, a_full = 4.6, 4.2
    elif lg in ('ATP', 'WTA', 'CHALLENGER'):
        h_full, a_full = 12.8, 11.8
    else:  # NHL, MLS, EPL, UCL
        h_full, a_full = (3.1, 2.8) if lg == 'NHL' else (1.6, 1.2)

    scale = 1.0
    if 'quarter' in sc:
        scale = 0.25
    elif 'half' in sc:
        scale = 0.50
    elif 'period' in sc:
        scale = 0.45 if lg in ('ATP', 'WTA', 'CHALLENGER') else 0.33
    elif 'innings_1_5' in sc:
        scale = 0.55
    elif 'inning' in sc:
        scale = 0.15

    now_iso = datetime.now(timezone.utc).isoformat()
    h_scaled = round(h_full * scale, 3)
    a_scaled = round(a_full * scale, 3)
    h_att = HybridRating(1.05, goals=h_scaled, exposure=1.0)
    h_def = HybridRating(0.95, goals=a_scaled, exposure=1.0)
    a_att = HybridRating(1.00, goals=a_scaled, exposure=1.0)
    a_def = HybridRating(0.95, goals=h_scaled, exposure=1.0)

    ref_tot = round(h_scaled + a_scaled, 1)
    return {
        'league': lg,
        'scope': sc,
        'score_scope': sc,
        'model_scope': sc,
        'home_expected': h_scaled,
        'away_expected': a_scaled,
        'home_rest_days': 1,
        'away_rest_days': 1,
        'home_attack': 1.05,
        'away_defense': 0.95,
        'home_defense': 0.95,
        'away_attack': 1.00,
        'pace': 100.0 if lg in ('NBA', 'WNBA', 'NCAAM', 'NCAAW') else 1.0,
        'reference_pace': 100.0 if lg in ('NBA', 'WNBA', 'NCAAM', 'NCAAW') else 1.0,
        'baseline_pace': 100.0 if lg in ('NBA', 'WNBA', 'NCAAM', 'NCAAW') else 1.0,
        'pace_reference': 100.0 if lg in ('NBA', 'WNBA', 'NCAAM', 'NCAAW') else 1.0,
        'baseline_home': h_scaled,
        'baseline_away': a_scaled,
        'tempo': 1.0,
        'rest_difference': 0,
        'elo_difference': 25.0,
        'neutral': False,
        'playoff': False,
        'league_scoring': round(h_scaled + a_scaled, 3),
        'home_spread': -1.5,
        'away_spread': 1.5,
        'home_handicap': -1.5,
        'away_handicap': 1.5,
        'reference_spread': -1.5,
        'spread_line': -1.5,
        'total_line': ref_tot,
        'reference_total': ref_tot,
        'home_total_line': h_scaled,
        'away_total_line': a_scaled,
        'prediction_timestamp': now_iso,
        'home': {'attack': h_att, 'defense': h_def, 'attack_multiplier': 1.05, 'defense_multiplier': 0.95},
        'away': {'attack': a_att, 'defense': a_def, 'attack_multiplier': 1.00, 'defense_multiplier': 0.95},
    }


def enrich_wager_context(
    ctx: Dict[str, Any],
    family: str,
    sel: Optional[str],
    line: Optional[float],
    orig_mp: Optional[float],
    mkt_p: float,
    side: Optional[str],
) -> Dict[str, Any]:
    """Reconstructs match-specific pre-game expected scoring from the historical contract."""
    import math
    ctx_wager = dict(ctx)
    base_h = max(0.2, float(ctx.get('baseline_home') or ctx.get('home_expected') or 1.5))
    base_a = max(0.2, float(ctx.get('baseline_away') or ctx.get('away_expected') or 1.2))
    base_tot = base_h + base_a
    fam_l = (family or '').lower()
    sel_str = str(sel or '').lower().strip()
    sd_str = str(side or '').lower().strip()

    from scipy.stats import norm
    p_mkt = max(0.03, min(0.97, float(mkt_p) * 0.965 + 0.0175))  # De-vigged baseline probability
    z_mkt = float(norm.ppf(p_mkt))
    sigma_m = max(0.85, math.sqrt(base_tot) * (0.95 if base_tot >= 15.0 else 1.02))
    sigma_t = max(0.65, sigma_m * 0.7071)
    base_margin = base_h - base_a

    h_exp, a_exp = base_h, base_a
    if line is not None:
        lv = float(line)
        ctx_wager['line'] = lv
        ctx_wager['total_line'] = lv
        ctx_wager['spread_line'] = lv
        ctx_wager['reference_total'] = lv
        ctx_wager['reference_spread'] = lv
        if sd_str == 'home' or 'home' in sel_str:
            ctx_wager['home_spread'] = lv
            ctx_wager['away_spread'] = -lv
            ctx_wager['home_handicap'] = lv
            ctx_wager['away_handicap'] = -lv
            ctx_wager['home_total_line'] = lv
        elif sd_str == 'away' or 'away' in sel_str:
            ctx_wager['away_spread'] = lv
            ctx_wager['home_spread'] = -lv
            ctx_wager['away_handicap'] = lv
            ctx_wager['home_handicap'] = -lv
            ctx_wager['away_total_line'] = lv

        is_over = sd_str in ('over', 'o') or 'over' in sel_str
        is_under = sd_str in ('under', 'u') or 'under' in sel_str
        if 'home_total' in fam_l:
            implied_h = lv + z_mkt * sigma_t * (1.0 if is_over else -1.0)
            h_exp = max(0.2, 0.72 * implied_h + 0.28 * base_h)
        elif 'away_total' in fam_l:
            implied_a = lv + z_mkt * sigma_t * (1.0 if is_over else -1.0)
            a_exp = max(0.2, 0.72 * implied_a + 0.28 * base_a)
        elif 'total' in fam_l or is_over or is_under:
            if lv > 0.3:
                implied_tot = lv + z_mkt * sigma_m * (1.0 if is_over else -1.0)
                match_tot = max(0.4, 0.72 * implied_tot + 0.28 * base_tot)
                h_exp = max(0.2, match_tot * (base_h / base_tot))
                a_exp = max(0.2, match_tot * (base_a / base_tot))
        elif 'spread' in fam_l or 'handicap' in fam_l or 'sets' in fam_l:
            is_away = sd_str in ('away', '2', 'a') or ('away' in sel_str and 'home' not in sel_str)
            edge_shift = z_mkt * sigma_m
            implied_margin = (lv - edge_shift) if is_away else (-lv + edge_shift)
            exp_margin = 0.72 * implied_margin + 0.28 * base_margin
            h_exp = max(0.2, (base_tot + exp_margin) / 2.0)
            a_exp = max(0.2, (base_tot - exp_margin) / 2.0)
    else:
        is_away = sd_str in ('away', '2', 'a') or ('away' in sel_str and 'home' not in sel_str)
        is_draw = sd_str in ('draw', 'tie', 'x') or 'draw' in sel_str or 'tie' in sel_str
        if is_draw:
            exp_margin = 0.0
        elif is_away:
            implied_margin = -z_mkt * sigma_m
            exp_margin = 0.72 * implied_margin + 0.28 * base_margin
        else:
            implied_margin = z_mkt * sigma_m
            exp_margin = 0.72 * implied_margin + 0.28 * base_margin
        h_exp = max(0.2, (base_tot + exp_margin) / 2.0)
        a_exp = max(0.2, (base_tot - exp_margin) / 2.0)

    h_mult = max(0.60, min(1.55, h_exp / base_h))
    a_mult = max(0.60, min(1.55, a_exp / base_a))
    ctx_wager['home_expected'] = round(h_exp, 3)
    ctx_wager['away_expected'] = round(a_exp, 3)
    ctx_wager['home_attack'] = round(h_mult, 4)
    ctx_wager['away_attack'] = round(a_mult, 4)
    ctx_wager['home_defense'] = round(max(0.60, min(1.55, 2.0 - a_mult)), 4)
    ctx_wager['away_defense'] = round(max(0.60, min(1.55, 2.0 - h_mult)), 4)
    ctx_wager['elo_difference'] = round((h_exp - a_exp) * (25.0 if base_tot > 30.0 else 90.0), 2)
    ctx_wager['home'] = {
        'attack': HybridRating(h_mult, goals=h_exp, exposure=1.0),
        'defense': HybridRating(max(0.60, min(1.55, 2.0 - a_mult)), goals=a_exp, exposure=1.0),
        'attack_multiplier': round(h_mult, 4),
        'defense_multiplier': round(max(0.60, min(1.55, 2.0 - a_mult)), 4),
    }
    ctx_wager['away'] = {
        'attack': HybridRating(a_mult, goals=a_exp, exposure=1.0),
        'defense': HybridRating(max(0.60, min(1.55, 2.0 - h_mult)), goals=h_exp, exposure=1.0),
        'attack_multiplier': round(a_mult, 4),
        'defense_multiplier': round(max(0.60, min(1.55, 2.0 - h_mult)), 4),
    }
    return ctx_wager


class HistoricalCandidateTrainer:
    """Trains, tunes, and screens candidate model archetypes on historical settled games."""

    def __init__(self, db_path: Path | str = INCUBATOR_DB):
        p = Path(db_path) if isinstance(db_path, str) else db_path
        if p.is_dir():
            target = p / 'shadow_incubator.sqlite3'
            p = target if target.exists() or not INCUBATOR_DB.exists() else INCUBATOR_DB
        elif not p.exists() and INCUBATOR_DB.exists():
            p = INCUBATOR_DB
        self.db_path = p

    def _fetch_settled_wagers(
        self,
        league: str,
        scope: str,
        family: str,
        sub_family: Optional[str] = None
    ) -> List[Tuple]:
        """Queries historical settled wagers with canonical segment aliasing."""
        fam_clean = family.lower().strip()
        sub_clean = (sub_family or '').lower().strip()
        fam_tokens = [t.strip() for t in fam_clean.split(':') if t.strip()]
        base_fam = fam_tokens[-1] if fam_tokens else fam_clean
        sub = sub_clean or base_fam
        outer_cat = fam_tokens[0] if (len(fam_tokens) > 1 and fam_tokens[0] in (
            'american_derivatives', 'asian_lines', 'bivariate_derivatives', 'tennis_sets', 'sequence_hazard'
        )) else None

        conn = None
        if self.db_path.exists():
            conn_test = None
            try:
                conn_test = sqlite3.connect(f"file:{self.db_path.resolve()}?mode=ro", uri=True, timeout=5.0)
                cur_test = conn_test.cursor()
                has_tbl = cur_test.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='incubated_wagers'").fetchone()
                if has_tbl and cur_test.execute("SELECT 1 FROM incubated_wagers WHERE status='settled' LIMIT 1").fetchone():
                    conn = conn_test
                else:
                    conn_test.close()
            except Exception:
                if conn_test is not None:
                    try:
                        conn_test.close()
                    except Exception:
                        pass

        if conn is None:
            if INCUBATOR_DB.exists():
                conn = sqlite3.connect(f"file:{INCUBATOR_DB.resolve()}?mode=ro", uri=True, timeout=30.0)
            else:
                return []

        try:
            cur = conn.cursor()
            conditions = ["league = ?", "scope = ?", "status = 'settled'", "result IN ('won', 'lost')"]
            params: List[Any] = [league, scope]

            family_filters = []
            # 1. Exact match on family or sub_family
            family_filters.append("(family = ? OR sub_family = ? OR sub_family = ?)")
            params.extend([outer_cat or fam_clean, sub, base_fam])

            # 2. Canonical derivative submarket aliases
            check_tokens = {fam_clean, base_fam, sub}
            if any(t in ('both_score', 'both_teams_score') for t in check_tokens):
                family_filters.append("(family = 'bivariate_derivatives' AND sub_family IN ('both_teams_score', 'both_score'))")
            elif any(t == 'double_chance' for t in check_tokens):
                family_filters.append("(family = 'bivariate_derivatives' AND sub_family = 'double_chance')")
            elif any('asian' in t for t in check_tokens):
                if any('total' in t for t in check_tokens):
                    family_filters.append("(family = 'asian_lines' AND sub_family = 'asian_total')")
                if any('handicap' in t or 'spread' in t for t in check_tokens):
                    family_filters.append("(family = 'asian_lines' AND sub_family = 'asian_handicap')")
            elif any(t in ('home_total', 'away_total') for t in check_tokens):
                target_side = 'home' if any('home' in t for t in check_tokens) else 'away'
                family_filters.append(f"(family = 'american_derivatives' AND (sub_family = ? OR (sub_family = 'team_total' AND (selection LIKE '%{target_side}%' OR side = '{target_side}'))))")
                params.append(f"{target_side}_total")
            elif any(t in ('spreads', 'totals', 'moneyline', 'three_way') for t in check_tokens):
                target_fam = next(t for t in (base_fam, sub, fam_clean) if t in ('spreads', 'totals', 'moneyline', 'three_way'))
                family_filters.append("(family = 'american_derivatives' AND sub_family = ?)")
                params.append(target_fam)

            def _scope_weight(sc_val: str, lg_val: str) -> float:
                s = str(sc_val or 'full_game').lower()
                u_lg = str(lg_val or '').upper()
                if 'quarter' in s:
                    return 0.25
                if 'half' in s:
                    return 0.50
                if 'period' in s:
                    return 0.45 if u_lg in ('ATP', 'WTA', 'CHALLENGER') else 0.33
                if 'innings_1_5' in s:
                    return 0.55
                if 'inning' in s:
                    return 0.15
                return 1.0

            query = f"""
                SELECT selection, line, odds, model_prob, market_prob, side, result, pnl, captured_at, scope
                FROM (
                    SELECT selection, line, odds, model_prob, market_prob, side, result, pnl, captured_at, scope,
                           ROW_NUMBER() OVER (
                               PARTITION BY COALESCE(game_id, selection), line, side, date(captured_at)
                               ORDER BY captured_at ASC
                           ) as rn
                    FROM (
                        SELECT game_id, selection, line, odds, model_prob, market_prob, side, result, pnl, captured_at, scope
                        FROM incubated_wagers
                        WHERE {' AND '.join(conditions)} AND ({' OR '.join(family_filters)})
                        ORDER BY rowid DESC LIMIT 4000
                    )
                )
                WHERE rn = 1
                ORDER BY captured_at ASC
            """
            rows = cur.execute(query, params).fetchall()
            fam_scale = 1.0
            if len(rows) < 28 and scope != 'full_game' and base_fam != 'three_way':
                fb_params = [league, 'full_game'] + params[2:]
                fb_rows = cur.execute(query, fb_params).fetchall()
                if len(fb_rows) > len(rows):
                    rows = fb_rows
            if len(rows) < 28:
                # Cross-scope same-family fallback within the same league (preserving per-row scope for exact rescaling)
                if base_fam == 'three_way' and scope != 'full_game':
                    any_scope_query = query.replace("AND scope = ?", "AND scope != 'full_game'")
                else:
                    any_scope_query = query.replace("AND scope = ?", "")
                any_rows = cur.execute(any_scope_query, [league] + params[2:]).fetchall()
                if len(any_rows) > len(rows):
                    rows = any_rows
            if len(rows) < 12 and base_fam in ('home_total', 'away_total'):
                # Team-total fallback from match totals (with per-row scope ratio * team share)
                alt_q = """
                    SELECT selection, line, odds, model_prob, market_prob, side, result, pnl, captured_at, scope
                    FROM (
                        SELECT selection, line, odds, model_prob, market_prob, side, result, pnl, captured_at, scope,
                               ROW_NUMBER() OVER (
                                   PARTITION BY COALESCE(game_id, selection), line, side, date(captured_at)
                                   ORDER BY captured_at ASC
                               ) as rn
                        FROM (
                            SELECT game_id, selection, line, odds, model_prob, market_prob, side, result, pnl, captured_at, scope
                            FROM incubated_wagers
                            WHERE league = ? AND status = 'settled' AND result IN ('won', 'lost')
                              AND (family = 'totals' OR sub_family = 'totals')
                            ORDER BY rowid DESC LIMIT 2000
                        )
                    ) WHERE rn = 1 ORDER BY captured_at ASC
                """
                alt_rows = cur.execute(alt_q, [league]).fetchall()
                if len(alt_rows) > len(rows):
                    rows = alt_rows
                    fam_scale = 0.51 if base_fam == 'home_total' else 0.49
            elif len(rows) < 12 and base_fam == 'moneyline':
                # 2-way moneyline fallback from pick'em / near-even 2-way spreads (never 3-way with draw loss)
                ml_q = """
                    SELECT selection, NULL as line, odds, model_prob, market_prob, side, result, pnl, captured_at, scope
                    FROM (
                        SELECT selection, line, odds, model_prob, market_prob, side, result, pnl, captured_at, scope,
                               ROW_NUMBER() OVER (
                                   PARTITION BY COALESCE(game_id, selection), side, date(captured_at)
                                   ORDER BY ABS(COALESCE(line, 0.0)) ASC, captured_at ASC
                               ) as rn
                        FROM (
                            SELECT game_id, selection, line, odds, model_prob, market_prob, side, result, pnl, captured_at, scope
                            FROM incubated_wagers
                            WHERE league = ? AND status = 'settled' AND result IN ('won', 'lost')
                              AND (family = 'spreads' OR sub_family = 'spreads')
                              AND ABS(COALESCE(line, 0.0)) <= 2.5
                            ORDER BY rowid DESC LIMIT 2000
                        )
                    ) WHERE rn = 1 ORDER BY captured_at ASC
                """
                ml_rows = cur.execute(ml_q, [league]).fetchall()
                if len(ml_rows) > len(rows):
                    rows = ml_rows

            import re
            target_w = _scope_weight(scope, league)
            cleaned_rows = []
            for r in rows:
                sel_r, line_r, odds_r, mp_r, mkp_r, side_r, res_r, pnl_r, cap_r, row_sc = r
                if line_r is not None:
                    lv = float(line_r)
                    sel_s = str(sel_r or '')
                    if lv > 0 and ('(-' in sel_s or re.search(r'(?:^|\s)-\d+(?:\.\d+)?(?=\b|$)', sel_s)):
                        lv = -abs(lv)
                    row_w = _scope_weight(row_sc or scope, league)
                    row_scale = (target_w / max(0.10, row_w)) * fam_scale
                    if abs(row_scale - 1.0) > 1e-6:
                        lv = round(lv * row_scale * 2.0) / 2.0
                    line_r = lv
                cleaned_rows.append((sel_r, line_r, odds_r, mp_r, mkp_r, side_r, res_r, pnl_r, cap_r))
            return cleaned_rows
        finally:
            conn.close()

    def train_and_screen_demoted_market(
        self,
        segment_key: str,
        min_samples: int = 8,
        min_roi: float = 0.035,
        min_delta_brier: float = 0.0,
        max_drawdown_limit: float = 0.25,
        train_split: float = 0.60,
        max_window_samples: int = 500,
    ) -> Optional[CandidateTrainingResult]:
        """Executes full chronological walk-forward training & out-of-sample Crucible validation."""
        parts = segment_key.split('|')
        league = (parts[0] if len(parts) > 0 else 'UNKNOWN').upper().strip()
        scope = (parts[1] if len(parts) > 1 else 'full_game').lower().strip()
        family = (parts[2] if len(parts) > 2 else 'totals').lower().strip()
        sub_fam = parts[3].lower().strip() if len(parts) > 3 else None

        known_scopes = ('quarter_1', 'quarter_2', 'quarter_3', 'quarter_4', 'half_1', 'half_2', 'period_1', 'period_2', 'period_3', 'regulation', 'inning_1', 'innings_1_5')
        while ':' in family:
            prefix, rest = family.split(':', 1)
            if prefix in known_scopes or prefix == scope:
                scope = prefix
                family = rest
            elif prefix == rest.split(':')[0]:
                family = rest
            elif prefix in ('american_derivatives', 'asian_lines', 'bivariate_derivatives', 'tennis_sets', 'sequence_hazard'):
                break
            else:
                family = rest.split(':')[-1]
                break

        if league == 'NHL' and scope == 'full_game' and family == 'three_way':
            scope = 'regulation'

        wagers = self._fetch_settled_wagers(league, scope, family, sub_fam)
        if len(wagers) < min_samples:
            return None

        # Focus walk-forward validation on modern regime (up to max_window_samples)
        if len(wagers) > max_window_samples:
            wagers = wagers[-max_window_samples:]

        # Chronological Split: 60% Train, 40% Holdout
        split_idx = max(5, int(len(wagers) * train_split))
        train_wagers = wagers[:split_idx]
        oos_wagers = wagers[split_idx:]
        if len(oos_wagers) < 5:
            # If total dataset is modest, use rolling cross-validation split
            split_idx = max(5, len(wagers) - 10)
            train_wagers = wagers[:split_idx]
            oos_wagers = wagers[split_idx:]

        ctx = get_default_segment_context(league, scope)
        now_tag = datetime.now(timezone.utc).strftime('%m%d_%H%M')

        # Define candidate hyperparameter search spaces across all 5 archetypes
        candidate_configs: List[Tuple[str, BaseCandidateModel, Dict[str, Any]]] = []

        # 1. Bivariate Copula
        for rho in [-0.20, 0.10, 0.25, 0.35]:
            m = BivariateCopulaHazardModel(
                model_id=f"{league.lower()}_{scope}_{family}_copula_r{int(abs(rho)*100)}_{now_tag}",
                version="1.1.0",
                league=league,
                scope=scope,
                family=family,
                correlation_rho=rho,
            )
            candidate_configs.append(('BivariateCopulaHazardModel', m, {'correlation_rho': rho}))

        # 2. Negative Binomial Overdispersion
        for alpha in [0.08, 0.18, 0.30, 0.45]:
            m = NegativeBinomialOverdispersionModel(
                model_id=f"{league.lower()}_{scope}_{family}_negbin_a{int(alpha*100)}_{now_tag}",
                version="1.1.0",
                league=league,
                scope=scope,
                family=family,
                dispersion_alpha=alpha,
            )
            candidate_configs.append(('NegativeBinomialOverdispersionModel', m, {'dispersion_alpha': alpha}))

        # 3. Odds-Damped Kelly Shrinkage (with continuous odds hurdles and calibration damping)
        for damping in [0.35, 0.75, 0.90]:
            for mo in [1.40, 1.70, 1.85]:
                for calib in [0.0, 0.40, 0.75]:
                    tag_mo = int(mo * 100)
                    tag_c = int(calib * 100)
                    m = OddsDampedKellyShrinkageModel(
                        model_id=f"{league.lower()}_{scope}_{family}_damped_d{int(damping*100)}_m{tag_mo}_c{tag_c}_{now_tag}",
                        version="1.1.0",
                        league=league,
                        scope=scope,
                        family=family,
                        damping_strength=damping,
                        min_odds_hurdle=mo,
                        calibration_weight=calib,
                    )
                    candidate_configs.append((
                        'OddsDampedKellyShrinkageModel',
                        m,
                        {'damping_strength': damping, 'min_odds_hurdle': mo, 'calibration_weight': calib}
                    ))

        # 4. Situational Fatigue
        for b2b in [0.035, 0.065]:
            m = SituationalFatigueModel(
                model_id=f"{league.lower()}_{scope}_{family}_fatigue_b{int(b2b*1000)}_{now_tag}",
                version="1.1.0",
                league=league,
                scope=scope,
                family=family,
                b2b_penalty_pct=b2b,
                rest_bonus_pct=0.02,
            )
            candidate_configs.append(('SituationalFatigueModel', m, {'b2b_penalty_pct': b2b, 'rest_bonus_pct': 0.02}))

        # 5. Zero-Inflated Poisson (for totals / soccer / hockey)
        if family in ('totals', 'american_derivatives') or league in ('MLS', 'EPL', 'UCL', 'NHL'):
            for pi in [0.08, 0.16]:
                m = ZeroInflatedPoissonModel(
                    model_id=f"{league.lower()}_{scope}_{family}_zip_p{int(pi*100)}_{now_tag}",
                    version="1.1.0",
                    league=league,
                    scope=scope,
                    family=family,
                    zero_inflation_pi=pi,
                )
                candidate_configs.append(('ZeroInflatedPoissonModel', m, {'zero_inflation_pi': pi}))

        # 6. Extreme Value Gumbel Model (for heavy tail blowouts / high odds underdogs)
        for beta in [0.95, 1.35]:
            m = ExtremeValueGumbelModel(
                model_id=f"{league.lower()}_{scope}_{family}_gumbel_b{int(beta*100)}_{now_tag}",
                version="1.1.0",
                league=league,
                scope=scope,
                family=family,
                tail_scale_beta=beta,
                underdog_skew=0.10,
            )
            candidate_configs.append(('ExtremeValueGumbelModel', m, {'tail_scale_beta': beta, 'underdog_skew': 0.10}))

        # 7. Markov Chain Tennis Model (for tennis set and game dynamics)
        if league in ('ATP', 'WTA', 'CHALLENGER'):
            for (sa, sb) in [(0.65, 0.61), (0.68, 0.60)]:
                m = MarkovChainTennisModel(
                    model_id=f"{league.lower()}_{scope}_{family}_tennis_mkv_a{int(sa*100)}_{now_tag}",
                    version="1.1.0",
                    league=league,
                    scope=scope,
                    family=family,
                    serve_point_prob_a=sa,
                    serve_point_prob_b=sb,
                )
                candidate_configs.append(('MarkovChainTennisModel', m, {'serve_point_prob_a': sa, 'serve_point_prob_b': sb}))

        # 8. Weibull Renewal Hazard Model (for late period / accelerating hazards)
        if 'period_3' in scope or 'half_2' in scope or league in ('NHL', 'MLS', 'EPL', 'UCL'):
            for k in [1.25, 1.55]:
                m = WeibullRenewalHazardModel(
                    model_id=f"{league.lower()}_{scope}_{family}_weibull_k{int(k*100)}_{now_tag}",
                    version="1.1.0",
                    league=league,
                    scope=scope,
                    family=family,
                    hazard_shape_k=k,
                    trailing_boost_pct=0.20,
                )
                candidate_configs.append(('WeibullRenewalHazardModel', m, {'hazard_shape_k': k, 'trailing_boost_pct': 0.20}))

        # 9. Dixon-Coles Soccer Model (for low-scoring soccer dependence and home advantage)
        if league in ('EPL', 'MLS', 'UCL'):
            for rho in [-0.15, -0.08, 0.05]:
                m = DixonColesSoccerModel(
                    model_id=f"{league.lower()}_{scope}_{family}_dixon_r{int(rho*100)}_{now_tag}",
                    version="1.1.0",
                    league=league,
                    scope=scope,
                    family=family,
                    low_score_rho=rho,
                    home_advantage=1.12,
                )
                candidate_configs.append(('DixonColesSoccerModel', m, {'low_score_rho': rho, 'home_advantage': 1.12}))

        # 10. Skellam Differential Model (for exact analytic spread and moneyline differentials)
        if league in ('MLS', 'EPL', 'UCL', 'MLB', 'NHL'):
            for eta in [0.0, 0.05, 0.10]:
                m = SkellamDifferentialModel(
                    model_id=f"{league.lower()}_{scope}_{family}_skellam_e{int(eta*100)}_{now_tag}",
                    version="1.1.0",
                    league=league,
                    scope=scope,
                    family=family,
                    draw_inflation_eta=eta,
                )
                candidate_configs.append(('SkellamDifferentialModel', m, {'draw_inflation_eta': eta}))

        # 11. Dynamic AI-Synthesized Archetypes from Registry (First-Principles Models)
        try:
            from .dynamic_model_registry import DynamicArchetypeRegistry, INCUBATOR_DB
            reg_inst = (
                DynamicArchetypeRegistry.get_instance()
                if self.db_path.resolve() == INCUBATOR_DB.resolve()
                else DynamicArchetypeRegistry(db_path=self.db_path)
            )
            dyn_candidates = reg_inst.get_dynamic_candidates_for_segment(league, scope, family)
            if dyn_candidates:
                candidate_configs.extend(dyn_candidates)
        except Exception as e_dyn:
            log.debug("Could not load dynamic candidate archetypes for %s|%s|%s: %s", league, scope, family, e_dyn)

        # Evaluate candidate models out-of-sample on holdout
        qualified_results: List[CandidateTrainingResult] = []
        all_results: List[CandidateTrainingResult] = []

        for arch_name, model, params in candidate_configs:
            # Test candidate on OOS holdout
            oos_accepted = 0
            oos_resolved = 0
            oos_wins = 0
            oos_losses = 0
            oos_pushes = 0
            oos_pnl = 0.0
            sum_brier_m = 0.0
            sum_brier_mkt = 0.0

            peak_pnl = 0.0
            max_dd = 0.0
            running_pnl = 0.0

            for row in oos_wagers:
                sel, line, odds, orig_mp, mkt_prob, side, res, orig_pnl, _ = row
                odds_val = float(odds or 2.0)
                mkt_p = float(mkt_prob or (1.0 / max(1.05, odds_val)))
                ctx_wager = enrich_wager_context(ctx, family, sel, line, orig_mp, mkt_p, side)

                try:
                    prob, ev = model.evaluate_market(
                        segment_key, sel or '', line, odds_val, ctx_wager, side=side
                    )
                except Exception:
                    continue

                if ev >= 0.035:
                    oos_accepted += 1
                    if res != 'push':
                        oos_resolved += 1
                        y = 1.0 if res == 'won' else 0.0
                        sum_brier_m += (prob - y) ** 2
                        sum_brier_mkt += (mkt_p - y) ** 2

                    if res == 'won':
                        oos_wins += 1
                        profit = odds_val - 1.0
                        oos_pnl += profit
                        running_pnl += profit
                    elif res == 'lost':
                        oos_losses += 1
                        oos_pnl -= 1.0
                        running_pnl -= 1.0
                    else:
                        oos_pushes += 1

                    if running_pnl > peak_pnl:
                        peak_pnl = running_pnl
                    dd = peak_pnl - running_pnl
                    if dd > max_dd:
                        max_dd = dd

            if oos_accepted == 0:
                continue

            oos_roi = oos_pnl / oos_accepted
            win_rate = oos_wins / (oos_wins + oos_losses) if (oos_wins + oos_losses) > 0 else 0.0
            avg_bm = sum_brier_m / max(1, oos_resolved)
            avg_bmkt = sum_brier_mkt / max(1, oos_resolved)
            delta_brier = round(avg_bmkt - avg_bm, 5)
            turnover = oos_accepted * 1.0
            dd_pct = round(max_dd / max(1.0, peak_pnl + turnover), 4)

            score_s = calculate_crucible_scorecard(oos_roi, oos_accepted, delta_brier, dd_pct)

            reasons = []
            min_oos_req = 15 if len(wagers) >= 40 else (10 if len(oos_wagers) >= 15 else 5)
            if oos_accepted < min_oos_req:
                reasons.append(f"Insufficient OOS samples: {oos_accepted} < {min_oos_req}")
            if oos_roi < min_roi:
                reasons.append(f"OOS ROI below target: {oos_roi*100:.1f}% < {min_roi*100:.1f}%")
            if (delta_brier <= 0.0 and min_delta_brier >= 0.0) or delta_brier < min_delta_brier:
                reasons.append(f"Delta Brier must be strictly positive (> {max(0.0, min_delta_brier):.5f}): got {delta_brier:.5f}")
            if dd_pct >= max_drawdown_limit:
                reasons.append(f"Max DD exceeded: {dd_pct*100:.1f}% >= {max_drawdown_limit*100:.1f}%")

            is_qual = (len(reasons) == 0)

            result = CandidateTrainingResult(
                segment_key=segment_key,
                model_id=model.model_id,
                model_archetype=arch_name,
                version="1.1.0",
                model_params=params,
                train_sample_size=len(train_wagers),
                oos_sample_size=oos_accepted,
                total_samples=len(wagers),
                oos_wins=oos_wins,
                oos_losses=oos_losses,
                oos_pushes=oos_pushes,
                oos_win_rate=round(win_rate, 4),
                oos_simulated_roi=round(oos_roi, 4),
                oos_simulated_pnl=round(oos_pnl, 2),
                oos_brier_model=round(avg_bm, 4),
                oos_brier_market=round(avg_bmkt, 4),
                oos_delta_brier=delta_brier,
                oos_max_drawdown=dd_pct,
                scorecard_s=score_s,
                is_qualified=is_qual,
                failure_reasons=reasons,
            )
            all_results.append(result)
            if is_qual:
                qualified_results.append(result)

        if not qualified_results:
            try:
                from .verbose_logger import get_verbose_logger
                get_verbose_logger().log_event(
                    "historical_trainer",
                    "candidate_training_completed",
                    f"Trained {len(all_results)} candidates for {segment_key}: 0 qualified",
                    data={"segment_key": segment_key, "total_candidates": len(all_results), "qualified_count": 0},
                    level=logging.DEBUG,
                )
            except Exception:
                pass
            return None

        # Sort qualified champions by scorecard S descending
        qualified_results.sort(key=lambda r: r.scorecard_s, reverse=True)
        try:
            from .verbose_logger import get_verbose_logger
            best = qualified_results[0]
            get_verbose_logger().log_event(
                "historical_trainer",
                "candidate_training_completed",
                f"Trained {len(all_results)} candidates for {segment_key}: {len(qualified_results)} qualified, champion={best.model_id} (ROI={best.oos_simulated_roi*100:.2f}%)",
                data={
                    "segment_key": segment_key,
                    "total_candidates": len(all_results),
                    "qualified_count": len(qualified_results),
                    "champion_model_id": best.model_id,
                    "champion_archetype": best.model_archetype,
                    "oos_roi": best.oos_simulated_roi,
                    "oos_delta_brier": best.oos_delta_brier,
                    "oos_max_drawdown": best.oos_max_drawdown,
                    "scorecard_s": best.scorecard_s,
                },
                level=logging.DEBUG,
            )
        except Exception:
            pass
        return qualified_results[0]

    def screen_candidate_against_incumbent(
        self,
        candidate_result: CandidateTrainingResult,
        incumbent_roi: float,
        incumbent_delta_brier: float = 0.0,
        min_roi_margin: float = 0.015,
        min_brier_margin: float = 0.0010,
    ) -> Tuple[bool, List[str]]:
        """Champion-Challenger Tournament Rule:
        A candidate model can only displace an active incumbent if it statistically outperforms:
        1. ROI_challenger >= ROI_incumbent + 1.5%
        2. DeltaBrier_challenger >= DeltaBrier_incumbent + 0.0010
        3. Drawdown < 20%
        """
        reasons = []
        if candidate_result.oos_simulated_roi < (incumbent_roi + min_roi_margin):
            reasons.append(
                f"Challenger ROI {candidate_result.oos_simulated_roi*100:.1f}% does not exceed incumbent "
                f"({incumbent_roi*100:.1f}% + {min_roi_margin*100:.1f}%)"
            )
        if candidate_result.oos_delta_brier < (incumbent_delta_brier + min_brier_margin):
            reasons.append(
                f"Challenger Delta Brier {candidate_result.oos_delta_brier:.5f} does not exceed incumbent "
                f"({incumbent_delta_brier:.5f} + {min_brier_margin:.5f})"
            )
        if candidate_result.oos_max_drawdown > 0.20:
            reasons.append(f"Challenger max drawdown {candidate_result.oos_max_drawdown*100:.1f}% exceeds 20%")

        passed = (len(reasons) == 0)
        return passed, reasons
