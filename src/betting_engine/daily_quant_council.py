"""Proactive Daily Multi-AI Quant Council Briefing & Strategic Directive.

Orchestrates a mandatory daily strategic deliberation among the 4 configured AI systems:
- Google Antigravity (agy): Chair, Lead Architect & Final Synthesis
- Anthropic Claude (claude-opus-5-5): Sports Domain Mechanics & Tactical Lineup Traps
- OpenAI Codex (gpt-6-astra): Mathematical Kernel Edge & Calibration Stability
- xAI Grok (grok-4.7): Adversarial Red-Team, Market Traps & Overfit Audit

Enforces Constitution Directives:
- Minimum 10.0% Weekly ROI & consistent daily cumulative PnL uptrend (Rule 1).
- Minimum 100 distinct funded recommendations per Budapest calendar day (Rule 2).
- Zero hardcoded clamps, continuous valuation (Rule 3).
- Dual dynamic capital allocation: $2.50–$8.00 Alpha acceleration, $0.50 tourniquet, $0.00 incubator quarantine (Rules 4, 6).
"""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional

from .ai_delegation import invoke, decode, read, file_lock
from .domain import utcnow, parse_time
try:
    from .domain import ALL_TRACKED_LEAGUES
except ImportError:
    ALL_TRACKED_LEAGUES = ('NBA', 'MLB', 'NHL', 'NFL', 'WNBA', 'NCAAF', 'NCAAM', 'NCAAW', 'NCAA_BASEBALL', 'NCAA_ICE_HOCKEY', 'EPL', 'UCL', 'MLS', 'UEL', 'LALIGA', 'BUNDESLIGA', 'SERIEA', 'ATP', 'WTA', 'CHALLENGER')
from .providers import DATA
from .telegram_notifier import notify_daily_council_briefing
from .verbose_logger import setup_verbose_logging, get_verbose_logger
import logging
setup_verbose_logging()


DAILY_STRATEGY_FILE = DATA / "research" / "daily_quant_strategy.json"
DAILY_BRIEFINGS_LOG = DATA / "research" / "daily_council_briefings.jsonl"
COUNCIL_CONFIG_PATH = Path("config/ai_delegation.json")


@dataclass
class DailyCouncilDirective:
    briefing_date: str
    chair_synthesis: str
    claude_domain_insights: str
    codex_math_guidance: str
    grok_redteam_critique: str
    high_conviction_alpha_targets: List[str]
    capital_defense_segments: List[str]
    demoted_incubator_priorities: List[str]
    created_at: str = field(default_factory=lambda: utcnow().isoformat())
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def load_daily_quant_strategy(data_dir: Path = DATA) -> Optional[DailyCouncilDirective]:
    """Loads the active daily quant council strategy from persistent disk."""
    strat_file = Path(data_dir) / "research" / "daily_quant_strategy.json"
    if not strat_file.exists():
        return None
    try:
        data = json.loads(strat_file.read_text(encoding="utf-8"))
        return DailyCouncilDirective(**data)
    except Exception:
        return None


