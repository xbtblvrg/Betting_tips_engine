"""Anti-tautological verification suite for Zero Prompt Anchoring, Zero Pseudo-Synthesis,
Zero Chronological Autopsy Leakage, Multi-Line Correlation Defense, Leave-One-Outlier-Out
Stability, Kelly Log-Wealth Growth, and Multiple-Hypothesis Testing Hurdle Deflation.
"""
from __future__ import annotations

import ast
from datetime import datetime, timezone
import math
from pathlib import Path
import sqlite3
from typing import List, Tuple
from unittest.mock import patch

import pytest

from betting_engine.ai_feedback_loop import AIFeedbackLoopManager, AIFeedbackRecord
from betting_engine.codex_model_synthesizer import CodexModelSynthesizer, GENERATED_MODELS_DIR
from betting_engine.daily_quant_council import convene_daily_quant_council
from betting_engine.failure_forensics import ForensicDossier
from betting_engine.historical_trainer import HistoricalCandidateTrainer, WagerRow
from betting_engine.hypothesis_engine import ResearchRecord
from betting_engine.market_autopsy import (
    MarketAutopsyAnalyzer,
    TargetedMarketAutopsyAnalyzer,
    TargetedSynthesisBriefBuilder,
)
from betting_engine.quant_council import CouncilAdvice, council_prompt, convene_quant_council
from betting_engine.quant_crucible import apply_hypothesis_simulation, run_crucible_walk_forward
from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution

ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_PROMPT_BUZZWORDS = (
    "negative binomial",
    "negativebinomial",
    "copula",
    "weibull",
    "renewal hazard",
    "bayesian shrinkage",
    "dixon-coles",
    "dixoncoles",
    "skellam",
    "markov chain",
    "poisson",
    "asymmetric laplace",
    "zero-inflated",
    "james-stein",
    "kalman",
    "gumbel",
    "clayton",
    "max 3.5% probability adjustment",
    "±3.5%",
)


