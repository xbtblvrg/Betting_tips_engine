"""Autonomous Funnel Proportionality & High-Velocity Throughput Supervisor.

Constitutional Mandates (AGENTS.md Commandments 1, 2, 3, 5, 6, 7 & 8):
1. Prime Financial Optimization: Minimum 10.0% sustained weekly ROI & cumulative PnL uptrend.
2. Non-Negotiable Volume Floor: Strictly >= 100 funded recommendations per Budapest day.
3. Closed-Loop 4-Tier Pipeline Supervision:
   - Funnel 1 (Tier 1 R&D Backlog -> Candidate Synthesis):
     Audits demoted markets in research_training and enforces proportional AI synthesis
     prioritizing the 10 supreme leagues (NBA, NFL, NHL, MLS, NCAAF, UCL, EPL, MLB, ATP, WTA)
     and Polymarket Dual Reachable Markets.
   - Funnel 2 (Tier 1 -> Tier 2 Admission & Expansion):
     Guarantees that 100% of qualified candidate models (N_oos >= 5, ROI_oos >= +3.5%, positive Brier)
     are instantly batch-admitted into the Shadow Incubator ($0.00 virtual stakes).
   - Funnel 3 (Tier 2 Forward-Testing Velocity):
     Measures shadow wager generation cadence per incubating market, distinguishing
     legitimate off-season dormancy from active-season execution stalls.
   - Funnel 4 (Tier 2 -> Tier 3 Crucible Graduation):
     Tracks maturation pipeline (N >= 25) and auto-graduates qualifying models into live
     Tier 3 Stake execution under continuous fractional Kelly sizing ($0.50-$8.00).
   - Funnel 5 (Tier 3 Live Production Volume Floor):
     Supervises progress toward the 100 picks/day floor, diagnoses exact bottlenecks
     (fixtures, market coverage, EV hurdles, bankroll caps), and auto-heals choke points.
   - Funnel 6 (Tier 3 -> Tier 4 Elite Polymarket Promotion):
     Promotes Tier 3 markets with verified live settled profit into Tier 4 Polymarket CLOB.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
import hashlib
import json
import logging
import math
import time
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo
from contextlib import closing

import numpy as np

from .contracts import (
    get_sport_priority,
    is_dual_reachable_contract,
    is_preferred_alpha_league,
    is_supported_stake_contract,
)
from .domain import utcnow
from .io_utils import atomic_json
from .providers import DATA

log = logging.getLogger(__name__)

BUDAPEST_TZ = ZoneInfo("Europe/Budapest")
SUPERVISOR_STATUS_FILE = "funnel_proportionality_status.json"


@dataclass
class StageFunnelMetrics:
    stage_name: str
    input_backlog: int
    output_throughput: int
    conversion_rate_pct: float
    is_healthy: bool
    chokepoint_reason: Optional[str] = None
    actionable_remedy: Optional[str] = None


@dataclass
class FunnelSupervisionReport:
    audited_at: str
    budapest_date: str
    funnel_stages: Dict[str, Any]
    proportionality_indices: Dict[str, float]
    daily_volume_telemetry: Dict[str, Any]
    bottlenecks_detected: List[Dict[str, Any]]
    actions_executed: List[str]
    system_status: str  # 'OPTIMAL', 'ADAPTIVE_HEALING', 'BOTTLENECK_DETECTED'

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class FunnelProportionalitySupervisor:
    """Supervises end-to-end quantitative throughput across all 4 tiers and self-heals bottlenecks."""

    def __init__(self, data_dir: Path = DATA):
        self.data_dir = Path(data_dir or DATA)
        self.incubator_db = self.data_dir / "shadow_incubator.sqlite3"
        self.engine_db = self.data_dir / "engine.sqlite3"
        self.status_file = self.data_dir / SUPERVISOR_STATUS_FILE

    def audit_and_heal(self, force: bool = False, read_only: bool = False) -> FunnelSupervisionReport:
        """Executes a full multi-stage funnel audit and (when read_only=False) triggers autonomous self-healing."""
        is_prod = (self.data_dir.resolve() == DATA.resolve())
        if is_prod and not force:
            cache = getattr(FunnelProportionalitySupervisor, '_prod_funnel_cache', None)
            if cache and (time.monotonic() - cache[0]) < 60.0:
                return cache[1]
        now_dt = utcnow()
        now_bp = datetime.now(BUDAPEST_TZ)
        bp_date_str = now_bp.strftime("%Y-%m-%d")
        bp_day_start = now_bp.replace(hour=0, minute=0, second=0, microsecond=0)
        bp_day_start_utc_iso = bp_day_start.astimezone(timezone.utc).isoformat()
        now_iso = now_dt.isoformat()

        actions_executed: List[str] = []
        bottlenecks: List[Dict[str, Any]] = []

        # =========================================================================
        # 1. AUDIT STAGE 1 & 2: Tier 1 R&D Backlog -> Tier 2 Incubator Admission
        # =========================================================================
        t1_total = 0
        t1_research = 0
        t2_incubating = 0
        t3_graduated = 0
        unadmitted_candidates: List[Tuple[Optional[str], str, Any]] = []

        if self.incubator_db.exists():
            try:
                with closing(sqlite3.connect(f"file:{self.incubator_db.resolve()}?mode=ro", uri=True, timeout=10.0)) as conn:
                    cur = conn.cursor()
                    phases = cur.execute("SELECT incubation_phase, count(*) FROM demoted_markets GROUP BY incubation_phase").fetchall()
                    for p_name, cnt in phases:
                        if p_name == "research_training":
                            t1_research = cnt
                        elif p_name == "incubating_with_new_model":
                            t2_incubating = cnt
                    t1_total = t1_research + t2_incubating

                    t3_graduated = cur.execute("SELECT count(*) FROM graduated_markets").fetchone()[0]

                    # Scan for verified candidates ready in ai_synthesis_feedback_loop that are not yet admitted,
                    # strictly prioritizing the 10 Supreme Priority Leagues:
                    # NBA > NFL > NHL > MLS > NCAAF > UCL > EPL > MLB > ATP > WTA
                    cur.execute("""
                        SELECT dm.id, dm.segment_key, fb.model_id, fb.class_name,
                               fb.oos_sample_size, fb.oos_win_rate, fb.oos_simulated_roi,
                               fb.oos_delta_brier, fb.oos_max_drawdown
                        FROM demoted_markets dm
                        JOIN ai_synthesis_feedback_loop fb ON dm.segment_key = fb.segment_key
                        WHERE dm.incubation_phase = 'research_training'
                          AND fb.oos_delta_brier > 0.0
                          AND fb.oos_simulated_roi >= 0.035
                          AND COALESCE(fb.oos_max_drawdown, 0.0) < 0.25
                          AND (
                              fb.crucible_passed = 1
                              OR fb.oos_sample_size >= 10
                          )
                        ORDER BY 
                          CASE 
                            WHEN dm.league = 'NBA' THEN 1
                            WHEN dm.league = 'NFL' THEN 2
                            WHEN dm.league = 'NHL' THEN 3
                            WHEN dm.league = 'MLS' THEN 4
                            WHEN dm.league = 'NCAAF' THEN 5
                            WHEN dm.league = 'UCL' THEN 6
                            WHEN dm.league = 'EPL' THEN 7
                            WHEN dm.league = 'MLB' THEN 8
                            WHEN dm.league = 'ATP' THEN 9
                            WHEN dm.league = 'WTA' THEN 10
                            ELSE 99
                          END ASC,
                          fb.crucible_passed DESC,
                          fb.oos_simulated_roi DESC,
                          fb.oos_sample_size DESC
                        LIMIT 250
                    """)
                    unadmitted_rows = cur.fetchall()
                    seen_segs: Set[str] = set()
                    models_dir = self.data_dir.parent / "src" / "betting_engine" / "sandbox_models" / "generated"
                    from .historical_trainer import CandidateTrainingResult
                    from .tournament_engine import TournamentEngine
                    t_eng = TournamentEngine(self.data_dir)
                    t_reg = t_eng.load_registry()
                    rejected_sigs = set(t_reg.get('rejected', []))

                    for r in unadmitted_rows:
                        d_id, seg_key, mid, cname, oos_n, oos_wr, oos_roi, oos_br, oos_dd = r
                        if seg_key in seen_segs:
                            continue
                        model_sig_hash = hashlib.sha256(f"{mid}:1.0.0:{cname}".encode('utf-8')).hexdigest()
                        if model_sig_hash in rejected_sigs:
                            continue
                        p_file = models_dir / f"{mid}.py"
                        if not p_file.exists():
                            p_file = Path("src/betting_engine/sandbox_models/generated") / f"{mid}.py"
                        if p_file.exists():
                            seen_segs.add(seg_key)
                            cand = CandidateTrainingResult(
                                segment_key=seg_key,
                                model_id=mid,
                                model_archetype=cname,
                                model_params={'source_file': f"{mid}.py"},
                                train_sample_size=0,
                                oos_sample_size=oos_n or 0,
                                oos_win_rate=oos_wr or 0.0,
                                oos_simulated_roi=oos_roi or 0.0,
                                oos_delta_brier=oos_br or 0.0,
                                oos_max_drawdown=oos_dd or 0.0,
                                is_qualified=True,
                                scorecard_s=100.0,
                            )
                            unadmitted_candidates.append((d_id, seg_key, cand))
            except Exception as e_audit:
                log.warning("[SUPERVISOR_AUDIT] Error auditing Tier 1/2: %s", e_audit)

        unadmitted_count = len(unadmitted_candidates)
        if unadmitted_count > 0:
            bottlenecks.append({
                "stage": "tier1_to_tier2",
                "severity": "HIGH",
                "message": f"Found {unadmitted_count} verified candidate models with positive OOS edge in Tier 1 R&D that have not been admitted into Tier 2.",
                "action": "Triggering high-velocity batch admission into Tier 2."
            })
            # AUTONOMOUS HEALING ACTION 1: Batch admit verified candidates into Tier 2
            if not read_only:
                try:
                    from .demoted_market_bridge import DemotedMarketIncubationBridge
                    bridge = DemotedMarketIncubationBridge(self.data_dir)
                    batch_res = bridge.batch_admit_champions(unadmitted_candidates)
                    admitted_n = batch_res.get('admitted_count', 0)
                    if admitted_n > 0:
                        actions_executed.append(f"Batch admitted {admitted_n} candidate models into Tier 2 Shadow Incubator.")
                        t2_incubating += admitted_n
                        t1_research = max(0, t1_research - admitted_n)
                except Exception as e_adm:
                    log.error("[SUPERVISOR_HEAL] Failed batch admission: %s", e_adm)

        # =========================================================================
        # 2. AUDIT STAGE 3: Tier 2 Shadow Wager Generation Velocity
        # =========================================================================
        shadow_wagers_today = 0
        shadow_wagers_7d = 0
        stagnant_markets_count = 0
        dormant_offseason_count = 0
        active_wager_markets = 0

        if self.incubator_db.exists():
            try:
                with closing(sqlite3.connect(f"file:{self.incubator_db.resolve()}?mode=ro", uri=True, timeout=10.0)) as conn:
                    cur = conn.cursor()
                    start_today_iso = bp_day_start_utc_iso
                    start_7d_iso = (now_dt - timedelta(days=7)).isoformat()

                    cur.execute("SELECT count(*) FROM incubated_wagers WHERE captured_at >= ?", (start_today_iso,))
                    shadow_wagers_today = cur.fetchone()[0]

                    cur.execute("SELECT count(*) FROM incubated_wagers WHERE captured_at >= ?", (start_7d_iso,))
                    shadow_wagers_7d = cur.fetchone()[0]

                    cur.execute("""
                        SELECT count(DISTINCT league || '|' || scope || '|' || family)
                        FROM incubated_wagers
                        WHERE captured_at >= ?
                    """, (start_7d_iso,))
                    active_wager_markets = cur.fetchone()[0]

                    # Detect dormant off-season leagues (e.g., MLB in November/winter, WNBA)
                    cur.execute("""
                        SELECT league, count(*) 
                        FROM demoted_markets 
                        WHERE incubation_phase = 'incubating_with_new_model'
                        GROUP BY league
                    """)
                    for lg, count_lg in cur.fetchall():
                        if lg in ('MLB', 'WNBA') and now_dt.month in (11, 12, 1, 2, 3):
                            dormant_offseason_count += count_lg

                    stagnant_markets_count = max(0, t2_incubating - active_wager_markets - dormant_offseason_count)
            except Exception as e_wager:
                log.warning("[SUPERVISOR_AUDIT] Error auditing shadow wagers: %s", e_wager)

        avg_wagers_per_market = round(shadow_wagers_today / max(1, t2_incubating - dormant_offseason_count), 2)
        if stagnant_markets_count > 25 and t2_incubating >= 50:
            bottlenecks.append({
                "stage": "tier2_wager_generation",
                "severity": "MEDIUM",
                "message": f"{stagnant_markets_count} incubating markets have received 0 shadow wagers in the past 7 days outside of off-season leagues.",
                "action": "Ensuring tournament engine mapping and schedule discovery are refreshed."
            })

        # =========================================================================
        # 3. AUDIT STAGE 4: Tier 2 -> Tier 3 Crucible Graduation Velocity
        # =========================================================================
        mature_candidates: List[Dict[str, Any]] = []
        failing_probation: List[Dict[str, Any]] = []

        if self.incubator_db.exists():
            try:
                with closing(sqlite3.connect(f"file:{self.incubator_db.resolve()}?mode=ro", uri=True, timeout=10.0)) as conn:
                    cur = conn.cursor()
                    cur.execute("""
                        SELECT dm.segment_key, dm.incubated_model_id, dm.demoted_at,
                               COUNT(DISTINCT COALESCE(NULLIF(w.game_id, ''), NULLIF(w.fixture_id, ''), w.id)) as n_settled,
                               sum(case when w.result = 'won' then 1 else 0 end) as n_won,
                               avg(w.pnl) as avg_roi,
                               sum(w.pnl) as total_pnl,
                               avg(w.brier_market - w.brier_model) as brier_skill
                        FROM demoted_markets dm
                        JOIN incubated_wagers w
                          ON w.model_id = dm.incubated_model_id
                         AND w.status = 'settled'
                         AND w.result IN ('won', 'lost')
                         AND dm.league = w.league AND dm.scope = w.scope
                         AND (dm.sub_family IS NULL OR dm.sub_family = '' OR dm.sub_family = dm.family OR dm.sub_family = w.sub_family)
                         AND (dm.admitted_to_incubator_at IS NULL OR w.settled_at >= dm.admitted_to_incubator_at)
                        WHERE dm.incubation_phase = 'incubating_with_new_model'
                          AND dm.incubated_model_id IS NOT NULL
                          AND dm.incubated_model_id != ''
                          AND dm.incubated_model_id != 'baseline'
                        GROUP BY dm.segment_key, dm.incubated_model_id
                        HAVING COUNT(DISTINCT COALESCE(NULLIF(w.game_id, ''), NULLIF(w.fixture_id, ''), w.id)) >= 25
                    """)
                    for row in cur.fetchall():
                        seg_k, m_id, d_at, n_set, n_w, a_roi, tot_pnl, br_skill = row
                        if a_roi >= 0.035 and (br_skill is not None and br_skill > 0.0) and tot_pnl > 0.0:
                            mature_candidates.append({
                                'segment_key': seg_k,
                                'model_id': m_id,
                                'sample_size': n_set,
                                'roi': a_roi,
                                'pnl': tot_pnl,
                                'brier_skill': br_skill or 0.0,
                            })
                        elif a_roi < -0.05 or tot_pnl < -5.0:
                            failing_probation.append({
                                'segment_key': seg_k,
                                'model_id': m_id,
                                'sample_size': n_set,
                                'roi': a_roi,
                                'pnl': tot_pnl,
                            })
            except Exception as e_mat:
                log.warning("[SUPERVISOR_AUDIT] Error auditing mature candidates: %s", e_mat)

        if mature_candidates:
            bottlenecks.append({
                "stage": "tier2_to_tier3_graduation",
                "severity": "CRITICAL",
                "message": f"Detected {len(mature_candidates)} mature Tier 2 models that meet all Crucible graduation criteria (N >= 25, ROI >= +3.5%) but are not yet graduated.",
                "action": "Triggering autonomous Crucible re-graduation into Tier 3 live execution."
            })
            # AUTONOMOUS HEALING ACTION 2: Auto-graduate mature models
            if not read_only:
                try:
                    from .shadow_market_incubator import ShadowMarketIncubator
                    smi = ShadowMarketIncubator(self.data_dir)
                    newly_grads = smi.evaluate_graduation()
                    if newly_grads:
                        actions_executed.append(f"Auto-graduated {len(newly_grads)} mature markets into Tier 3 live execution.")
                        t3_graduated += len(newly_grads)
                except Exception as e_grad:
                    log.error("[SUPERVISOR_HEAL] Failed auto-graduation: %s", e_grad)

        if failing_probation and not read_only:
            # AUTONOMOUS HEALING ACTION 3: Evict failing probation models back to Tier 1 R&D
            try:
                from .shadow_market_incubator import ShadowMarketIncubator
                smi = ShadowMarketIncubator(self.data_dir)
                evict_res = smi.evaluate_tier2_lifecycle()
                evicted_count = evict_res.get('evicted_count', 0)
                if evicted_count > 0:
                    actions_executed.append(f"Evicted {evicted_count} failing Tier 2 models back to Tier 1 R&D for re-synthesis.")
            except Exception as e_evict:
                log.error("[SUPERVISOR_HEAL] Failed eviction: %s", e_evict)

        # =========================================================================
        # 4. AUDIT STAGE 5: Tier 3 Live Production Volume Floor (>= 100 Picks/Day)
        # =========================================================================
        funded_picks_today = 0
        total_decisions_today = 0
        volume_fulfillment_pct = 0.0
        blocked_reasons: Counter = Counter()

        if self.engine_db.exists():
            try:
                with closing(sqlite3.connect(f"file:{self.engine_db.resolve()}?mode=ro", uri=True, timeout=10.0)) as conn:
                    cur = conn.cursor()
                    cur.execute("""
                        SELECT payload
                        FROM system_decisions
                        WHERE issued_at >= ?
                    """, (bp_day_start_utc_iso,))
                    for (p_str,) in cur.fetchall():
                        total_decisions_today += 1
                        try:
                            p = json.loads(p_str)
                            stake = float(p.get('stake', 0.0) or 0.0)
                            if stake > 0.0:
                                funded_picks_today += 1
                            else:
                                code = p.get('allocation_code', 'unknown')
                                blocked_reasons[code] += 1
                        except Exception:
                            pass
            except Exception as e_dec:
                log.warning("[SUPERVISOR_AUDIT] Error auditing live decisions: %s", e_dec)

        volume_fulfillment_pct = round((funded_picks_today / 100.0) * 100.0, 1)
        volume_gap = max(0, 100 - funded_picks_today)

        if volume_gap > 0:
            bottlenecks.append({
                "stage": "tier3_volume_floor",
                "severity": "HIGH" if now_bp.hour >= 18 and funded_picks_today < 70 else "MEDIUM",
                "message": f"Daily volume currently at {funded_picks_today}/100 picks ({volume_fulfillment_pct}% of mandate). Shortfall: {volume_gap} picks.",
                "blocked_reasons_summary": dict(blocked_reasons.most_common(5)),
                "action": "Unclogging Tier 3 market universe and verifying 72-hour liquidity horizon."
            })
            # AUTONOMOUS HEALING ACTION 4: Proportional R&D Enqueueing for Priority Leagues
            if not read_only:
                try:
                    self._enqueue_priority_league_synthesis()
                    actions_executed.append("Enqueued priority AI synthesis jobs for under-represented liquid league markets.")
                except Exception as e_enq:
                    log.debug("[SUPERVISOR_HEAL] Could not enqueue priority synthesis: %s", e_enq)

        # =========================================================================
        # 5. AUDIT STAGE 6: Tier 3 -> Tier 4 Elite Polymarket CLOB Promotion
        # =========================================================================
        tier4_eligible_count = 0
        tier4_active_count = 0
        stake_alpha_segments_count = 0
        if self.engine_db.exists():
            try:
                from .segment_scoreboard import compute_segment_scoreboard
                from .polymarket_executor import PolymarketAutonomousExecutor
                with closing(sqlite3.connect(f"file:{self.engine_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                    sb = compute_segment_scoreboard(conn)
                    alpha_segs = sb.get("alpha_segments", [])
                    expl_segs = sb.get("exploration_segments", [])
                    stake_alpha_segments_count = len(alpha_segs)
                    poly_exec = PolymarketAutonomousExecutor(db_path=self.engine_db, dry_run=True)
                    tier4_eligible_segs = []
                    dual_active = []
                    seen_s_keys: Set[str] = set()
                    for s in (alpha_segs + expl_segs):
                        s_id = s.get('segment') if isinstance(s, dict) else str(s)
                        if not s_id or s_id in seen_s_keys:
                            continue
                        seen_s_keys.add(s_id)
                        lg_s = s.get('league', '') if isinstance(s, dict) else s.split('|')[0]
                        sc_s = s.get('scope', 'full_game') if isinstance(s, dict) else (s.split('|')[1] if len(s.split('|')) > 1 else 'full_game')
                        fam_s = s.get('family', 'totals') if isinstance(s, dict) else (s.split('|')[2] if len(s.split('|')) > 2 else 'totals')
                        is_t4, _, _ = poly_exec.is_market_eligible(
                            league=lg_s,
                            scope=sc_s,
                            market_family=fam_s,
                            require_tier_4=True,
                        )
                        if is_t4:
                            tier4_eligible_segs.append(s)
                            if is_dual_reachable_contract(lg_s, sc_s, fam_s):
                                dual_active.append(s)
                    tier4_eligible_count = len(tier4_eligible_segs)
                    tier4_active_count = len(dual_active)
            except Exception as e_t4:
                log.warning("[SUPERVISOR_AUDIT] Error auditing Tier 4: %s", e_t4)

        # Calculate Proportionality Ratios
        synthesis_to_admission_ratio = round((t2_incubating / max(1, t1_total)) * 100.0, 2)
        admission_to_graduation_ratio = round((t3_graduated / max(1, t2_incubating)) * 100.0, 2)

        stages_summary = {
            "tier1_backlog": {
                "research_training_count": t1_research,
                "unadmitted_ready_candidates": unadmitted_count,
                "status": "HEALTHY" if unadmitted_count == 0 else "BACKLOG_WAITING_ADMISSION"
            },
            "tier2_incubator": {
                "active_incubating_count": t2_incubating,
                "expansion_ratio_pct": synthesis_to_admission_ratio,
                "shadow_wagers_today": shadow_wagers_today,
                "avg_wagers_per_market": avg_wagers_per_market,
                "stagnant_markets_count": stagnant_markets_count,
                "dormant_offseason_count": dormant_offseason_count,
                "mature_graduation_candidates": len(mature_candidates),
                "failing_probation_candidates": len(failing_probation),
                "status": "EXPANDING" if t2_incubating >= 100 else "GROWTH_REQUIRED"
            },
            "tier3_production": {
                "graduated_markets_count": t3_graduated,
                "funded_picks_today": funded_picks_today,
                "daily_volume_floor": 100,
                "volume_fulfillment_pct": volume_fulfillment_pct,
                "volume_gap": volume_gap,
                "status": "COMPLIANT" if funded_picks_today >= 100 else "VOLUME_SHORTFALL"
            },
            "tier4_polymarket": {
                "eligible_alpha_segments": tier4_eligible_count,
                "active_dual_reachable_count": tier4_active_count,
                "stake_alpha_segments_count": stake_alpha_segments_count,
                "status": "ACTIVE" if tier4_active_count > 0 else "QUALIFYING"
            }
        }

        overall_status = "OPTIMAL"
        if bottlenecks:
            overall_status = "ADAPTIVE_HEALING" if actions_executed else "BOTTLENECK_DETECTED"

        report = FunnelSupervisionReport(
            audited_at=now_iso,
            budapest_date=bp_date_str,
            funnel_stages=stages_summary,
            proportionality_indices={
                "t1_to_t2_expansion_pct": synthesis_to_admission_ratio,
                "t2_to_t3_conversion_pct": admission_to_graduation_ratio,
                "daily_volume_progress_pct": volume_fulfillment_pct,
            },
            daily_volume_telemetry={
                "funded_today": funded_picks_today,
                "total_decisions_today": total_decisions_today,
                "blocked_candidates_by_code": dict(blocked_reasons.most_common(5)),
            },
            bottlenecks_detected=bottlenecks,
            actions_executed=actions_executed,
            system_status=overall_status,
        )

        if not read_only:
            try:
                atomic_json(self.status_file, report.to_dict())
                from .verbose_logger import get_verbose_logger
                get_verbose_logger(self.data_dir).log_event(
                    "funnel_proportionality_supervisor",
                    "funnel_audit_completed",
                    f"4-Tier Funnel Audit: status={overall_status}, bottlenecks={len(bottlenecks)}, actions={len(actions_executed)}",
                    data=report.to_dict(),
                    level=logging.DEBUG,
                )
            except Exception as e_save:
                log.warning("Could not persist funnel supervision status: %s", e_save)

        if is_prod:
            FunnelProportionalitySupervisor._prod_funnel_cache = (time.monotonic(), report)
        return report

    def _enqueue_priority_league_synthesis(self) -> None:
        """Autonomously enqueues targeted AI model synthesis jobs for demoted markets in priority leagues.

        Prevents Head-of-Line starvation by:
        1. Filtering out segments already queued/running or completed within the 6h cooldown BEFORE slicing.
        2. Prioritizing full_game core markets (moneyline/spreads/totals/team totals) and least-recently screened markets.
        3. Enforcing a per-league diversity cap (max 3 per league per pass, backfilled if slots remain) so NBA
           cannot starve NFL, NHL, EPL, UCL, MLS, NCAAM, NCAAW, or ATP Tier 1 markets.
        """
        if not self.engine_db.exists() or not self.incubator_db.exists():
            return

        priority_leagues = ['NBA', 'NFL', 'NHL', 'MLS', 'NCAAF', 'NCAAM', 'NCAAW', 'UCL', 'EPL', 'MLB', 'ATP', 'WTA']
        core_subfamilies = {'moneyline', 'spreads', 'totals', 'home_total', 'away_total'}
        to_enqueue = []

        now_dt = utcnow()
        now_iso = now_dt.isoformat()
        requeue_cutoff_iso = (now_dt - timedelta(hours=6)).isoformat()

        # Pre-fetch recently completed or currently active priority_model_synthesis job IDs so
        # cooldown segments never consume the top-15 budget, AND cap total active/queued queue
        # depth to MAX_ACTIVE_PRIORITY_SYNTH so the supervisor cannot flood learning_jobs.
        MAX_ACTIVE_PRIORITY_SYNTH = 15
        recent_or_active_ids: set[str] = set()
        active_queue_count = 0
        try:
            with closing(sqlite3.connect(f"file:{self.engine_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as eng_ro:
                for jid, jstatus in eng_ro.execute(
                    """
                    SELECT id, status FROM learning_jobs
                    WHERE kind = 'priority_model_synthesis'
                      AND (
                          status IN ('queued', 'running', 'retry')
                          OR (status IN ('completed', 'superseded') AND updated_at > ?)
                      )
                    """,
                    (requeue_cutoff_iso,),
                ).fetchall():
                    if jid:
                        recent_or_active_ids.add(str(jid))
                    if jstatus in ('queued', 'running', 'retry'):
                        active_queue_count += 1
        except Exception:
            pass

        available_slots = MAX_ACTIVE_PRIORITY_SYNTH - active_queue_count
        if available_slots <= 0:
            return

        try:
            from .contracts import get_live_active_leagues
            live_active = get_live_active_leagues(self.data_dir)
            placeholders = ', '.join('?' for _ in priority_leagues)
            with closing(sqlite3.connect(f"file:{self.incubator_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as inc_conn:
                cur = inc_conn.cursor()
                cur.execute(
                    f"""
                    SELECT segment_key, league, scope, family, sub_family, last_screened_at
                    FROM demoted_markets
                    WHERE incubation_phase = 'research_training'
                      AND league IN ({placeholders})
                    """,
                    priority_leagues,
                )
                rows = cur.fetchall()
                eligible = []
                for r in rows:
                    seg_key = str(r[0])
                    jid = f"funnel_priority_synth_{hashlib.sha256(seg_key.encode()).hexdigest()[:16]}"
                    if jid in recent_or_active_ids:
                        continue
                    eligible.append(r)
                if live_active:
                    pool = [r for r in eligible if str(r[1] or '').upper().strip() in live_active]
                else:
                    pool = eligible

                def _market_tier_rank(scope: Any, fam: Any, sub_fam: Any) -> int:
                    sc_l = str(scope or 'full_game').lower().strip()
                    leaf = str(sub_fam or fam or '').lower().strip()
                    if sc_l == 'full_game' and leaf in core_subfamilies:
                        return 0
                    if leaf in core_subfamilies:
                        return 1
                    return 2

                pool.sort(key=lambda r: (
                    0 if str(r[1] or '').upper().strip() in live_active else 1,
                    _market_tier_rank(r[2], r[3], r[4]),
                    0 if is_dual_reachable_contract(r[1], r[2], r[3], r[4] or '') else 1,
                    str(r[5] or ''),
                    get_sport_priority(r[1]),
                    str(r[0]),
                ))

                # Fair per-league round-robin cap (max 3 per league first, then backfill up to available_slots)
                per_league: Dict[str, int] = {}
                overflow = []
                for r in pool:
                    lg_u = str(r[1] or '').upper().strip()
                    if len(to_enqueue) < available_slots and per_league.get(lg_u, 0) < 3:
                        to_enqueue.append(r[:5])
                        per_league[lg_u] = per_league.get(lg_u, 0) + 1
                    else:
                        overflow.append(r[:5])
                if len(to_enqueue) < available_slots:
                    to_enqueue.extend(overflow[: available_slots - len(to_enqueue)])
        except Exception:
            return

        if not to_enqueue:
            return
        try:
            with closing(sqlite3.connect(str(self.engine_db), timeout=30.0)) as eng_conn:
                cur_eng = eng_conn.cursor()
                for seg_key, lg, sc, fam, sub_fam in to_enqueue:
                    # Deduplication guard: Check if an active/queued job already exists for this exact segment
                    cur_eng.execute("""
                        SELECT 1 FROM learning_jobs 
                        WHERE kind = 'priority_model_synthesis' 
                          AND status IN ('queued', 'running', 'retry')
                          AND payload LIKE ?
                        LIMIT 1
                    """, (f'%"{seg_key}"%',))
                    if cur_eng.fetchone():
                        continue

                    job_id = f"funnel_priority_synth_{hashlib.sha256(seg_key.encode()).hexdigest()[:16]}"
                    payload = {
                        'segment_key': seg_key,
                        'league': lg,
                        'scope': sc,
                        'family': fam,
                        'sub_family': sub_fam,
                        'priority_rank': get_sport_priority(lg),
                        'is_dual_reachable': is_dual_reachable_contract(lg, sc, fam, sub_fam or ''),
                        'directive': f"High-priority R&D model synthesis to clear Tier 1 bottleneck for {seg_key}."
                    }
                    cur_eng.execute("""
                        INSERT INTO learning_jobs (id, kind, league, status, created_at, updated_at, next_attempt, attempts, payload)
                        VALUES (?, 'priority_model_synthesis', ?, 'queued', ?, ?, ?, 0, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            status = CASE
                                WHEN learning_jobs.status IN ('completed', 'superseded')
                                 AND learning_jobs.updated_at <= ?
                                THEN 'queued'
                                ELSE learning_jobs.status
                            END,
                            next_attempt = CASE
                                WHEN learning_jobs.status IN ('completed', 'superseded')
                                 AND learning_jobs.updated_at <= ?
                                THEN excluded.next_attempt
                                ELSE learning_jobs.next_attempt
                            END,
                            updated_at = CASE
                                WHEN learning_jobs.status IN ('completed', 'superseded')
                                 AND learning_jobs.updated_at <= ?
                                THEN excluded.updated_at
                                ELSE learning_jobs.updated_at
                            END,
                            payload = excluded.payload
                    """, (job_id, lg, now_iso, now_iso, now_iso, json.dumps(payload), requeue_cutoff_iso, requeue_cutoff_iso, requeue_cutoff_iso))
                eng_conn.commit()
        except Exception as e_enq:
            log.debug("Priority synthesis enqueue error: %s", e_enq)


def get_latest_funnel_supervision_status(data_dir: Path = DATA) -> Dict[str, Any]:
    """Retrieves the latest persisted funnel proportionality status."""
    path = data_dir / SUPERVISOR_STATUS_FILE
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "status": "not_initialized",
        "system_status": "PENDING",
        "funnel_stages": {},
        "bottlenecks_detected": [],
    }