def _query_member_for_daily(
    provider: str,
    kind: str,
    brief: Dict[str, Any],
    policy: Dict[str, Any],
    timeout: int = 90
) -> Optional[str]:
    """Queries a single AI member for the daily briefing with bounded execution."""
    config = policy.get("providers", {}).get(provider, {})
    if not config.get("enabled"):
        return None

    assignment_map = {
        "sports_mechanics": "Analyze upcoming sports matchups, situational rest differentials, travel density, and injury traps for today's slate.",
        "quant_remedy": "Advise on mathematical edge, Kelly variance dampening, parameter stability, and key market families to maximize positive expected return.",
        "adversarial_red_team": "Red-team today's market conditions: identify bookmaker line shading, public betting traps, and severe volatility risks.",
    }
    assignment = assignment_map.get(kind, "Provide quantitative market guidance.")

    prompt = (
        f"You are an elite member of the Multi-AI Quant Council supervised by Google Antigravity (agy).\n"
        f"COUNCIL ROLES: agy (lead architect & chair), Claude (sports domain mechanics & rest traps), Codex (mathematical kernels & calibration), Grok (adversarial red-team & stress testing).\n"
        f"ASSIGNMENT: {assignment}\n\n"
        f"MANDATORY PRIME DIRECTIVE & FINANCIAL TARGETS:\n"
        f"- Target minimum 10.0% weekly portfolio ROI and consistent daily cumulative PnL uptrend.\n"
        f"- Daily volume floor: Minimum 100 funded recommendations per Budapest day across the 72-hour horizon (700+/rolling week).\n"
        f"- Pure Independent Models: Sports probabilities derive purely from domain models (market_anchor_mode='shadow', model_weight=1.0) without blending bookmaker vig.\n"
        f"- Continuous Valuation: Any contract with odds >= 1.40 and positive EV is eligible.\n"
        f"- OPEN COGNITIVE FREEDOM: Formulate your independent quantitative advice without anchoring to preset templates or formulas.\n\n"
        f"TODAY'S PORTFOLIO BRIEF:\n{json.dumps(brief, indent=2)}\n\n"
        f"Provide at most 300 words of actionable, concrete quantitative advice."
    )

    from .codex_model_synthesizer import is_provider_circuit_open, record_provider_cli_outcome
    if is_provider_circuit_open(provider, data_dir=DATA):
        return None

    root = Path(".").resolve()
    try:
        with file_lock(DATA / "development" / "ai-locks" / f"{provider}.lock", timeout=60.0) as acquired:
            if not acquired:
                return None
            res = invoke(provider, {**config, "_protected_root": str(root)}, prompt, timeout=timeout)
            state, answer = decode(provider, res, config.get("reported_model", config.get("model")))
            if state == "received_unreviewed" and answer:
                record_provider_cli_outcome(provider, "received_unreviewed", res.get("returncode"), data_dir=DATA)
                return answer.strip()
            record_provider_cli_outcome(provider, str(state or "cli_error"), res.get("returncode"), data_dir=DATA)
    except Exception:
        pass
    return None


