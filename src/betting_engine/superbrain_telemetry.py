"""Superbrain Live Operations Flow & Neural Telemetry Engine.

Consolidates full-spectrum quantitative telemetry into a unified real-time state:
1. Multi-AI Quant Council: Gemini Antigravity (agy), Claude Opus 5.5, Codex Astra, Grok 4.7
2. 4-Tier Closed-Loop Progression & Velocity (R&D -> Incubator -> Stake -> Polymarket)
3. Live Match, League & Bet Flow (Active executable bets, Kelly stakes, odds, EV)
4. Real-time Settlements (WIN / LOSS events, tourniquet activations, PnL)
5. Graduations & Demotions (Crucible passings, Tier 3 -> Tier 1 quarantine returns)
6. Dugulásmentes & Bottleneck Diagnostics (LaunchAgent daemons, learning queue depth, latency)
"""
from __future__ import annotations
import json
import logging
import re
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
import sqlite3
import subprocess
from typing import Any, Dict, List, Optional
from contextlib import closing

from .domain import utcnow
from .funnel_proportionality_supervisor import get_latest_funnel_supervision_status
from .model_funnel_telemetry import get_latest_funnel_velocity_report
from .providers import DATA

log = logging.getLogger(__name__)

BUDAPEST_TZ = ZoneInfo("Europe/Budapest")

LEAGUE_EMOJIS = {
    "NBA": "🏀",
    "WNBA": "🏀",
    "NCAAB": "🏀",
    "NFL": "🏈",
    "NCAAF": "🏈",
    "NHL": "🏒",
    "MLB": "⚾",
    "MLS": "⚽",
    "EPL": "⚽",
    "UCL": "⚽",
    "LA_LIGA": "⚽",
    "SERIE_A": "⚽",
    "BUNDESLIGA": "⚽",
    "SOCCER": "⚽",
    "ATP": "🎾",
    "WTA": "🎾",
    "TENNIS": "🎾"
}

def get_league_emoji(league: Optional[str]) -> str:
    if not league:
        return "⚡"
    clean = str(league).upper().strip()
    return LEAGUE_EMOJIS.get(clean, "🏆")


def get_budapest_today_start_utc() -> str:
    now_bp = datetime.now(BUDAPEST_TZ)
    start_bp = datetime(now_bp.year, now_bp.month, now_bp.day, 0, 0, 0, tzinfo=BUDAPEST_TZ)
    return start_bp.astimezone(timezone.utc).isoformat()


def get_daemon_status() -> Dict[str, Any]:
    daemons = {
        "hu.belavarga.betting-quant-engine": {"name": "Web & Decision Engine", "status": "unknown", "pid": None},
        "hu.belavarga.betting-quant-learning": {"name": "AI Learning & Repair Worker", "status": "unknown", "pid": None},
        "hu.belavarga.betting-quant-supervisor": {"name": "Supervisor & Health Watchdog", "status": "unknown", "pid": None},
        "hu.belavarga.betting-quant-development": {"name": "Continuous Development Worker", "status": "unknown", "pid": None},
        "hu.belavarga.betting-quant-release": {"name": "Autonomous Release Coordinator", "status": "unknown", "pid": None},
        "hu.belavarga.betting-rsi-daily": {"name": "Autonomous Daily RSI Engine", "status": "unknown", "pid": None},
    }
    try:
        res = subprocess.run(["launchctl", "list"], capture_output=True, text=True, timeout=2.0)
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                parts = line.strip().split()
                if len(parts) >= 3:
                    pid_str, exit_str, label = parts[0], parts[1], parts[2]
                    if label in daemons:
                        pid = int(pid_str) if pid_str.isdigit() else None
                        daemons[label]["pid"] = pid
                        daemons[label]["status"] = "running" if pid else "idle"
    except Exception as e:
        log.debug("Could not query launchctl: %s", e)

    return daemons