def _extract_function_string_constants(py_path: Path, func_names: set[str]) -> List[Tuple[str, str]]:
    """Extracts all AST string constants inside the named prompt-building functions."""
    tree = ast.parse(py_path.read_text(encoding="utf-8"))
    found: List[Tuple[str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in func_names:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    found.append((node.name, sub.value))
    return found


def test_zero_prompt_anchoring_ast_and_rendered_prompts_across_rd_and_council(tmp_path: Path):
    """Lexical + AST + rendered-prompt scan proving zero exemplar buzzwords across all 6 R&D/Council modules."""
    target_prompt_functions = {
        "src/betting_engine/codex_model_synthesizer.py": {
            "_query_codex_for_model_code",
            "_query_claude_for_domain_hypothesis",
            "_query_grok_for_red_team_critique",
            "_query_claude_for_model_code",
        },
        "src/betting_engine/quant_council.py": {
            "council_prompt",
            "convene_quant_council",
        },
        "src/betting_engine/daily_quant_council.py": {
            "_query_member_for_daily",
            "convene_daily_quant_council",
        },
        "src/betting_engine/quant_rd_agent.py": {
            "run_autonomous_cycle",
        },
        "src/betting_engine/ai_feedback_loop.py": {
            "get_in_context_learning_prompt",
        },
        "src/betting_engine/market_autopsy.py": {
            "build_targeted_prompt",
        },
    }

    for rel_file, fn_set in target_prompt_functions.items():
        fpath = ROOT / rel_file
        assert fpath.is_file(), f"Missing target module {rel_file}"
        for fn_name, literal_str in _extract_function_string_constants(fpath, fn_set):
            low = literal_str.lower()
            for buzz in FORBIDDEN_PROMPT_BUZZWORDS:
                assert buzz not in low, (
                    f"Constitutional Commandment 10 violation in {rel_file}:{fn_name}: "
                    f"forbidden anchoring/clamp phrase '{buzz}' found in literal: {literal_str!r}"
                )

    # Also verify quant_council.py contains zero static pseudo-synthesis recipe identifiers anywhere in file
    qc_src = (ROOT / "src/betting_engine/quant_council.py").read_text(encoding="utf-8")
    for legacy_pseudo_token in (
        "codex_bayesian_calibration_shrinkage",
        "negbin_overdispersion_correction",
        "key_number_kernel_shrinkage",
        "bayesian_empirical_prior_shrinkage",
        "Quantitative Bayesian shrinkage",
        "max 3.5% probability adjustment",
        "±3.5%",
    ):
        assert legacy_pseudo_token not in qc_src, (
            f"Pseudo-synthesis / static clamp remnant still present in quant_council.py: {legacy_pseudo_token}"
        )

    # Render live prompts from MarketAutopsy, AIFeedbackLoopManager, and council_prompt and scan rendered output
    db_file = tmp_path / "shadow_incubator.sqlite3"
    fb_mgr = AIFeedbackLoopManager(db_path=db_file)
    fb_mgr.record_synthesis_attempt(
        AIFeedbackRecord(
            id="fb_anchor_chk",
            segment_key="NBA|full_game|totals",
            league="NBA",
            scope="full_game",
            family="totals",
            model_id="m_anchor_chk",
            class_name="NegativeBinomialCopulaModel_NBA",
            generator_provider="codex",
            source_file_path="",
            crucible_passed=False,
            graduation_status="preflight_failed",
            failure_reason="NegativeBinomialCopulaModel_NBA failed probability sum=0.91",
        )
    )
    rendered_fb = fb_mgr.get_in_context_learning_prompt("NBA", "totals")
    rendered_autopsy = TargetedSynthesisBriefBuilder.build_targeted_prompt(
        TargetedMarketAutopsyAnalyzer(db_file).analyze_market("NBA|full_game|totals")
    )
    rendered_council = council_prompt(
        {"id": "b1", "title": "NBA totals", "objective": "Eliminate calibration drift", "acceptance": "$0.50-$8.00"},
        "quant_remedy",
    )
    for rendered in (rendered_fb, rendered_autopsy, rendered_council):
        low_r = rendered.lower()
        for buzz in FORBIDDEN_PROMPT_BUZZWORDS:
            assert buzz not in low_r, f"Rendered prompt leaked anchoring phrase '{buzz}':\n{rendered}"


def test_quant_council_uses_genuine_ai_formulation_and_honest_offline_fallback(tmp_path: Path, monkeypatch):
    """Proves convene_quant_council preserves real AI mathematical rules (no if-else overwrite) and honest offline notes."""
    import betting_engine.quant_council as qc

    monkeypatch.setattr(qc, "SESSIONS_FILE", tmp_path / "council_sessions.jsonl")

    dossier = ForensicDossier(
        segment="NBA|full_game|totals",
        league="NBA",
        scope="full_game",
        family="totals",
        evaluated_at="2026-12-01T12:00:00Z",
        total_bets=18,
        losses=12,
        wins=6,
        pushes=0,
        win_rate_pct=33.3,
        total_staked=18.0,
        total_pnl=-6.40,
        roi_pct=-11.2,
        primary_failure_mode="CALIBRATION_OVERCONFIDENCE",
        confidence_score=0.91,
        actionable_remedy="Recalibrate variance",
        failure_breakdown={},
    )

    # 1. Online AI case: Codex proposes a concrete continuous calibration + EV hurdle formula
    captured_briefs = []

    def fake_online_member(provider, kind, brief, policy, timeout=45):
        captured_briefs.append(brief)
        if provider == "codex":
            txt = "RULE: temperature=1.45; ev_hurdle=0.048; dampen extreme logit tails on high-tempo totals"
        elif provider == "claude":
            txt = "Transition pace spikes in 4Q create heavy right-tail scoring variance."
        else:
            txt = "Require out-of-sample fold stability before live capital scaling."
        return CouncilAdvice(provider=provider, role="advisory", kind=kind, text=txt, sha256=f"sha_{provider}")

    monkeypatch.setattr(qc, "_query_council_member", fake_online_member)
    session_online = convene_quant_council(dossier, force_refresh=True)
    assert session_online is not None
    assert captured_briefs, "Council members must receive the brief"
    assert "max 3.5%" not in captured_briefs[0]["acceptance"]
    assert "$0.50-$8.00" in captured_briefs[0]["acceptance"]
    assert "ΔBrier > 0" in captured_briefs[0]["acceptance"]
    assert "ΔROI >= 0" in captured_briefs[0]["acceptance"]

    hyp_online = session_online.synthesized_hypothesis
    assert hyp_online is not None
    assert "temperature=1.45" in hyp_online["proposed_formula_or_rule"]
    assert "ev_hurdle=0.048" in hyp_online["proposed_formula_or_rule"]

    # Verify quant_crucible genuinely parses and evaluates the AI's continuous formula on historical decisions
    rec = ResearchRecord(
        hypothesis_id=hyp_online["hypothesis_id"],
        segment=dossier.segment,
        league=dossier.league,
        category=hyp_online["category"],
        title=hyp_online["title"],
        rationale=hyp_online["rationale"],
        proposed_formula_or_rule=hyp_online["proposed_formula_or_rule"],
        status="proposed",
        created_at=datetime.now(timezone.utc).isoformat(),
        updated_at=datetime.now(timezone.utc).isoformat(),
    )

    # Sub-hurdle low-edge bet (p_orig=0.58 -> dampened via temp=1.45 to ~0.555; at odds 1.85 EV=+2.7% < 4.8% hurdle -> filtered!)
    p_low, inc_low = apply_hypothesis_simulation(
        {"payload": {"league": "NBA", "market": "totals", "side": "over", "probability": 0.58, "reference_odds": 1.85}},
        rec,
    )
    assert inc_low is False and p_low is None

    # High-conviction bet (p_orig=0.70 -> dampened via temp=1.45 to ~0.642; at odds 1.95 EV=+25.2% >= 4.8% -> retained with continuous calibration!)
    p_high, inc_high = apply_hypothesis_simulation(
        {"payload": {"league": "NBA", "market": "totals", "side": "over", "probability": 0.70, "reference_odds": 1.95}},
        rec,
    )
    assert inc_high is True
    assert p_high is not None and 0.50 < p_high < 0.70

    # Walk-forward Crucible evaluation across 12 chronological decisions (6 overconfident low-edge losses + 6 high-edge wins)
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE system_decisions (payload TEXT, status TEXT, pnl REAL, outcome_evidence TEXT, issued_at TEXT)")
    import json
    for idx in range(12):
        if idx % 2 == 0:
            pl = {"league": "NBA", "market": "totals", "side": "over", "probability": 0.58, "reference_odds": 1.85, "stake": 1.0}
            st, pnl = "lost", -1.0
        else:
            pl = {"league": "NBA", "market": "totals", "side": "over", "probability": 0.70, "reference_odds": 1.95, "stake": 1.0}
            st, pnl = "won", 0.95
        conn.execute(
            "INSERT INTO system_decisions VALUES (?, ?, ?, '{}', ?)",
            (json.dumps(pl), st, pnl, f"2026-11-{(idx % 28) + 1:02d}T12:00:00Z"),
        )
    conn.commit()
    wf_res = run_crucible_walk_forward(rec, conn, min_sample_size=4)
    conn.close()
    assert wf_res.passed is True
    assert wf_res.roi_delta_pct > 20.0
    assert wf_res.brier_improvement > 0.0
    assert "oos_fold_1" in wf_res.evidence_payload.get("chronological_walk_forward_folds", {})

    # 2. Offline AI case: all providers return None -> honest unavailable note, zero fake Bayesian/negbin prose
    monkeypatch.setattr(qc, "_query_council_member", lambda *a, **k: None)
    session_offline = convene_quant_council(dossier, force_refresh=True)
    assert session_offline is not None
    hyp_off = session_offline.synthesized_hypothesis
    assert hyp_off is not None
    assert hyp_off["category"] in ("empirical_calibration", "empirical_ev_gate")
    assert "unavailable (provider offline or circuit-open)" in hyp_off["rationale"]
    for forbidden_fake in ("bayesian", "negbin", "±3.5%", "max 3.5%"):
        assert forbidden_fake not in hyp_off["rationale"].lower()
        assert forbidden_fake not in hyp_off["proposed_formula_or_rule"].lower()

    daily_off = convene_daily_quant_council(
        data_dir=tmp_path, as_of="2026-12-01T08:00:00Z", force_refresh=True, policy_override={"enabled": False}
    )
    assert "unavailable" in daily_off.claude_domain_insights.lower()
    assert "unavailable" in daily_off.codex_math_guidance.lower()
    assert "unavailable" in daily_off.grok_redteam_critique.lower()


def _build_split_leakage_db(db_path: Path, mutate_oos: bool) -> None:
    """Seeds 30 chronological wagers: identical 18 train rows [0..17], radically different 12 OOS rows [18..29]."""
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("""
            CREATE TABLE incubated_wagers (
                id TEXT PRIMARY KEY,
                game_id TEXT,
                league TEXT,
                scope TEXT,
                family TEXT,
                sub_family TEXT,
                selection TEXT,
                line REAL,
                odds REAL,
                model_prob REAL,
                market_prob REAL,
                side TEXT,
                result TEXT,
                pnl REAL,
                captured_at TEXT,
                settled_at TEXT,
                status TEXT
            )
        """)
        # Identical first 18 chronological training wagers (60% prefix)
        for i in range(18):
            is_win = (i % 3 == 0)
            line_v = 220.5 + (i % 5) * 1.5
            side_v = "over" if (i % 2 == 0) else "under"
            sel_v = f"{side_v.title()} {line_v}"
            odds_v = 1.95
            mp_v = 0.61 if side_v == "over" else 0.56
            res_v = "won" if is_win else "lost"
            pnl_v = 0.95 if is_win else -1.0
            ts = f"2026-11-{(i + 1):02d}T12:00:00Z"
            conn.execute(
                "INSERT INTO incubated_wagers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'settled')",
                (f"tr_{i}", f"g_tr_{i}", "NBA", "full_game", "totals", "totals", sel_v, line_v, odds_v, mp_v, 0.50, side_v, res_v, pnl_v, ts, ts),
            )

        # Trailing 12 chronological OOS wagers (40% holdout)
        for j in range(18, 30):
            ts = f"2026-11-{(j + 1):02d}T12:00:00Z"
            if not mutate_oos:
                # World A: All 12 OOS Overs win at 2.10 odds on line 216.5
                conn.execute(
                    "INSERT INTO incubated_wagers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'settled')",
                    (f"oos_{j}", f"g_oos_{j}", "NBA", "full_game", "totals", "totals", "Over 216.5", 216.5, 2.10, 0.55, 0.48, "over", "won", 1.10, ts, ts),
                )
            else:
                # World B: All 12 OOS wagers are losses with extreme model overconfidence 0.92 & shifted line 214.5!
                conn.execute(
                    "INSERT INTO incubated_wagers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'settled')",
                    (f"oos_{j}", f"g_oos_{j}", "NBA", "full_game", "totals", "totals", "Over 214.5", 214.5, 2.10, 0.92, 0.48, "over", "lost", -1.0, ts, ts),
                )
        conn.commit()


def test_zero_chronological_autopsy_and_parameter_leakage_bit_for_bit(tmp_path: Path):
    """Mutating trailing 40% OOS outcomes/lines/residuals yields bit-for-bit identical train autopsy, prompts, and model params."""
    dir_a = tmp_path / "world_a"
    dir_b = tmp_path / "world_b"
    dir_a.mkdir()
    dir_b.mkdir()
    _build_split_leakage_db(dir_a / "shadow_incubator.sqlite3", mutate_oos=False)
    _build_split_leakage_db(dir_b / "shadow_incubator.sqlite3", mutate_oos=True)

    synth_a = CodexModelSynthesizer(data_dir=dir_a)
    synth_b = CodexModelSynthesizer(data_dir=dir_b)

    captured_prompts_a: List[str] = []
    captured_prompts_b: List[str] = []
    captured_autopsies_a = []
    captured_autopsies_b = []

    orig_analyze_a = synth_a.autopsy_analyzer.analyze_market
    orig_analyze_b = synth_b.autopsy_analyzer.analyze_market

    def spy_analyze_a(*args, **kwargs):
        res = orig_analyze_a(*args, **kwargs)
        captured_autopsies_a.append(res)
        return res

    def spy_analyze_b(*args, **kwargs):
        res = orig_analyze_b(*args, **kwargs)
        captured_autopsies_b.append(res)
        return res

    def spy_codex_a(seg, targeted_prob, ctx, mid, **kw):
        captured_prompts_a.append(targeted_prob)
        return None

    def spy_codex_b(seg, targeted_prob, ctx, mid, **kw):
        captured_prompts_b.append(targeted_prob)
        return None

    created_files = []
    try:
        with patch.object(synth_a.autopsy_analyzer, "analyze_market", side_effect=spy_analyze_a), \
             patch.object(synth_a, "_query_claude_for_domain_hypothesis", return_value=None), \
             patch.object(synth_a, "_query_grok_for_red_team_critique", return_value=None), \
             patch.object(synth_a, "_query_codex_for_model_code", side_effect=spy_codex_a), \
             patch.object(synth_a, "_query_claude_for_model_code", return_value=None):
            rec_a = synth_a.synthesize_and_screen_candidate("NBA|full_game|totals", allow_fast_lane=False)
            created_files.append(GENERATED_MODELS_DIR / f"{rec_a.model_id}.py")

        with patch.object(synth_b.autopsy_analyzer, "analyze_market", side_effect=spy_analyze_b), \
             patch.object(synth_b, "_query_claude_for_domain_hypothesis", return_value=None), \
             patch.object(synth_b, "_query_grok_for_red_team_critique", return_value=None), \
             patch.object(synth_b, "_query_codex_for_model_code", side_effect=spy_codex_b), \
             patch.object(synth_b, "_query_claude_for_model_code", return_value=None):
            rec_b = synth_b.synthesize_and_screen_candidate("NBA|full_game|totals", allow_fast_lane=False)
            created_files.append(GENERATED_MODELS_DIR / f"{rec_b.model_id}.py")

        assert len(captured_autopsies_a) == 1 and len(captured_autopsies_b) == 1
        aut_a, aut_b = captured_autopsies_a[0], captured_autopsies_b[0]

        # Strictly 18 train wagers (60% of 30) — ZERO access to trailing 12 OOS wagers!
        assert aut_a.sample_size == 18
        assert aut_b.sample_size == 18

        dict_a = aut_a.to_dict()
        dict_b = aut_b.to_dict()
        dict_a.pop("analyzed_at", None)
        dict_b.pop("analyzed_at", None)
        assert dict_a == dict_b, "Autopsy leaked trailing OOS wagers!"

        # Prompts constructed for AI synthesis must be character-for-character identical
        assert captured_prompts_a == captured_prompts_b and len(captured_prompts_a) == 1

        # Evolutionary crossover candidate parameters (home_drift, away_drift, line_slope, temp_scale, disp_alpha)
        # must be bit-for-bit identical across World A and World B!
        evo_a = synth_a._synthesize_evolutionary_crossover_candidates("NBA", "full_game", "totals", "fixed_id", autopsy=aut_a)
        evo_b = synth_b._synthesize_evolutionary_crossover_candidates("NBA", "full_game", "totals", "fixed_id", autopsy=aut_b)
        assert evo_a == evo_b, "Evolutionary candidate generation leaked OOS data!"

        # Meanwhile, honest disjoint OOS evaluation reflects the real OOS difference (World B has -100% OOS ROI and fails)
        assert rec_b.crucible_passed is False
        assert rec_b.oos_simulated_roi < 0.0
    finally:
        for gf in created_files:
            if gf.exists():
                gf.unlink()


def test_single_outlier_longshot_and_correlated_multiline_blowout_rejected(tmp_path: Path):
    """Proves 1W-14L @ 25.0 odds (+66.7% raw ROI) and 24 alt-lines on 2 blowout games are 100% rejected."""
    synth = CodexModelSynthesizer(data_dir=tmp_path)
    ctx = {"home_expected": 2.0, "away_expected": 1.5}

    # 1. Single-Outlier Ruinous Longshot: 1W - 14L at 25.0 odds (+66.7% arithmetic ROI, -100% LOO ROI, negative Kelly log-wealth!)
    class RuinousLongshotModel(BaseCandidateModel):
        def __init__(self):
            super().__init__(model_id="ruin_25x", version="1.0", league="EPL", scope="full_game", family="three_way")

        def predict_distribution(self, game_context):
            return DiscreteDistribution(probabilities={"home": 0.42, "draw": 0.18, "away": 0.40})

    longshot_oos = []
    for i in range(15):
        res_str = "won" if i == 0 else "lost"
        pnl_val = 24.0 if res_str == "won" else -1.0
        longshot_oos.append(
            WagerRow(("Home", None, 25.0, 0.42, 0.04, "home", res_str, pnl_val, f"2026-11-{(i + 1):02d}T12:00:00Z"), game_id=f"epl_g_{i}")
        )

    m_outlier = synth._evaluate_candidate_hypothesis_on_oos(
        "EPL|full_game|three_way",
        RuinousLongshotModel(),
        ctx,
        longshot_oos,
        "three_way",
        total_wagers=38,
        total_distinct_games=38,
    )
    # Arithmetic ROI is +66.7% (+10u / 15 games), yet Leave-One-Out ROI is -100% and Kelly log-wealth is strictly negative!
    assert m_outlier["sim_roi"] > 0.60
    assert m_outlier["loo_roi"] == pytest.approx(-1.0, abs=1e-6)
    assert m_outlier["mean_log_wealth"] < 0.0
    assert m_outlier["game_wins"] == 1
    assert m_outlier["crucible_ok"] is False

    # Even if a calibrated-looking model assigns modest p=0.06 at 24.0 odds (1W-14L -> +60.0% raw arithmetic ROI),
    # Leave-One-Outlier-Out (-100% < -2%) and game_wins (1 < 3) still strictly reject it!
    class ModestProbLongshotModel(BaseCandidateModel):
        def __init__(self):
            super().__init__(model_id="modest_24x", version="1.0", league="EPL", scope="full_game", family="three_way")

        def predict_distribution(self, game_context):
            return DiscreteDistribution(probabilities={"home": 0.06, "draw": 0.24, "away": 0.70})

    modest_24x_oos = [
        WagerRow(("Home", None, 24.0, 0.06, 0.041, "home", "won" if i == 0 else "lost", 23.0 if i == 0 else -1.0, f"2026-11-{(i + 1):02d}T12:00:00Z"), game_id=f"epl_m_{i}")
        for i in range(15)
    ]
    m_modest_outlier = synth._evaluate_candidate_hypothesis_on_oos(
        "EPL|full_game|three_way",
        ModestProbLongshotModel(),
        ctx,
        modest_24x_oos,
        "three_way",
        total_wagers=38,
        total_distinct_games=38,
    )
    assert m_modest_outlier["sim_roi"] == pytest.approx(9.0 / 15.0, abs=1e-6)  # +60.0% raw arithmetic ROI
    assert m_modest_outlier["loo_roi"] == pytest.approx(-1.0, abs=1e-6)
    assert m_modest_outlier["crucible_ok"] is False

    # 2. Correlated Multi-Line Blowout Inflation: 12 alt-spread lines on each of 2 blowout games (24 rows, ONLY 2 distinct games!)
    class AltSpreadModel(BaseCandidateModel):
        def __init__(self):
            super().__init__(model_id="alt_sp", version="1.0", league="NBA", scope="full_game", family="spreads")

        def predict_distribution(self, game_context):
            return DiscreteDistribution.from_scores({(128, 98): 0.75, (102, 108): 0.25})

    blowout_2games_oos = []
    for g_idx in range(2):
        for alt_k in range(12):
            line_val = -1.5 - alt_k * 1.0
            blowout_2games_oos.append(
                WagerRow(
                    (f"Home {line_val}", line_val, 2.80, 0.75, 0.36, "home", "won", 1.80, f"2026-11-2{g_idx}T12:00:00Z"),
                    game_id=f"nba_blowout_{g_idx}",
                )
            )

    m_multiline = synth._evaluate_candidate_hypothesis_on_oos(
        "NBA|full_game|spreads",
        AltSpreadModel(),
        {"home_expected": 115.0, "away_expected": 108.0},
        blowout_2games_oos,
        "spreads",
        total_wagers=60,
        total_distinct_games=5,
    )
    assert m_multiline["oos_accepted"] == 24
    assert m_multiline["oos_distinct_games"] == 2
    assert m_multiline["min_distinct_games"] >= 6
    assert m_multiline["crucible_ok"] is False

    # 3. Per-Game Equal-Weight ROI Proof: 1 blowout game with 12 winning alt-lines @ 4.00 (+36u raw)
    #    plus 9 distinct games with 1 losing line each (-9u raw).
    #    Raw row math would hallucinate +27 / 21 = +128.6% ROI; game-equal-weighted ROI is (+3.0 - 9.0) / 10 = -60.0%!
    mixed_corr_oos = []
    for alt_k in range(12):
        line_val = -1.5 - alt_k * 1.0
        mixed_corr_oos.append(
            WagerRow((f"Home {line_val}", line_val, 4.00, 0.75, 0.25, "home", "won", 3.00, "2026-11-10T12:00:00Z"), game_id="blowout_one")
        )
    for loss_g in range(9):
        mixed_corr_oos.append(
            WagerRow(("Home -2.5", -2.5, 2.00, 0.75, 0.50, "home", "lost", -1.00, f"2026-11-1{loss_g + 1}T12:00:00Z"), game_id=f"normal_loss_{loss_g}")
        )

    m_equal_game = synth._evaluate_candidate_hypothesis_on_oos(
        "NBA|full_game|spreads",
        AltSpreadModel(),
        {"home_expected": 115.0, "away_expected": 108.0},
        mixed_corr_oos,
        "spreads",
        total_wagers=40,
        total_distinct_games=25,
    )
    assert m_equal_game["oos_accepted"] == 21
    assert m_equal_game["oos_distinct_games"] == 10
    assert m_equal_game["sim_roi"] == pytest.approx(-0.60, abs=1e-6)
    assert m_equal_game["crucible_ok"] is False

    # Also verify HistoricalCandidateTrainer rejects 2-game correlated alt-line blowouts in SQLite DB
    trainer_db = tmp_path / "trainer_multiline.sqlite3"
    with sqlite3.connect(str(trainer_db)) as conn:
        conn.execute("""
            CREATE TABLE incubated_wagers (
                id TEXT PRIMARY KEY, game_id TEXT, league TEXT, scope TEXT, family TEXT, sub_family TEXT,
                selection TEXT, side TEXT, line REAL, odds REAL, model_prob REAL, market_prob REAL,
                captured_at TEXT, status TEXT, result TEXT, pnl REAL
            )
        """)
        idx_w = 0
        for g_idx in range(4):  # Only 4 distinct games across 48 rows (2 train games, 2 OOS games!)
            for alt_k in range(12):
                lv = -1.5 - alt_k * 0.5
                conn.execute(
                    "INSERT INTO incubated_wagers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'settled', 'won', 2.20)",
                    (f"tw_{idx_w}", f"only_game_{g_idx}", "NBA", "full_game", "spreads", "spreads", f"Home {lv}", "home", lv, 3.20, 0.65, 0.31, f"2026-11-0{g_idx + 1}T12:{alt_k:02d}:00Z"),
                )
                idx_w += 1
        conn.commit()

    trainer = HistoricalCandidateTrainer(db_path=trainer_db)
    assert trainer.train_and_screen_demoted_market("NBA|full_game|spreads", min_samples=10) is None


def test_multiple_testing_hurdle_monotonicity_and_marginal_false_positive_rejection(tmp_path: Path):
    """Proves num_trials=20 enforces strictly higher ROI & Brier hurdles than num_trials=1 and rejects marginal noise."""
    synth = CodexModelSynthesizer(data_dir=tmp_path)

    class MarginalEdgeModel(BaseCandidateModel):
        def __init__(self):
            super().__init__(model_id="marg_1", version="1.0", league="NBA", scope="full_game", family="moneyline")

        def predict_distribution(self, game_context):
            return DiscreteDistribution(probabilities={"home": 0.54, "away": 0.46})

    # Construct 25 independent OOS games: 13 wins @ 2.00 (+13u) and 12 losses (-12u) -> sim_roi = +1/25 = +4.00%
    # Market prob = 0.497, Model prob = 0.540:
    # brier_mkt = (13*(0.503^2) + 12*(0.497^2))/25 = (3.289117 + 2.964108)/25 = 0.250129
    # brier_mod = (13*(0.460^2) + 12*(0.540^2))/25 = (2.750800 + 3.499200)/25 = 0.250000
    # delta_brier = +0.000129 (> 0.0 for K=1, but < +0.00260 hurdle for K=20; also +4.00% ROI < +4.365% hurdle for K=20!)
    marginal_oos = [
        WagerRow(
            ("Home", None, 2.00, 0.54, 0.497, "home", "won" if (i % 2 == 0) else "lost", 1.0 if (i % 2 == 0) else -1.0, f"2026-11-{(i % 25) + 1:02d}T12:00:00Z"),
            game_id=f"g_marg_{i}",
        )
        for i in range(25)
    ]

    m_k1 = synth._evaluate_candidate_hypothesis_on_oos(
        "NBA|full_game|moneyline", MarginalEdgeModel(), {}, marginal_oos, "moneyline", total_wagers=65, total_distinct_games=65, num_trials=1
    )
    m_k6 = synth._evaluate_candidate_hypothesis_on_oos(
        "NBA|full_game|moneyline", MarginalEdgeModel(), {}, marginal_oos, "moneyline", total_wagers=65, total_distinct_games=65, num_trials=6
    )
    m_k20 = synth._evaluate_candidate_hypothesis_on_oos(
        "NBA|full_game|moneyline", MarginalEdgeModel(), {}, marginal_oos, "moneyline", total_wagers=65, total_distinct_games=65, num_trials=20
    )

    # Strict monotonicity in num_trials
    assert m_k1["min_roi_hurdle"] == pytest.approx(0.035, abs=1e-9)
    assert m_k1["min_brier_hurdle"] == pytest.approx(0.0, abs=1e-9)
    assert m_k1["min_roi_hurdle"] < m_k6["min_roi_hurdle"] < m_k20["min_roi_hurdle"]
    assert m_k1["min_brier_hurdle"] < m_k6["min_brier_hurdle"] < m_k20["min_brier_hurdle"]
    assert m_k1["composite_score"] > m_k6["composite_score"] > m_k20["composite_score"]

    # Single-hypothesis evaluation passes (+4.0% >= +3.5%, delta_brier > 0, LOO ROI = 0.0 >= -2%, log-wealth > 0),
    # whereas 20-trial data-snooped screening rejects!
    assert m_k1["crucible_ok"] is True
    assert m_k20["crucible_ok"] is False


def test_production_small_sample_never_recycles_in_sample_wagers_as_fake_oos(tmp_path: Path):
    """In production mode (_strict_walk_forward_split=True / non-pytest), <13 wagers never evaluates in-sample data as OOS."""
    db_file = tmp_path / "shadow_incubator.sqlite3"
    with sqlite3.connect(str(db_file)) as conn:
        conn.execute("""
            CREATE TABLE incubated_wagers (
                id TEXT PRIMARY KEY, game_id TEXT, league TEXT, scope TEXT, family TEXT, sub_family TEXT,
                selection TEXT, line REAL, odds REAL, model_prob REAL, market_prob REAL, side TEXT,
                result TEXT, pnl REAL, captured_at TEXT, status TEXT
            )
        """)
        for i in range(10):
            conn.execute(
                "INSERT INTO incubated_wagers VALUES (?, ?, 'NHL', 'period_3', 'totals', 'totals', 'Over 1.5', 1.5, 2.10, 0.65, 0.48, 'over', 'won', 1.10, ?, 'settled')",
                (f"w_sm_{i}", f"g_sm_{i}", f"2026-11-{(i + 1):02d}T12:00:00Z"),
            )
        conn.commit()

    synth = CodexModelSynthesizer(data_dir=tmp_path)
    synth._strict_walk_forward_split = True
    rec = synth.synthesize_and_screen_candidate("NHL|period_3|totals", force_archetype="hurdle")
    assert rec.crucible_passed is False
    assert any("disjoint OOS" in err or "Insufficient" in err for err in rec.validation_errors)