def convene_daily_quant_council(
    store: Optional[Any] = None,
    data_dir: Path = DATA,
    force_refresh: bool = False,
    as_of: Optional[str] = None,
    policy_override: Optional[Dict[str, Any]] = None
) -> DailyCouncilDirective:
    """Proactively convenes the Multi-AI Quant Council for the daily strategic briefing.
    
    Runs once per Budapest calendar day (or when forced), synthesizing Claude, Codex,
    Grok, and Gemini Antigravity into an actionable portfolio directive.
    """
    now = parse_time(as_of) if as_of else utcnow()
    date_str = now.strftime("%Y-%m-%d")

    data_path = Path(data_dir)
    strat_file = data_path / "research" / "daily_quant_strategy.json"
    briefings_log = data_path / "research" / "daily_council_briefings.jsonl"

    # 1. Zero-Waste Daily Cache Check
    if not force_refresh and strat_file.exists():
        try:
            cached = json.loads(strat_file.read_text(encoding="utf-8"))
            if cached.get("briefing_date") == date_str:
                return DailyCouncilDirective(**cached)
        except Exception:
            pass

    # 2. Collect Portfolio State
    daily_shortfall = 0
    issued_today = 0
    if store is not None and hasattr(store, "daily_progress"):
        try:
            prog = store.daily_progress()
            daily_shortfall = prog.get("shortfall", 0)
            issued_today = prog.get("calendar_day_issued", prog.get("issued", 0))
        except Exception:
            pass

    from .contracts import get_live_active_leagues, get_sport_priority, is_dual_reachable_contract
    live_leagues_set = get_live_active_leagues(data_path)
    prioritized_active_leagues = sorted(
        [lg for lg in ALL_TRACKED_LEAGUES if (not live_leagues_set or lg in live_leagues_set) and get_sport_priority(lg) < 99],
        key=lambda lg: (get_sport_priority(lg), lg),
    ) or list(ALL_TRACKED_LEAGUES)

    # Query active demoted segments from incubator DB (prioritizing live in-season & dual markets)
    demoted_segments = []
    incubator_db = data_path / "shadow_incubator.sqlite3"
    if incubator_db.exists():
        try:
            conn = sqlite3.connect(str(incubator_db), timeout=30.0)
            rows = conn.execute("SELECT segment_key, league, scope, family FROM demoted_markets ORDER BY id DESC LIMIT 60").fetchall()
            conn.close()
            rows_sorted = sorted(
                rows,
                key=lambda r: (
                    (0 if str(r[1]).upper() in live_leagues_set else 1) if live_leagues_set else 0,
                    0 if is_dual_reachable_contract(str(r[1]), str(r[2]), str(r[3])) else 1,
                    get_sport_priority(str(r[1])),
                ),
            )
            demoted_segments = [r[0] for r in rows_sorted[:15]]
        except Exception:
            pass

    # Dynamically populate alpha targets from live-active SegmentScoreboard winners + active US Major Dual contracts
    alpha_targets: List[str] = []
    engine_db = data_path / "engine.sqlite3"
    if engine_db.exists():
        try:
            from .segment_scoreboard import compute_segment_scoreboard
            conn_sb = sqlite3.connect(f"file:{engine_db.resolve()}?mode=ro", uri=True, timeout=5.0)
            sb = compute_segment_scoreboard(conn_sb)
            conn_sb.close()
            demoted_lookup = set(demoted_segments)
            for seg in sb.get("alpha_segments", []):
                lg = str(seg.get("league") or "").upper()
                sk = str(seg.get("segment") or "")
                if sk and sk not in demoted_lookup and (not live_leagues_set or lg in live_leagues_set) and get_sport_priority(lg) < 99:
                    if sk not in alpha_targets:
                        alpha_targets.append(sk)
                if len(alpha_targets) >= 5:
                    break
        except Exception:
            pass

    fallback_dual_targets = [
        ("NBA", "NBA|full_game|spreads"),
        ("NFL", "NFL|full_game|spreads"),
        ("NHL", "NHL|full_game|totals"),
        ("NCAAM", "NCAAM|full_game|spreads"),
        ("MLS", "MLS|full_game|spreads"),
        ("NCAAF", "NCAAF|full_game|spreads"),
        ("EPL", "EPL|full_game|totals"),
    ]
    for lg_code, cand_seg in fallback_dual_targets:
        if len(alpha_targets) >= 5:
            break
        if (not live_leagues_set or lg_code in live_leagues_set) and cand_seg not in alpha_targets:
            alpha_targets.append(cand_seg)
    if not alpha_targets:
        alpha_targets = ["NBA|full_game|spreads", "NFL|full_game|spreads", "NHL|full_game|totals"]

    # Fetch real-time bottleneck watchdog status for Quant Council review
    from .bottleneck_watchdog import get_latest_bottleneck_watchdog_status
    watchdog_stat = get_latest_bottleneck_watchdog_status(data_path)
    t1_2_stat = watchdog_stat.get('tier1_tier2_health', {})

    brief = {
        "date": date_str,
        "daily_target": 100,
        "issued_today": issued_today,
        "daily_shortfall": daily_shortfall,
        "demoted_segments_in_quarantine": demoted_segments[:8],
        "active_leagues": prioritized_active_leagues,
        "capital_strategy": "Dual Dynamic: $2.50-$8.00 Alpha, $0.50 Tourniquet, $0.00 Incubator",
        "tier1_tier2_funnel_health": {
            "tier1_actionable_markets": t1_2_stat.get("tier1_actionable_markets", 0),
            "tier2_incubating_models": t1_2_stat.get("tier2_incubating_models", 0),
            "funnel_conversion_ratio": t1_2_stat.get("funnel_conversion_ratio", 0.0),
            "unadmitted_champions_backlog": t1_2_stat.get("unadmitted_champions_backlog_count", 0),
            "alias_splits_detected": t1_2_stat.get("alias_phase_splits_count", 0),
            "watchdog_anomalies": [a.get("message") for a in t1_2_stat.get("anomalies", [])[:3]]
        }
    }

    policy = policy_override if policy_override is not None else (read(COUNCIL_CONFIG_PATH, {}) if COUNCIL_CONFIG_PATH.exists() else {})

    # 3. Query Council Members in Parallel
    claude_text = None
    codex_text = None
    grok_text = None

    if policy.get("enabled", True):
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="daily-council") as pool:
            f_claude = pool.submit(_query_member_for_daily, "claude", "sports_mechanics", brief, policy)
            f_codex = pool.submit(_query_member_for_daily, "codex", "quant_remedy", brief, policy)
            f_grok = pool.submit(_query_member_for_daily, "grok", "adversarial_red_team", brief, policy)

            try:
                claude_text = f_claude.result(timeout=45)
            except Exception:
                pass
            try:
                codex_text = f_codex.result(timeout=45)
            except Exception:
                pass
            try:
                grok_text = f_grok.result(timeout=45)
            except Exception:
                pass

    raw_claude = claude_text.strip() if claude_text and claude_text.strip() else None
    raw_codex = codex_text.strip() if codex_text and codex_text.strip() else None
    raw_grok = grok_text.strip() if grok_text and grok_text.strip() else None

    # Honest offline indicators when external AI providers are disabled, offline, or circuit-open
    if not claude_text:
        claude_text = (
            "unavailable (provider offline or disabled) — apply verified situational rest and schedule telemetry from live feeds."
        )
    if not codex_text:
        codex_text = (
            "unavailable (provider offline or disabled) — enforce continuous fractional Kelly sizing ($0.50-$8.00) and out-of-sample Brier skill."
        )
    if not grok_text:
        grok_text = (
            "unavailable (provider offline or disabled) — maintain $0.00 quarantine on demoted markets and odds >= 1.40 eligibility."
        )

    # 4. Gemini Antigravity (agy) Master Synthesis
    # Synthesize actual insights from online council members without fabricating quotes when offline
    consensus_parts = []
    if raw_claude:
        c_clause = raw_claude.split('.')[0].strip()
        consensus_parts.append(f"Claude domain: {c_clause}")
    if raw_codex:
        cd_clause = raw_codex.split('.')[0].strip()
        consensus_parts.append(f"Codex math: {cd_clause}")
    if raw_grok:
        g_clause = raw_grok.split('.')[0].strip()
        consensus_parts.append(f"Grok red-team: {g_clause}")

    council_consensus = (
        " | ".join(consensus_parts)
        if consensus_parts
        else "External AI providers offline or disabled; executing deterministic constitutional portfolio policy."
    )

    synthesis = (
        f"DAILY STRATEGIC DIRECTIVE ({date_str}):\n"
        f"1. Volume Directive: Accelerate discovery across all {len(ALL_TRACKED_LEAGUES)} active leagues (NFL/NHL/NBA/WNBA/MLB/Soccer/Tennis/NCAA) to meet the mandatory 100 picks/day floor.\n"
        f"2. Alpha Capital Strategy: Prioritize high-EV contracts with $2.50-$8.00 dynamic Kelly sizing on primary liquid spreads and totals.\n"
        f"3. Capital Defense: Retain $0.50 interim tourniquets on wobbling markets while running autonomous model discovery in the Shadow Incubator ($0.00).\n"
        f"4. Council Consensus: {council_consensus}"
    )

    directive = DailyCouncilDirective(
        briefing_date=date_str,
        chair_synthesis=synthesis,
        claude_domain_insights=claude_text,
        codex_math_guidance=codex_text,
        grok_redteam_critique=grok_text,
        high_conviction_alpha_targets=alpha_targets,
        capital_defense_segments=[s for s in demoted_segments if "totals" in s][:5],
        demoted_incubator_priorities=demoted_segments[:6],
        created_at=now.isoformat(),
        metadata={
            "issued_today": issued_today,
            "daily_shortfall": daily_shortfall,
            "council_chair": "Gemini Antigravity (agy)",
            "participating_brains": ["claude-opus-5-5", "gpt-6-astra", "grok-4.7", "gemini-antigravity"],
        }
    )

    # 5. Save to persistent storage
    strat_file.parent.mkdir(parents=True, exist_ok=True)
    strat_file.write_text(json.dumps(directive.to_dict(), indent=2), encoding="utf-8")
    try:
        get_verbose_logger(data_path).log_event(
            "daily_quant_council",
            "daily_quant_council_convened",
            f"Daily Multi-AI Quant Council convened for {date_str}: alpha_targets={directive.high_conviction_alpha_targets}",
            data={
                "briefing_date": date_str,
                "alpha_targets": directive.high_conviction_alpha_targets,
                "demoted_priorities": directive.demoted_incubator_priorities,
                "issued_today": issued_today,
                "daily_shortfall": daily_shortfall,
            },
            level=logging.DEBUG,
        )
    except Exception:
        pass

    briefings_log.parent.mkdir(parents=True, exist_ok=True)
    try:
        with briefings_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(directive.to_dict()) + "\n")
    except Exception:
        pass

    # 6. Telegram notification
    try:
        notify_daily_council_briefing(
            date_str=date_str,
            alpha_targets=directive.high_conviction_alpha_targets,
            summary=directive.chair_synthesis
        )
    except Exception:
        pass

    return directive