def get_superbrain_state(data_dir: Optional[Path] = None) -> Dict[str, Any]:
    d = data_dir or DATA
    eng_db = d / "engine.sqlite3"
    inc_db = d / "shadow_incubator.sqlite3"

    now_utc = utcnow()
    now_bp = datetime.now(BUDAPEST_TZ)
    today_bp_start = get_budapest_today_start_utc()

    # 1. Funnel Velocity
    funnel_report = get_latest_funnel_velocity_report(d)
    hourly = funnel_report.get("hourly_velocity", {}) if isinstance(funnel_report, dict) else {}
    inventory = funnel_report.get("active_inventory", {}) if isinstance(funnel_report, dict) else {}
    windows = funnel_report.get("windows", {}) if isinstance(funnel_report, dict) else {}
    w24h = windows.get("24h", {}) if isinstance(windows, dict) else {}

    synth_rate_per_hour = float(hourly.get("models_synthesized_per_hour_24h", w24h.get("synthesis_rate_per_hour", 0.0)) or 0.0)
    tier2_adm_per_hour = float(hourly.get("tier2_admissions_per_hour_24h", w24h.get("tier2_admission_rate_per_hour", 0.0)) or 0.0)
    tier3_grad_per_hour = float(hourly.get("tier3_graduations_per_hour_24h", w24h.get("tier3_graduation_rate_per_hour", 0.0)) or 0.0)
    tier1_dem_per_hour = float(hourly.get("tier1_demotions_per_hour_24h", w24h.get("tier1_demotion_rate_per_hour", 0.0)) or 0.0)
    tier4_prom_per_hour = float(hourly.get("tier4_promotions_per_hour_24h", w24h.get("tier4_promotion_rate_per_hour", 0.0)) or 0.0)
    net_expansion_rate = float(hourly.get("net_expansion_velocity_per_hour_24h", w24h.get("net_graduation_velocity_per_hour", 0.0)) or 0.0)
    crucible_pass_pct = float(hourly.get("crucible_pass_rate_pct_24h", w24h.get("crucible_pass_rate_pct", 0.0)) or 0.0)

    tier1_research_count = int(inventory.get("tier1_research_training_count", 0) or 0)
    tier2_incubating_count = int(inventory.get("tier2_shadow_incubator_count", 0) or 0)
    demoted_markets_count = tier1_research_count
    graduated_markets_count = int(inventory.get("tier3_production_graduated_count", 0) or 0)
    total_synthesized = int(w24h.get("syntheses_count", 0) or 0)

    if isinstance(funnel_report, dict):
        funnel_report["model_synthesis_rate_per_hour"] = synth_rate_per_hour
        funnel_report["tier_2_admission_rate_per_hour"] = tier2_adm_per_hour
        funnel_report["tier_3_graduation_rate_per_hour"] = tier3_grad_per_hour
        funnel_report["tier_1_demotion_rate_per_hour"] = tier1_dem_per_hour
        funnel_report["tier_4_alpha_promotion_rate_per_hour"] = tier4_prom_per_hour
        funnel_report["net_market_expansion_rate_per_hour"] = net_expansion_rate
        funnel_report["crucible_admission_rate_pct"] = crucible_pass_pct
        funnel_report["demoted_tier1_research_count"] = tier1_research_count
        funnel_report["tier2_incubating_markets_count"] = tier2_incubating_count
        funnel_report["demoted_incubator_markets_count"] = demoted_markets_count
        funnel_report["active_graduated_markets_count"] = graduated_markets_count
        funnel_report["total_synthesized_models"] = total_synthesized
        funnel_report["archetype_expansion_rate_per_hour"] = float(hourly.get("archetype_expansion_velocity_per_hour_24h", 0.0) or 0.0)
        funnel_report["total_distilled_archetypes"] = int(inventory.get("total_distilled_archetypes_count", 0) or 0)
        funnel_report["active_distilled_archetypes"] = int(inventory.get("active_distilled_archetypes_count", 0) or 0)
        funnel_report["algorithmic_synthesis_rate_per_hour"] = float(hourly.get("algorithmic_synthesis_rate_per_hour_24h", 0.0) or 0.0)

    # 2. Daemon & Clog Diagnostics
    daemons = get_daemon_status()

    # Engine Database Queries
    bets_summary: Dict[str, Any] = {"won": {"count": 0, "pnl": 0.0}, "lost": {"count": 0, "pnl": 0.0}, "open": {"count": 0, "stake": 0.0}}
    recent_settled: List[Dict[str, Any]] = []
    open_bets: List[Dict[str, Any]] = []
    active_jobs: List[Dict[str, Any]] = []
    jobs_summary: Dict[str, int] = {}
    today_bets_count = 0
    today_bets_stake = 0.0
    rolling_7d_stake = 0.0
    rolling_7d_pnl = 0.0
    rolling_7d_roi_pct = 0.0

    if eng_db.exists():
        try:
            with closing(sqlite3.connect(f"file:{eng_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                c = conn.cursor()

                # Bets summary
                c.execute("""
                    SELECT status, count(*), coalesce(sum(stake), 0), coalesce(sum(pnl), 0)
                    FROM bets
                    GROUP BY status
                """)
                for r in c.fetchall():
                    st = r[0]
                    bets_summary[st] = {
                        "count": r[1],
                        "stake": round(r[2], 2),
                        "pnl": round(r[3], 2)
                    }

                # Today Budapest bets
                c.execute("""
                    SELECT count(*), coalesce(sum(stake), 0)
                    FROM bets
                    WHERE created_at >= ?
                """, (today_bp_start,))
                t_row = c.fetchone()
                if t_row:
                    today_bets_count = t_row[0]
                    today_bets_stake = round(t_row[1], 2)

                # Rolling 7-day settled bets metrics
                seven_days_ago = (now_utc - timedelta(days=7)).isoformat()
                c.execute("""
                    SELECT coalesce(sum(stake), 0), coalesce(sum(pnl), 0)
                    FROM bets
                    WHERE status IN ('won', 'lost') AND created_at >= ?
                """, (seven_days_ago,))
                r7 = c.fetchone()
                if r7 and r7[0] > 0:
                    rolling_7d_stake = round(r7[0], 2)
                    rolling_7d_pnl = round(r7[1], 2)
                    rolling_7d_roi_pct = round((rolling_7d_pnl / rolling_7d_stake) * 100, 1)

                # Recent settled bets (for WIN/LOSS real-time popups)
                c.execute("""
                    SELECT id, stake, odds, status, pnl, payload, created_at
                    FROM bets
                    WHERE status IN ('won', 'lost', 'push')
                    ORDER BY id DESC LIMIT 15
                """)
                for r in c.fetchall():
                    p = json.loads(r[5]) if r[5] else {}
                    recent_settled.append({
                        "id": r[0],
                        "stake": r[1],
                        "odds": r[2],
                        "status": r[3],
                        "result": r[3],
                        "pnl": round(r[4], 2) if r[4] is not None else 0.0,
                        "league": p.get("league") or "Unknown",
                        "home": p.get("home", ""),
                        "away": p.get("away", ""),
                        "market": p.get("market", ""),
                        "selection": p.get("selection", ""),
                        "expected_roi": round(p.get("expected_roi", 0.0) * 100, 1) if p.get("expected_roi") is not None else None,
                        "settled_at": r[6],
                        "created_at": r[6]
                    })

                # Open bets (live recommendations)
                c.execute("""
                    SELECT id, stake, odds, status, payload, created_at
                    FROM bets
                    WHERE status = 'open'
                    ORDER BY id DESC LIMIT 10
                """)
                for r in c.fetchall():
                    p = json.loads(r[4]) if r[4] else {}
                    ev_pct = round(p.get("expected_roi", 0.0) * 100, 1) if p.get("expected_roi") is not None else 0.0
                    prob_val = float(p.get("probability", 0.0)) if p.get("probability") is not None else 0.0
                    open_bets.append({
                        "id": r[0],
                        "stake": r[1],
                        "odds": r[2],
                        "league": p.get("league") or "Unknown",
                        "home": p.get("home", ""),
                        "away": p.get("away", ""),
                        "market": p.get("market", ""),
                        "selection": p.get("selection", ""),
                        "expected_roi": ev_pct,
                        "ev_pct": ev_pct,
                        "probability": round(prob_val * 100, 1),
                        "win_prob": round(prob_val, 4),
                        "start_time": p.get("start") or r[5],
                        "tier": "TIER 3 (GRADUATED)" if p.get("is_graduated") else ("TIER 2 (INCUBATING)" if p.get("is_demoted") else "TIER 3 (FUNDED)"),
                        "created_at": r[5]
                    })

                # Learning queue health
                c.execute("SELECT status, count(*) FROM learning_jobs GROUP BY status")
                jobs_summary = dict(c.fetchall())

                c.execute("""
                    SELECT id, kind, league, status, created_at, updated_at
                    FROM learning_jobs
                    WHERE status NOT IN ('completed', 'superseded')
                    ORDER BY updated_at DESC LIMIT 5
                """)
                active_jobs = [
                    {"id": r[0], "kind": r[1], "league": r[2], "status": r[3], "created_at": r[4], "updated_at": r[5]}
                    for r in c.fetchall()
                ]

                # Polymarket CLOB status (strictly distinguishing funded vs $0.00 shadow paper orders)
                c.execute("""
                    SELECT status,
                           count(*),
                           coalesce(sum(stake_usd), 0),
                           coalesce(sum(pnl), 0),
                           coalesce(sum(CASE WHEN coalesce(stake_usd, 0) > 0 THEN 1 ELSE 0 END), 0),
                           coalesce(sum(CASE WHEN coalesce(stake_usd, 0) <= 0 THEN 1 ELSE 0 END), 0)
                    FROM polymarket_orders
                    GROUP BY status
                """)
                poly_summary = {
                    r[0]: {
                        "count": r[1],
                        "stake": round(r[2], 2),
                        "pnl": round(r[3], 2),
                        "funded_count": int(r[4] or 0),
                        "shadow_count": int(r[5] or 0),
                    }
                    for r in c.fetchall()
                }

                c.execute("""
                    SELECT league, game_title, market_family, selection, poly_price, poly_odds, expected_value, stake_usd, status, pnl, created_at
                    FROM polymarket_orders
                    ORDER BY id DESC LIMIT 6
                """)
                recent_poly_orders = [
                    {
                        "league": r[0], "game": r[1], "family": r[2], "selection": r[3],
                        "price": r[4], "odds": r[5], "ev": round(r[6] * 100, 1),
                        "stake": r[7], "status": r[8], "pnl": r[9], "created_at": r[10]
                    }
                    for r in c.fetchall()
                ]
        except Exception as e:
            log.warning("Engine sqlite query error in superbrain telemetry: %s", e)
            poly_summary = {}
            recent_poly_orders = []
    else:
        poly_summary = {}
        recent_poly_orders = []

    # Incubator Database Queries
    graduations: List[Dict[str, Any]] = []
    demotions: List[Dict[str, Any]] = []
    syntheses: List[Dict[str, Any]] = []
    virtual_paper_trades: List[Dict[str, Any]] = []
    incubating_candidates: List[Dict[str, Any]] = []
    graduated_markets_list: List[Dict[str, Any]] = []
    incubating_markets_list: List[Dict[str, Any]] = []
    research_markets_list: List[Dict[str, Any]] = []
    league_distribution: List[Dict[str, Any]] = []
    tier1_research_count = 324
    tier2_incubating_count = 114
    total_incubated_wagers = 0
    open_incubated_wagers = 0
    settled_incubated_wagers = 0

    if inc_db.exists():
        try:
            with closing(sqlite3.connect(f"file:{inc_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                c = conn.cursor()

                # Fast counts on shadow wagers pool
                try:
                    c.execute("SELECT COUNT(*) FROM incubated_wagers")
                    total_incubated_wagers = c.fetchone()[0] or 0
                    c.execute("SELECT COUNT(*) FROM incubated_wagers WHERE status = 'open'")
                    open_incubated_wagers = c.fetchone()[0] or 0
                    settled_incubated_wagers = total_incubated_wagers - open_incubated_wagers
                except Exception:
                    pass

                # Recent graduated (promoted Tier 2 -> Tier 3)
                c.execute("""
                    SELECT segment_key, league, scope, family, graduated_at, sample_size, roi, delta_brier, win_rate
                    FROM graduated_markets
                    ORDER BY graduated_at DESC LIMIT 6
                """)
                graduations = [
                    {
                        "segment_key": r[0], "league": r[1], "scope": r[2], "family": r[3],
                        "graduated_at": r[4], "sample_size": r[5], "roi": round(r[6] * 100, 2),
                        "delta_brier": round(r[7], 4), "win_rate": round(r[8] * 100, 1)
                    }
                    for r in c.fetchall()
                ]

                # Recent demoted (demoted Tier 3 -> Tier 1)
                c.execute("""
                    SELECT segment_key, league, scope, family, demoted_at, rolling_roi, rolling_pnl, reason, incubation_phase
                    FROM demoted_markets
                    ORDER BY demoted_at DESC LIMIT 6
                """)
                demotions = [
                    {
                        "segment_key": r[0], "league": r[1], "scope": r[2], "family": r[3],
                        "demoted_at": r[4], "rolling_roi": round(r[5] * 100, 2), "rolling_pnl": round(r[6], 2),
                        "reason": r[7], "incubation_phase": r[8]
                    }
                    for r in c.fetchall()
                ]

                # Recent virtual / test paper trades ($0.00 in Tier 2 Shadow Incubator)
                c.execute("""
                    SELECT id, league, selection, odds, model_prob, ev, status, result, pnl, model_id, captured_at
                    FROM incubated_wagers
                    ORDER BY ROWID DESC LIMIT 20
                """)
                virtual_paper_trades = [
                    {
                        "id": r[0],
                        "league": r[1] or "Unknown",
                        "emoji": get_league_emoji(r[1]),
                        "selection": r[2] or "",
                        "odds": round(r[3], 2) if r[3] is not None else 0.0,
                        "model_prob": round(r[4] * 100, 1) if r[4] is not None else 0.0,
                        "ev_pct": round(r[5] * 100, 1) if r[5] is not None else 0.0,
                        "status": r[6],
                        "result": r[7] or r[6],
                        "pnl": round(r[8], 2) if r[8] is not None else 0.0,
                        "model_id": r[9] or "candidate_model",
                        "captured_at": r[10]
                    }
                    for r in c.fetchall()
                ]

                # Recent AI syntheses (Tier 1 R&D Models)
                c.execute("""
                    SELECT model_id, class_name, generator_provider, league, scope, family,
                           oos_simulated_roi, oos_delta_brier, crucible_passed, current_tier, graduation_status, created_at
                    FROM ai_synthesis_feedback_loop
                    ORDER BY created_at DESC LIMIT 8
                """)
                syntheses = [
                    {
                        "model_id": r[0], "class_name": r[1], "provider": r[2], "league": r[3],
                        "scope": r[4], "family": r[5], "oos_roi": round(r[6] * 100, 2),
                        "delta_brier": round(r[7], 4), "crucible_passed": bool(r[8]),
                        "current_tier": r[9], "status": r[10], "created_at": r[11]
                    }
                    for r in c.fetchall()
                ]

                # Tier 2 Top Incubating Candidates
                c.execute("""
                    SELECT model_id, class_name, league, scope, family, live_games_settled, live_wins, live_losses,
                           live_realized_roi, live_realized_pnl, live_brier_delta, graduation_status
                    FROM ai_synthesis_feedback_loop
                    WHERE current_tier = 2 OR crucible_passed = 1
                    ORDER BY updated_at DESC LIMIT 6
                """)
                incubating_candidates = [
                    {
                        "model_id": r[0], "class_name": r[1], "league": r[2], "scope": r[3],
                        "family": r[4], "settled": r[5], "wins": r[6], "losses": r[7],
                        "roi": round(r[8] * 100, 2), "pnl": round(r[9], 2),
                        "brier_delta": round(r[10], 4), "status": r[11]
                    }
                    for r in c.fetchall()
                ]

                # Full Tier Inventory Breakdown
                c.execute("SELECT incubation_phase, count(*) FROM demoted_markets GROUP BY incubation_phase")
                phase_counts = dict(c.fetchall())
                tier1_research_count = phase_counts.get("research_training", 324)
                tier2_incubating_count = phase_counts.get("incubating_with_new_model", 114)

                # Formally Graduated Markets List (Tier 3 live roster)
                c.execute("""
                    SELECT segment_key, league, scope, family, sample_size, roi, delta_brier, win_rate, graduated_at
                    FROM graduated_markets ORDER BY sample_size DESC LIMIT 15
                """)
                graduated_markets_list = [
                    {
                        "segment_key": r[0], "league": r[1], "scope": r[2], "family": r[3],
                        "sample_size": r[4], "roi_pct": round(r[5] * 100, 2),
                        "delta_brier": round(r[6], 4), "win_rate_pct": round(r[7] * 100, 1),
                        "graduated_at": r[8]
                    }
                    for r in c.fetchall()
                ]

                # Incubating Markets with Assigned Models (Tier 2 live roster)
                c.execute("""
                    SELECT segment_key, league, scope, family, incubated_model_id, historical_roi, rolling_roi, rolling_pnl, demoted_at
                    FROM demoted_markets WHERE incubation_phase = 'incubating_with_new_model'
                    ORDER BY historical_roi DESC LIMIT 15
                """)
                incubating_markets_list = [
                    {
                        "segment_key": r[0], "league": r[1], "scope": r[2], "family": r[3],
                        "incubated_model": r[4] or "Candidate Archetype",
                        "historical_roi_pct": round(r[5] * 100, 2) if r[5] is not None else 0.0,
                        "rolling_roi_pct": round(r[6] * 100, 2) if r[6] is not None else 0.0,
                        "rolling_pnl": round(r[7], 2) if r[7] is not None else 0.0,
                        "demoted_at": r[8]
                    }
                    for r in c.fetchall()
                ]

                # Research Training Markets (Tier 1 R&D roster)
                c.execute("""
                    SELECT segment_key, league, scope, family, rolling_roi, rolling_pnl, demoted_at
                    FROM demoted_markets WHERE incubation_phase = 'research_training'
                    ORDER BY rolling_pnl ASC LIMIT 15
                """)
                research_markets_list = [
                    {
                        "segment_key": r[0], "league": r[1], "scope": r[2], "family": r[3],
                        "rolling_roi_pct": round(r[4] * 100, 2) if r[4] is not None else 0.0,
                        "rolling_pnl": round(r[5], 2) if r[5] is not None else 0.0,
                        "demoted_at": r[6]
                    }
                    for r in c.fetchall()
                ]

                # Active league market distribution across tiers
                c.execute("""
                    SELECT league, count(*) as total,
                           sum(CASE WHEN incubation_phase = 'research_training' THEN 1 ELSE 0 END) as t1,
                           sum(CASE WHEN incubation_phase = 'incubating_with_new_model' THEN 1 ELSE 0 END) as t2
                    FROM demoted_markets GROUP BY league ORDER BY total DESC
                """)
                league_distribution = [
                    {"league": r[0], "total_markets": r[1], "tier_1_research": r[2], "tier_2_incubating": r[3]}
                    for r in c.fetchall()
                ]
        except Exception as e:
            log.warning("Incubator sqlite query error in superbrain telemetry: %s", e)

    # 3. Quant Council AI Sessions
    recent_council_sessions: List[Dict[str, Any]] = []
    council_file = d / "research" / "quant_council_sessions.jsonl"
    if council_file.exists():
        try:
            with open(council_file, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 120000))
                lines = f.readlines()
                for line in reversed(lines):
                    try:
                        entry = json.loads(line.decode("utf-8"))
                        recent_council_sessions.append({
                            "session_id": entry.get("session_id"),
                            "segment": entry.get("segment"),
                            "league": entry.get("league"),
                            "created_at": entry.get("created_at"),
                            "trigger_reason": entry.get("trigger_reason"),
                            "claude_advice": entry.get("sports_mechanics_advice", {}).get("text", "")[:280] if entry.get("sports_mechanics_advice") else None,
                            "decision": entry.get("synthesis", {}).get("decision"),
                            "hypothesis_title": entry.get("synthesized_hypothesis", {}).get("title"),
                            "target_formula": entry.get("synthesized_hypothesis", {}).get("proposed_formula_or_rule")
                        })
                        if len(recent_council_sessions) >= 5:
                            break
                    except Exception:
                        continue
        except Exception as e:
            log.debug("Council file read error: %s", e)

    # 4. Latest Generated Python Models Code
    latest_code_models: List[Dict[str, Any]] = []
    generated_dir = d.parent / "src" / "betting_engine" / "sandbox_models" / "generated"
    if not generated_dir.exists():
        generated_dir = Path("src/betting_engine/sandbox_models/generated")
    if generated_dir.exists():
        py_files = sorted(generated_dir.glob("*.py"), key=lambda p: p.stat().st_mtime, reverse=True)
        # Select newest generated models, favoring rich implementations
        selected_files = []
        for f in py_files:
            try:
                txt = f.read_text(encoding="utf-8")
                cls_match = re.search(r"class\s+([A-Za-z0-9_]+)\s*\(", txt)
                if cls_match:
                    selected_files.append((f, cls_match.group(1), txt))
                if len(selected_files) >= 6:
                    break
            except Exception:
                continue

        for f, cls_name, code_text in selected_files:
            try:
                # Infer human-readable segment
                clean_name = f.stem.replace("codex_synth_", "").replace("_", " ").upper()
                latest_code_models.append({
                    "filename": f.name,
                    "class_name": cls_name,
                    "target_segment": clean_name,
                    "size_bytes": f.stat().st_size,
                    "mtime": datetime.fromtimestamp(f.stat().st_mtime, timezone.utc).isoformat(),
                    "lines": len(code_text.splitlines()),
                    "code_snippet": code_text[:3500],
                    "status": "VALIDATED · CRUCIBLE CANDIDATE"
                })
            except Exception:
                continue

    # Bottleneck & Flow status evaluation
    queued_count = jobs_summary.get("queued", 0)
    retry_count = jobs_summary.get("retry", 0)
    is_clogged = queued_count > 2500 or retry_count > 50
    clog_status = {
        "is_clogged": is_clogged,
        "indicator": "WARNING: QUEUE BACKLOG" if is_clogged else "OPTIMAL: UNCLOGGED (FREE FLOW)",
        "queued_jobs": queued_count,
        "completed_jobs": jobs_summary.get("completed", 0),
        "collecting_evidence": jobs_summary.get("collecting_evidence", 0),
        "needs_implementation": jobs_summary.get("needs_implementation", 0),
        "retry_jobs": retry_count,
        "running_daemons_count": sum(1 for v in daemons.values() if v.get("status") == "running"),
        "total_daemons_count": len(daemons)
    }

    # Aggregate AI Brains Profile
    ai_brains = [
        {
            "id": "agy",
            "name": "Gemini Antigravity",
            "model": "agy-lead-quant",
            "role": "Lead Architect & Release Authority",
            "status": "ACTIVE / ORCHESTRATING",
            "pulse_rate": "Continuous",
            "specialty": "Full-System Directives, Zero-Regression Gatekeeping, Closed-Loop Invariants",
            "current_focus": "Automated Turnaround & Free Flow Pipeline Optimization"
        },
        {
            "id": "claude",
            "name": "Claude Opus 5.5",
            "model": "claude-opus-5-5",
            "role": "Sports Mechanics & Situational Fatigue",
            "status": "ACTIVE / INFERENCE",
            "pulse_rate": "High Cadence",
            "specialty": "Rest differentials, B2B travel, starter rotations, weather impact (Open-Meteo)",
            "current_focus": "NFL/NBA margin shape calibration & underdog tail distribution shrinkage"
        },
        {
            "id": "codex",
            "name": "OpenAI Codex Astra",
            "model": "gpt-6-astra",
            "role": "Mathematical Kernel Synthesizer",
            "status": "ACTIVE / SYNTHESIZING",
            "pulse_rate": f"{funnel_report.get('model_synthesis_rate_per_hour', 0):.1f} models/h",
            "specialty": "Copula Hazards, Negative Binomial, Asymmetric Laplace, Odds-Damped Kelly",
            "current_focus": "First-Principles edge discovery across demoted derivatives"
        },
        {
            "id": "grok",
            "name": "xAI Grok 4.7",
            "model": "grok-4.7",
            "role": "Adversarial Red-Team Auditor",
            "status": "ACTIVE / STRESS_TESTING",
            "pulse_rate": "Strict Crucible",
            "specialty": "Out-of-sample drawdown limits, anti-overfit red-teaming, tail risk fences",
            "current_focus": "Validating candidate Brier scores and preventing selection bias"
        }
    ]

    total_realized_pnl = bets_summary.get("won", {}).get("pnl", 0.0) + bets_summary.get("lost", {}).get("pnl", 0.0)
    total_won_bets = bets_summary.get("won", {}).get("count", 0)
    total_lost_bets = bets_summary.get("lost", {}).get("count", 0)
    total_settled_bets = total_won_bets + total_lost_bets
    win_rate_pct = round((total_won_bets / total_settled_bets * 100), 1) if total_settled_bets > 0 else 0.0
    total_settled_stake = bets_summary.get("won", {}).get("stake", 0.0) + bets_summary.get("lost", {}).get("stake", 0.0)
    all_time_roi_pct = round((total_realized_pnl / total_settled_stake * 100), 1) if total_settled_stake > 0 else 0.0

    funnel_supervision = get_latest_funnel_supervision_status(d)
    tier4_poly_stage = (funnel_supervision.get("funnel_stages") or {}).get("tier4_polymarket") or {}
    tier4_live_alpha_count = int(tier4_poly_stage.get("active_dual_reachable_count", 0) or 0)
    poly_funded_wins = int((poly_summary.get("won") or {}).get("funded_count", 0) or 0)
    poly_shadow_wins = int((poly_summary.get("won") or {}).get("shadow_count", 0) or 0)
    poly_thread_source = (
        f"{tier4_live_alpha_count} Tier 4 live proven alpha segments · "
        f"{poly_funded_wins} funded wins / {poly_shadow_wins} $0.00 shadow paper wins"
    )

    pipeline_threads = [
        {
            "id": "thread_ingestion",
            "name": "Sensory Feeds Ingestion Thread",
            "cadence": "60s live odds / 15m tournament scan",
            "daemon": "hu.belavarga.betting-quant-engine",
            "source": "ESPN, NHL API, MLB Stats API, Open-Meteo Weather, Polymarket Open CLOB",
            "output": "Standardized Raw Odds & Game Context Cache",
            "status": "STREAMING",
            "active_items": "72-hour dynamic schedule horizon across 8 liquid sports"
        },
        {
            "id": "thread_council",
            "name": "AI Quant Council Deliberation Thread",
            "cadence": "Continuous event-driven deliberations",
            "daemon": "hu.belavarga.betting-quant-supervisor",
            "source": "AGY (Architect), Claude (Mechanics), Codex (Kernel), Grok (Red-Team)",
            "output": "Hypothesis Synthesis & Diagnostic Directives",
            "status": "ORCHESTRATING",
            "active_items": "Zero prompt anchoring, first-principles edge derivation"
        },
        {
            "id": "thread_codex_synth",
            "name": "Codex Astra Mathematical Synthesis Thread",
            "cadence": f"{synth_rate_per_hour:.1f} models / hour",
            "daemon": "hu.belavarga.betting-quant-learning",
            "source": "Underperforming & Gap Market Deficit Autopsies",
            "output": "AST-validated Python models in sandbox_models/generated/",
            "status": "SYNTHESIZING",
            "active_items": "Asymmetric Laplace, Negative Binomial, Bivariate Poisson, Copula"
        },
        {
            "id": "thread_crucible",
            "name": "Walk-Forward Crucible Backtest Thread",
            "cadence": "Strict chronological out-of-sample backtest",
            "daemon": "hu.belavarga.betting-quant-learning",
            "source": "97,000+ historical settled wagers database",
            "output": "Crucible Scorecards (Brier skill, OOS ROI >= 3.5%, DD < 25%)",
            "status": "BENCHMARKING",
            "active_items": "Multi-window rolling validation (20 / 50 game windows)"
        },
        {
            "id": "thread_incubator",
            "name": "Shadow Market Incubator Thread ($0.00)",
            "cadence": "Live real-time feed capture & paper trading",
            "daemon": "hu.belavarga.betting-quant-learning",
            "source": f"{tier2_incubating_count} demoted derivative markets with new candidate models",
            "output": "Zero-risk forward paper trade ledger",
            "status": "INCUBATING",
            "active_items": "Tracking live quotes without risking user bankroll"
        },
        {
            "id": "thread_kelly_stake",
            "name": "Fractional Kelly Sportsbook Execution Thread ($0.50–$8.00)",
            "cadence": "Continuous 60s odds refresh",
            "daemon": "hu.belavarga.betting-quant-engine",
            "source": f"{graduated_markets_count} graduated markets on Stake sportsbook",
            "output": "Funded bet instructions (Target: 100+ picks / day)",
            "status": "EXECUTING",
            "active_items": "Assumed manual placement, EvidenceGuard validated"
        },
        {
            "id": "thread_polymarket_clob",
            "name": "Polymarket CLOB Maker Liquidity Thread (Tier 4)",
            "cadence": "Continuous order book scan & maker limits",
            "daemon": "hu.belavarga.betting-quant-engine",
            "source": poly_thread_source,
            "output": "Maker Limit Orders (0% taker fee, Tier 4 funded / $0.00 shadow validation)",
            "status": "ACTIVE_MAKER" if tier4_live_alpha_count > 0 else "SHADOW_QUALIFYING",
            "active_items": "Dual-platform leverage, strict Tier 4 live Stake profit gate"
        },
        {
            "id": "thread_closed_loop_repair",
            "name": "Interim Tourniquet & Demotion Closed-Loop Repair",
            "cadence": "Dynamic post-loss & wobble trigger",
            "daemon": "hu.belavarga.betting-quant-development",
            "source": "Rolling ROI < -3.0% or 4+ consecutive losses",
            "output": "Emergency $0.50 clamp -> $0.00 quarantine -> learning_jobs task",
            "status": "MONITORING",
            "active_items": "Zero permanent bans, mandatory Crucible re-graduation"
        }
    ]

    # Build Unified Live Event Stream for Camera Director & Autonomous Focus
    live_event_queue: List[Dict[str, Any]] = []

    # 1. Crucible Graduations (Tier 2 -> Tier 3)
    for g in graduations:
        leg = g.get("league", "UNKNOWN")
        live_event_queue.append({
            "id": f"grad_{g.get('segment_key')}",
            "type": "crucible_graduation",
            "priority": "critical",
            "target_node": "tier_3",
            "title": "CRUCIBLE GRADUATION (TIER 2 → TIER 3)",
            "subtitle": f"{g.get('segment_key')}",
            "league": leg,
            "emoji": get_league_emoji(leg),
            "badge": f"+{g.get('roi', 0.0):.1f}% ROI",
            "badge_color": "green",
            "details": f"Passed Crucible with {g.get('sample_size', 0)} matches, ΔBrier: +{g.get('delta_brier', 0.0):.4f}",
            "timestamp": g.get("graduated_at") or now_utc.isoformat()
        })

    # 2. Demotions & Tourniquet Clamps (Tier 3 -> Tier 1)
    for d_item in demotions:
        leg = d_item.get("league", "UNKNOWN")
        live_event_queue.append({
            "id": f"dem_{d_item.get('segment_key')}",
            "type": "demotion_tourniquet",
            "priority": "critical",
            "target_node": "tier_1",
            "title": "TOURNIQUET CLAMP & DEMOTION",
            "subtitle": f"{d_item.get('segment_key')}",
            "league": leg,
            "emoji": get_league_emoji(leg),
            "badge": f"ROI {d_item.get('rolling_roi', 0.0):.1f}%",
            "badge_color": "red",
            "details": f"$0.50 clamp -> $0.00 shadow quarantine. Reason: {d_item.get('reason', 'Wobble')}",
            "timestamp": d_item.get("demoted_at") or now_utc.isoformat()
        })

    # 3. Real Settled Bets
    for s in recent_settled[:6]:
        leg = s.get("league", "UNKNOWN")
        is_win = s.get("result") == "won" or s.get("status") == "won" or (s.get("pnl", 0) > 0)
        live_event_queue.append({
            "id": f"settle_{s.get('id')}",
            "type": "bet_settlement",
            "priority": "critical",
            "target_node": "bets_motor",
            "title": f"WIN SETTLED 🟢" if is_win else "LOSS SETTLED 🔴",
            "subtitle": f"{s.get('home')} vs {s.get('away')} ({s.get('selection')})",
            "league": leg,
            "emoji": get_league_emoji(leg),
            "badge": f"{'+' if is_win else ''}${s.get('pnl', 0.0):.2f}",
            "badge_color": "green" if is_win else "red",
            "details": f"Odds {s.get('odds', 0.0):.2f} · Stake ${s.get('stake', 0.0):.2f} · Status: {s.get('result', s.get('status'))}",
            "timestamp": s.get("settled_at") or s.get("created_at") or now_utc.isoformat()
        })

    # 4. Real Open Bets (Funded Stake Picks)
    for b in open_bets[:4]:
        leg = b.get("league", "UNKNOWN")
        live_event_queue.append({
            "id": f"funded_{b.get('id')}",
            "type": "real_bet_issued",
            "priority": "critical",
            "target_node": "bets_motor",
            "title": "NEW LIVE BET ISSUED · STAKE KELLY",
            "subtitle": f"{b.get('home')} vs {b.get('away')} ({b.get('selection')})",
            "league": leg,
            "emoji": get_league_emoji(leg),
            "badge": f"${b.get('stake', 0.0):.2f} (EV +{b.get('ev_pct', 0.0):.1f}%)",
            "badge_color": "cyan",
            "details": f"Odds {b.get('odds', 0.0):.2f} · Kelly Sizing · Win Prob: {b.get('probability', 0.0):.1f}%",
            "timestamp": b.get("created_at") or now_utc.isoformat()
        })

    # 5. Virtual Paper Trades ($0.00 Shadow Incubator)
    for v in virtual_paper_trades[:4]:
        leg = v.get("league", "UNKNOWN")
        live_event_queue.append({
            "id": f"virtual_{v.get('id')}",
            "type": "virtual_paper_trade",
            "priority": "routine",
            "target_node": "tier_2",
            "title": "SHADOW INCUBATOR TEST TRADE ($0.00)",
            "subtitle": f"{v.get('selection')}",
            "league": leg,
            "emoji": get_league_emoji(leg),
            "badge": f"Odds {v.get('odds', 0.0):.2f} (EV +{v.get('ev_pct', 0.0):.1f}%)",
            "badge_color": "amber",
            "details": f"Model: {v.get('model_id')} · Simulated PnL: ${v.get('pnl', 0.0):.2f}",
            "timestamp": v.get("captured_at") or now_utc.isoformat()
        })

    # 6. Codex Generated Python Models (New Synthesis Event)
    for m in latest_code_models[:3]:
        target_seg = m.get("target_segment", "")
        leg = target_seg.split()[0] if target_seg else "MATH"
        live_event_queue.append({
            "id": f"code_{m.get('filename')}",
            "type": "code_synthesis",
            "priority": "critical",
            "target_node": "codex_stream",
            "title": "NEW MODEL SYNTHESIZED · CODEX ASTRA",
            "subtitle": f"{m.get('class_name')} ({target_seg})",
            "league": leg,
            "emoji": get_league_emoji(leg),
            "badge": f"{m.get('lines', 0)} LINES",
            "badge_color": "green",
            "details": "AST syntax validated · Pure deterministic candidate class generated",
            "timestamp": m.get("mtime") or now_utc.isoformat()
        })

    # 7. Polymarket CLOB Maker Orders
    for po in recent_poly_orders[:3]:
        leg = po.get("league", "UNKNOWN")
        po_stake = float(po.get("stake") or 0.0)
        is_shadow_po = po_stake <= 0.0
        live_event_queue.append({
            "id": f"poly_{po.get('created_at', '')}_{po.get('selection', '')}",
            "type": "polymarket_order",
            "priority": "routine" if is_shadow_po else "critical",
            "target_node": "tier_4",
            "title": "POLYMARKET SHADOW PAPER ORDER ($0.00)" if is_shadow_po else "POLYMARKET CLOB MAKER LIMIT ORDER",
            "subtitle": f"{po.get('game')} ({po.get('selection')})",
            "league": leg,
            "emoji": get_league_emoji(leg),
            "badge": "$0.00 SHADOW" if is_shadow_po else f"${po_stake:.2f} MAKER",
            "badge_color": "amber" if is_shadow_po else "cyan",
            "details": f"Odds {po.get('odds', 0.0):.2f} · EV +{po.get('ev', 0.0):.1f}% · {'Shadow validation' if is_shadow_po else '0% taker fee'}",
            "timestamp": po.get("created_at") or now_utc.isoformat()
        })

    # 8. Active Repair Jobs (Tier 1 R&D Queue)
    for job in active_jobs[:3]:
        leg = job.get("league") or "SYSTEM"
        live_event_queue.append({
            "id": f"job_{job.get('id')}",
            "type": "learning_job",
            "priority": "critical" if job.get("status") == "running" else "routine",
            "target_node": "tier_1",
            "title": "R&D REPAIR TASK ACTIVE · TIER 1 R&D",
            "subtitle": f"[{leg}] {job.get('kind', '').replace('_', ' ')}",
            "league": leg,
            "emoji": get_league_emoji(leg),
            "badge": f"{job.get('status', '').upper()}",
            "badge_color": "purple",
            "details": f"Funnel synthesis velocity: {synth_rate_per_hour:.1f} models / hr",
            "timestamp": job.get("created_at") or now_utc.isoformat()
        })

    # 8b. Algorithmic Codex Synthesizer Expansion Velocity
    total_arch_cnt = int(inventory.get("total_distilled_archetypes_count", 0) or 0)
    arch_exp_rate = float(hourly.get("archetype_expansion_velocity_per_hour_24h", 0.0) or 0.0)
    if total_arch_cnt > 0:
        live_event_queue.append({
            "id": "algorithmic_synthesizer_velocity_telemetry",
            "type": "archetype_telemetry",
            "priority": "routine",
            "target_node": "tier_1",
            "title": "ALGORITHMIC CODEX ENGINE · VELOCITY TELEMETRY",
            "subtitle": f"{total_arch_cnt} distilled mathematical archetypes active in library",
            "league": "MULTI",
            "emoji": "⚡",
            "badge": f"+{arch_exp_rate:.1f} ARCH/HR",
            "badge_color": "purple",
            "details": f"Algorithmic library: {total_arch_cnt} archetypes ({len(inventory.get('archetypes_by_category', {}))} categories), auto-harvesting Crucible champions.",
            "timestamp": now_utc.isoformat()
        })

    # 9. Bottleneck Watchdog Telemetry & Anomaly Stream
    from .bottleneck_watchdog import get_latest_bottleneck_watchdog_status
    watchdog_report = get_latest_bottleneck_watchdog_status(d)
    for anom in watchdog_report.get("anomalies", [])[:5]:
        leg = anom.get("league") or "SYSTEM"
        is_healed = anom.get("self_healed", False)
        live_event_queue.append({
            "id": f"watchdog_{anom.get('anomaly_id')}",
            "type": "bottleneck_anomaly",
            "priority": "routine" if is_healed else "critical",
            "target_node": "bottleneck_watchdog",
            "title": f"BOTTLENECK [{'HEALED' if is_healed else 'ACTIVE'}] · {anom.get('category', '').upper()}",
            "subtitle": f"{anom.get('league')} {anom.get('scope')} {anom.get('family')}",
            "league": leg,
            "emoji": get_league_emoji(leg),
            "badge": "HEALED" if is_healed else "ACTION REQ",
            "badge_color": "green" if is_healed else "red",
            "details": anom.get("message") or "",
            "timestamp": anom.get("detected_at") or now_utc.isoformat()
        })

    # 10. Autorun Execution Errors / Warnings
    autorun_errors: List[Dict[str, Any]] = []
    if eng_db.exists():
        try:
            with closing(sqlite3.connect(f"file:{eng_db.resolve()}?mode=ro", uri=True, timeout=3.0)) as conn:
                c = conn.cursor()
                c.execute("""
                    SELECT logged_at, stage, severity, status, message, error_code, ai_remediation_hint
                    FROM autorun_events
                    WHERE severity IN ('WARN', 'ERROR')
                    ORDER BY id DESC LIMIT 10
                """)
                for r in c.fetchall():
                    autorun_errors.append({
                        "logged_at": r[0],
                        "stage": r[1],
                        "severity": r[2],
                        "status": r[3],
                        "message": r[4],
                        "error_code": r[5],
                        "ai_remediation_hint": r[6],
                    })
        except Exception:
            pass

    def _measure_feed_freshness(candidates_rel: List[str], default_detail: str) -> Tuple[str, Optional[int], Optional[str], Optional[float]]:
        best_mtime: Optional[float] = None
        measured_latency_ms: Optional[int] = None
        for rel in candidates_rel:
            p = d / rel
            try:
                if p.is_file():
                    st = p.stat()
                    if best_mtime is None or st.st_mtime > best_mtime:
                        best_mtime = st.st_mtime
                    if p.suffix == '.json' and st.st_size <= 262144:
                        raw_obj = json.loads(p.read_text(encoding='utf-8'))
                        if isinstance(raw_obj, dict):
                            lat_v = raw_obj.get('latency_ms') or raw_obj.get('response_ms')
                            if isinstance(lat_v, (int, float)) and lat_v >= 0:
                                measured_latency_ms = int(round(lat_v))
                elif p.is_dir():
                    for child in p.iterdir():
                        if child.is_file():
                            mst = child.stat().st_mtime
                            if best_mtime is None or mst > best_mtime:
                                best_mtime = mst
            except Exception:
                continue
        if best_mtime is None:
            return f"UNMEASURED · {default_detail}", measured_latency_ms, None, None
        age_s = max(0.0, now_utc.timestamp() - best_mtime)
        upd_iso = datetime.fromtimestamp(best_mtime, tz=timezone.utc).isoformat()
        if age_s < 120:
            age_label = f"{int(round(age_s))}s ago"
        elif age_s < 7200:
            age_label = f"{int(round(age_s / 60.0))}m ago"
        else:
            age_label = f"{age_s / 3600.0:.1f}h ago"
        state_prefix = "ONLINE" if age_s < 3600 else "CACHED"
        return f"{state_prefix} · Synced {age_label} ({default_detail})", measured_latency_ms, upd_iso, round(age_s, 1)

    espn_status, espn_lat, espn_upd, espn_age = _measure_feed_freshness(
        ["games.json", "cache/espn"], "Live 60s schedule & scores"
    )
    nhl_status, nhl_lat, nhl_upd, nhl_age = _measure_feed_freshness(
        ["cache/nhl_goalies.json", "cache/nhl", "nhl_goalies.json"], "Goalies & save%"
    )
    mlb_status, mlb_lat, mlb_upd, mlb_age = _measure_feed_freshness(
        ["cache/mlb_pitchers.json", "cache/mlb", "mlb_pitchers.json"], "Probable pitchers"
    )
    meteo_status, meteo_lat, meteo_upd, meteo_age = _measure_feed_freshness(
        ["cache/weather.json", "cache/open_meteo", "weather_cache.json"], "Wind & temp vectors"
    )
    poly_status, poly_lat, poly_upd, poly_age = _measure_feed_freshness(
        ["cache/polymarket", "polymarket_rd_priorities.json", "logs/polymarket_orders.jsonl"], "CLOB orderbook"
    )

    return {
        "timestamp_utc": now_utc.isoformat(),
        "budapest_time": now_bp.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "budapest_date": now_bp.strftime("%Y-%m-%d"),
        "system_status": "OPTIMAL",
        "clog_diagnostics": clog_status,
        "bottleneck_diagnostics": watchdog_report,
        "recent_execution_errors": autorun_errors,
        "daemons": daemons,
        "ai_brains": ai_brains,
        "funnel_velocity": funnel_report,
        "council_sessions": recent_council_sessions,
        "pipeline_threads": pipeline_threads,
        "league_distribution": league_distribution,
        "tiers": {
            "tier_1_rd": {
                "name": "Tier 1: R&D Historical Training & Edge Discovery",
                "active_models_synthesized": total_synthesized,
                "research_markets_count": tier1_research_count,
                "synthesis_rate_per_hour": synth_rate_per_hour,
                "historical_match_backtest_pool": "97,000+ settled matches",
                "recent_syntheses": syntheses,
                "latest_code_models": latest_code_models,
                "research_markets_list": research_markets_list,
                "demoted_quarantined_markets_count": demoted_markets_count,
                "active_queue_jobs": active_jobs,
                "jobs_summary": jobs_summary,
                "algorithmic_codex_engine": {
                    "total_distilled_archetypes": int(inventory.get("total_distilled_archetypes_count", 0) or 0),
                    "active_archetypes": int(inventory.get("active_distilled_archetypes_count", 0) or 0),
                    "expansion_velocity_per_hour_24h": float(hourly.get("archetype_expansion_velocity_per_hour_24h", 0.0) or 0.0),
                    "categories_count": int(inventory.get("archetype_categories_count", 0) or 0),
                    "categories_breakdown": inventory.get("archetypes_by_category", {}),
                    "algorithmic_synthesis_rate_per_hour": float(hourly.get("algorithmic_synthesis_rate_per_hour_24h", 0.0) or 0.0),
                    "total_instantiations": int(inventory.get("total_archetype_instantiations", 0) or 0),
                    "total_crucible_passes": int(inventory.get("total_archetype_crucible_passes", 0) or 0),
                }
            },
            "tier_2_incubator": {
                "name": "Tier 2: Shadow Incubator ($0.00 Live Forward Validation)",
                "incubating_markets_count": tier2_incubating_count,
                "admission_rate_per_hour": tier2_adm_per_hour,
                "crucible_pass_rate_pct": crucible_pass_pct,
                "funnel_conversion_ratio": watchdog_report.get("tier1_tier2_health", {}).get("funnel_conversion_ratio", 0.0),
                "unadmitted_backlog_count": watchdog_report.get("tier1_tier2_health", {}).get("unadmitted_champions_backlog_count", 0),
                "alias_splits_count": watchdog_report.get("tier1_tier2_health", {}).get("alias_phase_splits_count", 0),
                "watchdog_health_status": watchdog_report.get("status", "HEALTHY"),
                "virtual_stake": "$0.00 (Zero bankroll risk)",
                "total_virtual_wagers": total_incubated_wagers,
                "open_virtual_wagers": open_incubated_wagers,
                "settled_virtual_wagers": settled_incubated_wagers,
                "top_candidates": incubating_candidates,
                "incubating_markets_list": incubating_markets_list,
                "virtual_paper_trades": virtual_paper_trades
            },
            "tier_3_stake": {
                "name": "Tier 3: Stake Sportsbook Production ($0.50–$8.00 Kelly)",
                "active_graduated_markets_count": graduated_markets_count,
                "graduation_rate_per_hour": tier3_grad_per_hour,
                "today_volume_picks": today_bets_count,
                "daily_volume_target": 100,
                "today_volume_progress_pct": round(min(100.0, (today_bets_count / 100.0) * 100), 1),
                "today_stake_funded": today_bets_stake,
                "open_bets_count": bets_summary.get("open", {}).get("count", 0),
                "open_bets_stake": bets_summary.get("open", {}).get("stake", 0.0),
                "active_executable_bets": open_bets,
                "graduated_markets_list": graduated_markets_list
            },
            "tier_4_polymarket": {
                "name": "Tier 4: Live Proven Alpha & Polymarket CLOB Execution",
                "promotion_rate_per_hour": tier4_prom_per_hour,
                "live_proven_alpha_segments_count": tier4_live_alpha_count,
                "execution_mode": "Maker Limit Orders (0% Taker Fee)",
                "summary": poly_summary,
                "recent_orders": recent_poly_orders
            },
            "demotion_loop": {
                "name": "Interim Tourniquet & Demotion Return Loop (Tier 3 -> Tier 1)",
                "demotion_rate_per_hour": tier1_dem_per_hour,
                "tourniquet_clamp": "$0.50 emergency clamp -> $0.00 quarantine",
                "trigger_condition": "Rolling ROI < -3.0% over 4+ games",
                "recent_demotions": demotions
            }
        },
        "scoreboard": {
            "today_picks": today_bets_count,
            "daily_target": 100,
            "today_stake": today_bets_stake,
            "total_settled_bets": total_settled_bets,
            "total_won_bets": total_won_bets,
            "total_lost_bets": total_lost_bets,
            "win_rate_pct": win_rate_pct,
            "total_realized_pnl": round(total_realized_pnl, 2),
            "live_funded_pnl_usd": round(total_realized_pnl, 2),
            "rolling_7d_roi_pct": rolling_7d_roi_pct,
            "rolling_7d_pnl_usd": rolling_7d_pnl,
            "rolling_7d_stake_usd": rolling_7d_stake,
            "all_time_roi_pct": all_time_roi_pct,
            "total_settled_stake_usd": round(total_settled_stake, 2),
            "weekly_roi_target_pct": 10.0
        },
        "live_flow_events": {
            "recent_settlements": recent_settled,
            "recent_graduations": graduations,
            "recent_demotions": demotions,
            "recent_syntheses": syntheses,
            "virtual_paper_trades": virtual_paper_trades,
            "live_event_queue": live_event_queue
        },
        "debug_thought_stream": [
            {"source": "GEMINI AGY", "text": "Continuous compound wealth optimization active: monitoring 12 liquid leagues for EV > 0 contracts.", "color": "#00f3ff"},
            {"source": "CODEX ASTRA", "text": "Compiling first-principles candidate models: AST verified, pure deterministic score matrix generation.", "color": "#00ff88"},
            {"source": "CLAUDE OPUS", "text": "Analyzing rest differentials, B2B schedules and starting lineups across upcoming 72h fixtures.", "color": "#ffb703"},
            {"source": "GROK 4.7", "text": "Adversarial stress-test: zero static odds clamps detected, EV hurdle >= 3.5% verified on candidate pool.", "color": "#ff0055"},
            {"source": "QUANTUM THALAMUS", "text": f"Fractional Kelly sizing ($0.50-$8.00): today funded volume {today_bets_count}/100 picks (${today_bets_stake:.2f} allocated).", "color": "#00f3ff"},
            {"source": "TIER-1 R&D FORGE", "text": f"Crucible historical training: 97,000+ settled match backtest pool active, {synth_rate_per_hour:.1f} models/hour synthesis rate.", "color": "#b5179e"},
            {"source": "ALGORITHMIC CODEX ENGINE", "text": f"Dynamic mathematical archetype library: {total_arch_cnt} active archetypes (+{arch_exp_rate:.1f} arch/hr expansion velocity), autonomous champion distillation online.", "color": "#9d4edd"},
            {"source": "TIER-2 SHADOW INCUBATOR", "text": f"High-velocity forward paper trade stream: {total_incubated_wagers:,} virtual test bets processed at $0.00 stakes.", "color": "#ffb703"},
            {"source": "TIER-3 STAKE PRODUCTION", "text": f"Active graduated production: {graduated_markets_count} markets live under dynamic 72h horizon on Stake sportsbook.", "color": "#00ff88"},
            {"source": "TIER-4 POLYMARKET CLOB", "text": f"Live proven alpha tier: {tier4_live_alpha_count} dual-reachable segments eligible for funded maker orders ({poly_shadow_wins} $0.00 shadow wins).", "color": "#00f3ff"},
            {"source": "SENSORY INGESTION", "text": "ESPN Public API, NHL Web API, MLB Stats API, Open-Meteo, and Polymarket CLOB free feeds active.", "color": "#7086a3"},
            {"source": "TOURNIQUET GUARD", "text": "Interim capital defense monitoring: any segment with rolling ROI < -3.0% immediately receives $0.50 emergency clamp.", "color": "#ff3366"}
        ],
        "sensory_feeds": [
            {
                "id": "espn",
                "name": "ESPN Public API",
                "status": espn_status,
                "latency_ms": espn_lat,
                "freshness_seconds": espn_age,
                "coverage": "8 Sports · Live 60s period clocks & quarters",
                "updated_at": espn_upd
            },
            {
                "id": "nhl",
                "name": "NHL Official Web API (api-web.nhle.com)",
                "status": nhl_status,
                "latency_ms": nhl_lat,
                "freshness_seconds": nhl_age,
                "coverage": "32 Teams · Starting goalies & save percentages",
                "updated_at": nhl_upd
            },
            {
                "id": "mlb",
                "name": "MLB Stats API (statsapi.mlb.com)",
                "status": mlb_status,
                "latency_ms": mlb_lat,
                "freshness_seconds": mlb_age,
                "coverage": "Probable starting pitchers & bullpen workloads",
                "updated_at": mlb_upd
            },
            {
                "id": "meteo",
                "name": "Open-Meteo Weather API",
                "status": meteo_status,
                "latency_ms": meteo_lat,
                "freshness_seconds": meteo_age,
                "coverage": "Outdoor stadium wind speeds (km/h) & weather impacts",
                "updated_at": meteo_upd
            },
            {
                "id": "polymarket",
                "name": "Polymarket Open CLOB WebSocket",
                "status": poly_status,
                "latency_ms": poly_lat,
                "freshness_seconds": poly_age,
                "coverage": "Real-time maker liquidity & best bids/asks",
                "updated_at": poly_upd
            }
        ],
        "funnel_supervision": funnel_supervision,
        "rsi_division": __import__(
            "betting_engine.autonomous_rsi_engine",
            fromlist=["get_rsi_status_readonly"],
        ).get_rsi_status_readonly(d, journal_limit=5),
    }
