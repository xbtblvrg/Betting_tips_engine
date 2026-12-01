"""Anti-tautological behavioral verification for AI quota & token burn safeguards.

Validates:
1. Cross-process provider circuit breaker (45m on 1-2 CLI failures, 2h on >=3, ignore lock-busy & AST errors, clean reset on recovery).
2. Per-segment exponential LLM cooldown (6h after 1 failed LLM attempt, 24h after 2+ in 24h or 3+ in 72h) preserving Stage-0 fast-lane & zero-token algorithmic fallback without extending cooldown.
3. 7-day domain hypothesis & red-team critique reuse from ai_synthesis_feedback_loop (0 duplicate calls).
4. Single-shot Claude synthesis (1 invoke('claude', ...) call instead of 2 when Codex is circuit-open/disabled) and bounded Grok critique.
5. AutonomousModelDiscoveryEngine updates last_screened_at even on Crucible failure and rotates [:2] fresh markets across the entire universe without starvation.
6. Development runner single-worker capacity and retry-resolver idempotency preventing 8-minute retry churn.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
from unittest.mock import patch

from betting_engine.ai_archetype_developer import AIArchetypeDeveloperAgent
from betting_engine.ai_feedback_loop import AIFeedbackLoopManager, AIFeedbackRecord
from betting_engine.autonomous_model_discovery import AutonomousModelDiscoveryEngine
from betting_engine.autonomous_retry_resolver import AutonomousRetryResolver
from betting_engine.codex_model_synthesizer import CodexModelSynthesizer, GENERATED_MODELS_DIR
from betting_engine.development import parallel_limit
from betting_engine.learning import LearningWorker
from betting_engine.resource_capacity import _config as parse_resource_config
from betting_engine.storage import Store


def _seed_incubator_db(db_path: Path, segment_key: str = "NBA|quarter_1|moneyline", win_ratio: float = 0.25) -> None:
    parts = segment_key.split("|")
    league, scope, family = parts[0], parts[1], parts[2]
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS incubated_wagers (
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
                status TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS demoted_markets (
                id TEXT PRIMARY KEY,
                segment_key TEXT UNIQUE,
                league TEXT,
                scope TEXT,
                family TEXT,
                sub_family TEXT,
                demoted_at TEXT,
                rolling_roi REAL DEFAULT -0.08,
                rolling_pnl REAL DEFAULT -4.0,
                games INTEGER DEFAULT 12,
                reason TEXT DEFAULT 'underperforming',
                stats TEXT DEFAULT '{}',
                incubation_phase TEXT DEFAULT 'research_training',
                incubated_model_id TEXT,
                model_archetype TEXT,
                model_params TEXT,
                historical_roi REAL DEFAULT 0.0,
                historical_brier_delta REAL DEFAULT 0.0,
                historical_sample_size INTEGER DEFAULT 0,
                admitted_to_incubator_at TEXT,
                last_screened_at TEXT
            )
        """)
        total_wagers = 20
        loss_every = 5 if win_ratio >= 0.5 else 0
        for i in range(total_wagers):
            if win_ratio >= 0.5:
                res = "lost" if (loss_every and (i % loss_every == loss_every - 1)) else "won"
            else:
                res = "won" if (i % 5 == 0) else "lost"
            pnl = 1.0 if res == "won" else -1.0
            conn.execute(
                """
                INSERT OR REPLACE INTO incubated_wagers (
                    id, game_id, league, scope, family, sub_family, selection, line, odds,
                    model_prob, market_prob, side, result, pnl, captured_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, 'Home', NULL, 2.00, 0.56, 0.50, 'home', ?, ?, ?, 'settled')
                """,
                (f"w_{league}_{scope}_{family}_{i}", f"g_{i}", league, scope, family, family, res, pnl, f"2026-11-{(i % 25) + 1:02d}T12:00:00Z"),
            )
        conn.commit()


def test_provider_circuit_breaker_trips_scales_ignores_lock_or_ast_and_resets(tmp_path: Path):
    """Verifies cross-process provider circuit breaker cooldown math and reset semantics."""
    synth_1 = CodexModelSynthesizer(data_dir=tmp_path)
    base_epoch = 1_764_580_000.0

    # 1. First CLI failure -> 45-minute (2700s) cooldown
    codex_calls = []

    def fake_dead_codex(cfg, prompt, **kwargs):
        codex_calls.append(prompt)
        return {"returncode": 1, "state": "cli_error", "stdout": "", "stderr": "Quota exhausted"}

    with patch.object(synth_1, "_invoke_codex_with_watchdog", side_effect=fake_dead_codex):
        res1 = synth_1._query_codex_for_model_code("NBA|quarter_1|moneyline", "Diag", {}, "m_cb_1")
        assert res1 is None
        assert len(codex_calls) == 1

        # Second synthesizer instance sharing tmp_path sees circuit open -> 0 subprocess calls!
        synth_2 = CodexModelSynthesizer(data_dir=tmp_path)
        assert synth_2._is_provider_circuit_open("codex") is True
        res2 = synth_2._query_codex_for_model_code("NBA|half_1|moneyline", "Diag 2", {}, "m_cb_2")
        assert res2 is None
        assert len(codex_calls) == 1  # Strictly 0 extra CLI invocations during cooldown!

    cb_data = json.loads((tmp_path / "ai_provider_circuit_breaker.json").read_text(encoding="utf-8"))
    assert cb_data["codex"]["consecutive_failures"] == 1

    # 2. Verify cooldown duration scaling: 1-2 failures -> 2700s (45m), >=3 failures -> 7200s (2h)
    synth_1._record_provider_cli_outcome("claude", "cli_error", returncode=1, now_epoch=base_epoch)
    st_1 = synth_1._load_provider_circuit_state()["claude"]
    assert st_1["consecutive_failures"] == 1
    assert math.isclose(st_1["cooldown_until_epoch"] - base_epoch, 2700.0, abs_tol=1.0)
    assert synth_1._is_provider_circuit_open("claude", now_epoch=base_epoch + 2699.0) is True
    assert synth_1._is_provider_circuit_open("claude", now_epoch=base_epoch + 2701.0) is False

    synth_1._record_provider_cli_outcome("claude", "quota_exhausted", returncode=1, now_epoch=base_epoch + 2800.0)
    st_2 = synth_1._load_provider_circuit_state()["claude"]
    assert st_2["consecutive_failures"] == 2
    assert math.isclose(st_2["cooldown_until_epoch"] - (base_epoch + 2800.0), 2700.0, abs_tol=1.0)

    synth_1._record_provider_cli_outcome("claude", "quota_exhausted", returncode=1, now_epoch=base_epoch + 5600.0)
    st_3 = synth_1._load_provider_circuit_state()["claude"]
    assert st_3["consecutive_failures"] == 3
    assert math.isclose(st_3["cooldown_until_epoch"] - (base_epoch + 5600.0), 7200.0, abs_tol=1.0)

    # 3. Recovery: valid 'received_unreviewed' response (even if AST fails!) resets circuit breaker to 0
    @contextmanager
    def busy_lock(*args, **kwargs):
        yield False

    # Expire claude cooldown first, then check that busy lock does NOT increment failures
    synth_1._save_provider_circuit_state({})
    with patch("betting_engine.codex_model_synthesizer.file_lock", busy_lock):
        assert synth_1._query_claude_for_domain_hypothesis("NBA|full_game|totals", "Diag") is None
    assert synth_1._is_provider_circuit_open("claude") is False

    # Trip codex twice, expire cooldown, then return valid LLM text with bad AST -> circuit MUST reset (AST != CLI failure)
    synth_1._record_provider_cli_outcome("codex", "cli_error", returncode=1, now_epoch=base_epoch - 5000.0)
    assert synth_1._load_provider_circuit_state()["codex"]["consecutive_failures"] == 1

    def fake_recovered_codex_bad_ast(cfg, prompt, **kwargs):
        expected_m = cfg.get("model") or "gpt-6-astra"
        return {"returncode": 0, "state": None, "stdout": "not valid python code", "stderr": f"model: {expected_m}"}

    with patch.object(synth_1, "_invoke_codex_with_watchdog", side_effect=fake_recovered_codex_bad_ast):
        res_ast = synth_1._query_codex_for_model_code("NBA|quarter_1|moneyline", "Diag", {}, "m_cb_ast")
        assert res_ast is None
    st_recovered = synth_1._load_provider_circuit_state()["codex"]
    assert st_recovered["consecutive_failures"] == 0
    assert st_recovered["cooldown_until_epoch"] == 0.0
    assert synth_1._is_provider_circuit_open("codex") is False


def test_per_segment_llm_cooldown_preserves_fast_lane_and_blocks_repeat_llm_burn(tmp_path: Path):
    """Verifies 6h (1 failure) and 24h (2+ failures) per-segment LLM cooldown while preserving Stage-0 fast-lane."""
    db_path = tmp_path / "shadow_incubator.sqlite3"
    _seed_incubator_db(db_path, "NBA|quarter_1|moneyline", win_ratio=0.20)
    mgr = AIFeedbackLoopManager(db_path=db_path)
    synth = CodexModelSynthesizer(data_dir=tmp_path)

    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)

    # 1. Record 1 failed Claude attempt 2 hours ago -> on 6h cooldown at t=now, expired at t=now+5h (7h total)
    mgr.record_synthesis_attempt(AIFeedbackRecord(
        id="fb_cd_1",
        segment_key="NBA|quarter_1|moneyline",
        league="NBA",
        scope="quarter_1",
        family="moneyline",
        model_id="m_cd_1",
        class_name="FailedClaudeModel1",
        generator_provider="claude",
        source_file_path="",
        crucible_passed=False,
        created_at=(now - timedelta(hours=2)).isoformat(),
    ))
    assert synth._is_segment_llm_on_cooldown("NBA|quarter_1|moneyline", now=now) is True
    assert synth._is_segment_llm_on_cooldown("NBA|quarter_1|moneyline", now=now + timedelta(hours=5)) is False
    # Other segments are unaffected
    assert synth._is_segment_llm_on_cooldown("NBA|full_game|spreads", now=now) is False

    # 2. Record 2nd failed attempt (rescued by algorithmic_codex_engine, but had non-empty claude_hypothesis!) 1h ago -> 24h cooldown!
    mgr.record_synthesis_attempt(AIFeedbackRecord(
        id="fb_cd_2",
        segment_key="NBA|quarter_1|moneyline",
        league="NBA",
        scope="quarter_1",
        family="moneyline",
        model_id="m_cd_2",
        class_name="RescuedAlgoAfterClaudeHyp",
        generator_provider="algorithmic_codex_engine",
        source_file_path="",
        claude_hypothesis="First-quarter rotation mismatch creates early pace dispersion across starters.",
        crucible_passed=False,
        created_at=(now - timedelta(hours=1)).isoformat(),
    ))
    # At +8h (9h after 2nd failure), 6h window passed, but 2 failures in 24h keeps 24h cooldown active!
    assert synth._is_segment_llm_on_cooldown("NBA|quarter_1|moneyline", now=now + timedelta(hours=8)) is True
    # At +24h (25h after 2nd failure), 24h cooldown cleanly expires!
    assert synth._is_segment_llm_on_cooldown("NBA|quarter_1|moneyline", now=now + timedelta(hours=24)) is False

    # 3. Live call while on cooldown: Stage-0 misses -> 0 LLM calls, uses zero-token algorithmic fallback, writes NULL claude_hypothesis
    mgr.record_synthesis_attempt(AIFeedbackRecord(
        id="fb_cd_live",
        segment_key="NBA|half_2|moneyline",
        league="NBA",
        scope="half_2",
        family="moneyline",
        model_id="m_cd_live",
        class_name="RecentFailedClaudeModel",
        generator_provider="claude",
        source_file_path="",
        crucible_passed=False,
        created_at=datetime.now(timezone.utc).isoformat(),
    ))
    _seed_incubator_db(db_path, "NBA|half_2|moneyline", win_ratio=0.20)

    with patch.object(synth, "_query_claude_for_domain_hypothesis") as m_hyp, \
         patch.object(synth, "_query_grok_for_red_team_critique") as m_grok, \
         patch.object(synth, "_query_codex_for_model_code") as m_codex, \
         patch.object(synth, "_query_claude_for_model_code") as m_claude:
        rec_cd = synth.synthesize_and_screen_candidate("NBA|half_2|moneyline", domain_problem="Late foul variance")
        assert not m_hyp.called
        assert not m_grok.called
        assert not m_codex.called
        assert not m_claude.called
        assert rec_cd.syntax_valid is True
        assert rec_cd.validation_passed is True
        assert rec_cd.generator_provider in ("algorithmic_codex_engine", "evolutionary_crossover_engine")

    with sqlite3.connect(str(db_path)) as conn:
        saved_hyp = conn.execute(
            "SELECT claude_hypothesis FROM ai_synthesis_feedback_loop WHERE model_id = ?",
            (rec_cd.model_id,),
        ).fetchone()[0]
    assert saved_hyp is None  # Cooldown fallback must never write fake claude_hypothesis!

    # 4. Stage-0 Fast-Lane STILL executes and admits proven distilled archetypes even when segment is on LLM cooldown!
    _seed_incubator_db(db_path, "NBA|half_2|moneyline", win_ratio=0.85)
    dev = AIArchetypeDeveloperAgent(
        db_path=db_path,
        archetypes_dir=tmp_path / "distilled",
        generated_dir=tmp_path / "generated",
    )
    fast_code = """
from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution
class DistilledHalf2Winner(BaseCandidateModel):
    def __init__(self, model_id='d_h2', version='1.0', league='NBA', scope='half_2', family='moneyline'):
        super().__init__(model_id=model_id, version=version, league=league, scope=scope, family=family)
    def predict_distribution(self, game_context):
        return DiscreteDistribution.from_scores({(58, 52): 0.64, (50, 56): 0.36})
"""
    assert dev.distill_from_candidate(
        model_id="seed_distilled_h2",
        source_code=fast_code,
        class_name="DistilledHalf2Winner",
        league="NBA",
        scope="half_2",
        family="moneyline",
        oos_roi=0.22,
        delta_brier=0.03,
        provider="claude",
    ) is not None

    created_gen = None
    try:
        with patch.object(synth, "_query_claude_for_model_code") as m_claude_fl:
            rec_fl = synth.synthesize_and_screen_candidate("NBA|half_2|moneyline", domain_problem="Fast lane check")
            created_gen = GENERATED_MODELS_DIR / f"{rec_fl.model_id}.py"
            assert not m_claude_fl.called
            assert rec_fl.crucible_passed is True
            assert rec_fl.generator_provider == "distilled_ai_fast_lane"
            assert rec_fl.oos_simulated_roi >= 0.035
    finally:
        if created_gen and created_gen.exists():
            created_gen.unlink()


def test_7day_hypothesis_reuse_and_single_shot_claude_when_codex_circuit_open(tmp_path: Path):
    """Verifies 7-day hypothesis cache (0 duplicate calls) and 1-shot Claude synthesis when Codex is circuit-open."""
    db_path = tmp_path / "shadow_incubator.sqlite3"
    _seed_incubator_db(db_path, "NBA|full_game|moneyline", win_ratio=0.80)
    mgr = AIFeedbackLoopManager(db_path=db_path)
    synth = CodexModelSynthesizer(data_dir=tmp_path)

    # 1. Seed a 3-day-old passed or older (>24h, <7d) record with >=40 char claude_hypothesis & grok_critique
    cached_hyp_text = (
        "Transition defense decay on back-to-back road games shifts possession-adjusted expected margin nonlinearly."
    )
    cached_grok_text = (
        "Bound probability tails within [0.05, 0.95] and avoid high-degree polynomial terms on rest differential."
    )
    mgr.record_synthesis_attempt(AIFeedbackRecord(
        id="fb_cache_3d",
        segment_key="NBA|full_game|moneyline",
        league="NBA",
        scope="full_game",
        family="moneyline",
        model_id="m_cache_3d",
        class_name="OldModel3D",
        generator_provider="codex",
        source_file_path="",
        claude_hypothesis=cached_hyp_text,
        grok_critique=cached_grok_text,
        crucible_passed=False,
        created_at=(datetime.now(timezone.utc) - timedelta(days=3)).isoformat(),
    ))

    valid_model_code = """
from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution
class SingleShotClaudeNBAModel(BaseCandidateModel):
    def __init__(self, model_id='ss_nba', version='1.0', league='NBA', scope='full_game', family='moneyline'):
        super().__init__(model_id=model_id, version=version, league=league, scope=scope, family=family)
    def predict_distribution(self, game_context):
        return DiscreteDistribution.from_scores({(114, 106): 0.62, (105, 112): 0.38})
"""
    captured_codex_kwargs = {}

    def fake_codex_gen(seg, prob, ctx, mid, claude_hypothesis=None, grok_critique=None):
        captured_codex_kwargs["claude_hypothesis"] = claude_hypothesis
        captured_codex_kwargs["grok_critique"] = grok_critique
        return valid_model_code, "SingleShotClaudeNBAModel", "Codex with cached notes"

    created_files = []
    try:
        with patch.object(synth, "_query_claude_for_domain_hypothesis") as m_hyp, \
             patch.object(synth, "_query_grok_for_red_team_critique") as m_grok, \
             patch.object(synth, "_query_codex_for_model_code", side_effect=fake_codex_gen) as m_codex:
            rec_cached = synth.synthesize_and_screen_candidate("NBA|full_game|moneyline", domain_problem="Margin drift")
            created_files.append(GENERATED_MODELS_DIR / f"{rec_cached.model_id}.py")
            # Cached hypothesis & critique reused at 0 token cost!
            assert not m_hyp.called
            assert not m_grok.called
            assert m_codex.called
            assert captured_codex_kwargs["claude_hypothesis"] == cached_hyp_text
            assert captured_codex_kwargs["grok_critique"] == cached_grok_text
            assert rec_cached.crucible_passed is True

        # 2. Now trip Codex circuit breaker -> fresh segment NFL|full_game|moneyline MUST make 1 single invoke('claude') call (NOT 2!),
        # and single-platform NBA|full_game|home_total must make 0 Grok calls!
        _seed_incubator_db(db_path, "NBA|full_game|home_total", win_ratio=0.80)
        synth._record_provider_cli_outcome("codex", "cli_error", returncode=1)
        assert synth._is_provider_circuit_open("codex") is True

        invoke_calls = []

        def fake_invoke(provider, config, prompt, timeout=90, heartbeat=None):
            invoke_calls.append((provider, timeout, prompt))
            m_name = config.get("model") or "claude-opus-5-5"
            wrapped_resp = json.dumps({
                "result": f"```python\n{valid_model_code}\n```",
                "modelUsage": {m_name: {"inputTokens": 100, "outputTokens": 120}},
            })
            return {"returncode": 0, "state": None, "stdout": wrapped_resp, "stderr": ""}

        with patch("betting_engine.codex_model_synthesizer.invoke", side_effect=fake_invoke), \
             patch.object(synth, "_invoke_codex_with_watchdog") as m_dead_codex:
            rec_single = synth.synthesize_and_screen_candidate(
                "NBA|full_game|home_total",
                domain_problem="Single-shot synthesis check",
            )
            created_files.append(GENERATED_MODELS_DIR / f"{rec_single.model_id}.py")
            assert not m_dead_codex.called  # 0 Codex subprocess calls while circuit is open!
            claude_invocations = [c for c in invoke_calls if c[0] == "claude"]
            grok_invocations = [c for c in invoke_calls if c[0] == "grok"]
            assert len(claude_invocations) == 1  # Strictly 1 Claude call instead of 2!
            assert len(grok_invocations) == 0    # Single-platform home_total skips live Grok!
            assert rec_single.generator_provider == "claude"
            assert rec_single.syntax_valid is True
            assert rec_single.validation_passed is True
    finally:
        for gf in created_files:
            if gf.exists():
                gf.unlink()


def test_discovery_updates_last_screened_at_on_failed_crucible_and_rotates_all_markets(tmp_path: Path, monkeypatch):
    """Verifies failed syntheses update last_screened_at and [:2] batch rotates across all 6 markets without starvation."""
    db_path = tmp_path / "shadow_incubator.sqlite3"
    segments = [
        "NBA|quarter_1|moneyline",
        "NBA|quarter_2|moneyline",
        "NBA|half_1|moneyline",
        "NBA|half_2|moneyline",
        "NFL|quarter_1|moneyline",
        "NFL|half_1|moneyline",
    ]
    for seg in segments:
        _seed_incubator_db(db_path, seg, win_ratio=0.15)

    with sqlite3.connect(str(db_path)) as conn:
        for idx, seg in enumerate(segments):
            lg, sc, fm = seg.split("|")
            conn.execute(
                """
                INSERT INTO demoted_markets (
                    id, segment_key, league, scope, family, sub_family, demoted_at,
                    rolling_roi, rolling_pnl, games, reason, stats, incubation_phase, last_screened_at
                ) VALUES (?, ?, ?, ?, ?, ?, '2026-11-20T00:00:00Z', -0.10, -5.0, 12, 'leaky', '{}', 'research_training', NULL)
                """,
                (f"dm_{idx}", seg, lg, sc, fm, fm),
            )
        conn.commit()

    monkeypatch.setattr("betting_engine.contracts.get_live_active_leagues", lambda data_dir=None: {"NBA", "NFL"})

    engine = AutonomousModelDiscoveryEngine(data_dir=tmp_path, db_path=db_path)
    monkeypatch.setattr(engine.historical_trainer, "train_and_screen_demoted_market", lambda seg: None)

    synthesized_per_cycle = []

    def fake_failing_synth(self_synth, segment_key, domain_problem="", **kwargs):
        synthesized_per_cycle[-1].append(segment_key)
        lg, sc, fm = segment_key.split("|")
        # Record failed paid-LLM attempt into feedback loop just like real failed synthesis
        self_synth.feedback_manager.record_synthesis_attempt(AIFeedbackRecord(
            id=f"fb_fail_{segment_key}_{len(synthesized_per_cycle)}",
            segment_key=segment_key,
            league=lg,
            scope=sc,
            family=fm,
            model_id=f"m_fail_{lg}_{sc}_{len(synthesized_per_cycle)}",
            class_name="FailedCandidate",
            generator_provider="claude",
            source_file_path="",
            crucible_passed=False,
            created_at=datetime.now(timezone.utc).isoformat(),
        ))
        from betting_engine.codex_model_synthesizer import SynthesizedModelRecord
        return SynthesizedModelRecord(
            model_id=f"m_fail_{lg}_{sc}",
            segment_key=segment_key,
            class_name="FailedCandidate",
            source_code="",
            generator_provider="claude",
            rationale="Failed OOS Crucible",
            syntax_valid=True,
            safety_valid=True,
            validation_passed=True,
            validation_errors=["Crucible hurdle failed"],
            crucible_passed=False,
            is_admitted_to_incubator=False,
        )

    with patch.object(CodexModelSynthesizer, "synthesize_and_screen_candidate", fake_failing_synth):
        for _ in range(3):
            synthesized_per_cycle.append([])
            engine.run_discovery_cycle(max_markets=6)

    # Every cycle processed at most 2 markets, and across 3 cycles all 6 distinct markets were visited (0 duplicates!)
    assert all(len(batch) == 2 for batch in synthesized_per_cycle)
    all_visited = [s for batch in synthesized_per_cycle for s in batch]
    assert len(all_visited) == 6
    assert set(all_visited) == set(segments)

    # Every single market has a non-null last_screened_at even though all 6 failed Crucible!
    with sqlite3.connect(str(db_path)) as conn:
        null_cnt = conn.execute("SELECT COUNT(*) FROM demoted_markets WHERE last_screened_at IS NULL").fetchone()[0]
    assert null_cnt == 0


def test_development_runner_single_worker_config_and_learning_guard(tmp_path: Path):
    """Verifies development_runner.json single-slot admission, 24h retry backoff mode, and learning 6h guard."""
    root = Path(__file__).resolve().parents[1]
    runner_cfg = json.loads((root / "config/development_runner.json").read_text(encoding="utf-8"))

    # Preserves ledger max_parallel=6 while bounding actual adaptive workers to 1 (eliminating claude.lock self-collision)
    assert runner_cfg["max_parallel"] == 6
    assert runner_cfg["resource_capacity"]["enabled"] is True
    assert runner_cfg["resource_capacity"]["max_workers"] == 1
    assert parallel_limit(runner_cfg) == 1
    assert parse_resource_config(runner_cfg)["slots"] == 1

    # Null max_task_retry_backoff_seconds activates development.py's 1h..24h (86400s) exponential backoff branch
    assert runner_cfg.get("max_task_retry_backoff_seconds") is None
    assert runner_cfg["cadence_seconds"] >= 14400
    assert runner_cfg["queue_poll_seconds"] >= 300
    assert runner_cfg["engineering_poll_seconds"] >= 3600

    # Verify AutonomousRetryResolver dispatches RCA once and does NOT overwrite backoff on subsequent sweeps
    dev_dir = tmp_path / "data" / "development"
    dev_dir.mkdir(parents=True)
    with sqlite3.connect(str(tmp_path / "data" / "engine.sqlite3")) as c:
        c.execute("""
            CREATE TABLE learning_jobs (
                id TEXT PRIMARY KEY, kind TEXT, league TEXT, status TEXT,
                created_at TEXT, updated_at TEXT, next_attempt TEXT, attempts INTEGER DEFAULT 0, payload TEXT
            )
        """)
    state_path = dev_dir / "state.json"
    state_path.write_text(json.dumps({
        "tasks": {
            "D36": {
                "id": "D36",
                "state": "retry",
                "attempts": 6,
                "last_error": "No implementation change; a report alone is not a completed task",
                "next_attempt_at": datetime.now(timezone.utc).isoformat(),
            }
        }
    }), encoding="utf-8")

    resolver = AutonomousRetryResolver(root=tmp_path)
    cnt1, _ = resolver.resolve_stuck_tasks()
    assert cnt1 == 1

    # Simulate DevelopmentWorker placing D36 into 8-hour backoff after RCA attempt
    future_8h = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
    st_after = json.loads(state_path.read_text(encoding="utf-8"))
    st_after["tasks"]["D36"]["next_attempt_at"] = future_8h
    state_path.write_text(json.dumps(st_after), encoding="utf-8")

    cnt2, _ = resolver.resolve_stuck_tasks()
    assert cnt2 == 0
    st_preserved = json.loads(state_path.read_text(encoding="utf-8"))
    assert st_preserved["tasks"]["D36"]["next_attempt_at"] == future_8h

    # Verify LearningWorker short-circuits urgent_polymarket_model_repair on segment synthesized 2 hours ago (<6h)
    learn_data = tmp_path / "learn_data"
    learn_data.mkdir(parents=True)
    mgr = AIFeedbackLoopManager(db_path=learn_data / "shadow_incubator.sqlite3")
    mgr.record_synthesis_attempt(AIFeedbackRecord(
        id="fb_l_1",
        segment_key="NBA|full_game|spreads",
        league="NBA",
        scope="full_game",
        family="spreads",
        model_id="m_l_1",
        class_name="RecentAttempt",
        generator_provider="claude",
        source_file_path="",
        crucible_passed=False,
        created_at=(datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
    ))
    worker = LearningWorker(Store(tmp_path / "learn_engine.sqlite3"), learn_data)
    with patch.object(CodexModelSynthesizer, "synthesize_and_screen_candidate") as m_synth:
        res = worker.execute({
            "id": "job_poly_1",
            "kind": "urgent_polymarket_model_repair",
            "league": "NBA",
            "payload": json.dumps({"segment_key": "NBA|full_game|spreads"}),
        })
        assert res["status"] == "skipped_recent_synthesis_cooldown"
        assert not m_synth.called


def test_problem_resolver_preserves_exponential_retry_backoff_above_10m(tmp_path: Path):
    """Regression: AutonomousProblemResolver must NOT smash >10m retry backoffs down to 60s."""
    from betting_engine.autonomous_problem_resolver import AutonomousProblemResolver

    dev_dir = tmp_path / "data" / "development"
    (tmp_path / "data" / "logs").mkdir(parents=True)
    dev_dir.mkdir(parents=True)

    future_12h = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()
    state_path = dev_dir / "state.json"
    state_path.write_text(json.dumps({
        "tasks": {
            "D35": {
                "id": "D35",
                "state": "retry",
                "attempts": 4,
                "last_error": "Google Antigravity (agy) must review every received advisory output",
                "next_attempt_at": future_12h,
            }
        }
    }), encoding="utf-8")

    apr = AutonomousProblemResolver(root=tmp_path)
    apr.resolve_task_queue_blockers()

    st = json.loads(state_path.read_text(encoding="utf-8"))
    assert st["tasks"]["D35"]["next_attempt_at"] == future_12h
    assert st["tasks"]["D35"]["attempts"] == 4


def test_cached_hypothesis_neither_triggers_false_cooldown_nor_immortalizes_7d_ttl(tmp_path: Path):
    """Regression: 0-token cached hypothesis reuse must not trigger paid-LLM cooldown or reset 7d expiry."""
    db_path = tmp_path / "shadow_incubator.sqlite3"
    _seed_incubator_db(db_path, "NBA|quarter_1|spreads", win_ratio=0.15)
    mgr = AIFeedbackLoopManager(db_path=db_path)
    synth = CodexModelSynthesizer(data_dir=tmp_path)

    t0 = datetime.now(timezone.utc)
    hyp_day0 = "Early-quarter starter mismatch creates nonlinear point-differential skew before first substitution."
    mgr.record_synthesis_attempt(AIFeedbackRecord(
        id="fb_day0",
        segment_key="NBA|quarter_1|spreads",
        league="NBA",
        scope="quarter_1",
        family="spreads",
        model_id="m_day0",
        class_name="Day0FailedModel",
        generator_provider="claude",
        source_file_path="",
        claude_hypothesis=hyp_day0,
        crucible_passed=False,
        created_at=(t0 - timedelta(days=3)).isoformat(),
    ))

    # Trip all external LLM circuit breakers so 0 paid tokens can be spent on Day 3
    synth._record_provider_cli_outcome("codex", "cli_error", returncode=1)
    synth._record_provider_cli_outcome("claude", "cli_error", returncode=1)
    synth._record_provider_cli_outcome("grok", "cli_error", returncode=1)
    synth._record_provider_cli_outcome("agy", "cli_error", returncode=1)

    rec_zero_tok = synth.synthesize_and_screen_candidate("NBA|quarter_1|spreads", domain_problem="Q1 spread leak")
    assert rec_zero_tok.generator_provider in ("algorithmic_codex_engine", "evolutionary_crossover_engine")

    # 1. Because 0 paid LLM tokens were spent, segment MUST NOT be falsely placed on paid-LLM cooldown!
    assert synth._is_segment_llm_on_cooldown("NBA|quarter_1|spreads") is False

    # 2. Cached hypothesis from t0 - 3d is still valid today, and MUST expire cleanly at t0 + 5d (8 days after Day 0)!
    hyp_now, _, _ = synth._get_cached_domain_notes("NBA|quarter_1|spreads", now=t0)
    assert hyp_now == hyp_day0
    hyp_day8, _, _ = synth._get_cached_domain_notes("NBA|quarter_1|spreads", now=t0 + timedelta(days=5))
    assert hyp_day8 is None


def test_zero_wager_dual_markets_do_not_starve_data_backed_single_or_dual_markets(tmp_path: Path, monkeypatch):
    """Regression: <5-wager dual markets must have last_screened_at stamped and yield [:2] slots to >=5-wager markets."""
    db_path = tmp_path / "shadow_incubator.sqlite3"
    # Seed >=5 settled wagers ONLY for data-backed markets (0 wagers for NCAAF half_1/quarter_4 three_way!)
    _seed_incubator_db(db_path, "NBA|full_game|home_total", win_ratio=0.15)  # Single-platform, 20 wagers
    _seed_incubator_db(db_path, "NFL|full_game|spreads", win_ratio=0.15)     # Dual-platform, 20 wagers

    with sqlite3.connect(str(db_path)) as conn:
        zero_wager_duals = [
            ("dm_zw_1", "NCAAF|half_1|three_way", "NCAAF", "half_1", "three_way"),
            ("dm_zw_2", "NCAAF|quarter_4|three_way", "NCAAF", "quarter_4", "three_way"),
            ("dm_zw_3", "NCAAM|full_game|three_way", "NCAAM", "full_game", "three_way"),
        ]
        for did, seg, lg, sc, fm in zero_wager_duals:
            conn.execute(
                """
                INSERT INTO demoted_markets (
                    id, segment_key, league, scope, family, sub_family, demoted_at,
                    rolling_roi, rolling_pnl, games, reason, stats, incubation_phase, last_screened_at
                ) VALUES (?, ?, ?, ?, ?, ?, '2026-11-20T00:00:00Z', -0.12, -6.0, 10, 'leaky', '{}', 'research_training', NULL)
                """,
                (did, seg, lg, sc, fm, fm),
            )
        conn.execute(
            """
            INSERT INTO demoted_markets (
                id, segment_key, league, scope, family, sub_family, demoted_at,
                rolling_roi, rolling_pnl, games, reason, stats, incubation_phase, last_screened_at
            ) VALUES ('dm_ok_dual', 'NFL|full_game|spreads', 'NFL', 'full_game', 'spreads', 'spreads', '2026-11-20T00:00:00Z', -0.09, -4.0, 12, 'leaky', '{}', 'research_training', NULL)
            """
        )
        conn.execute(
            """
            INSERT INTO demoted_markets (
                id, segment_key, league, scope, family, sub_family, demoted_at,
                rolling_roi, rolling_pnl, games, reason, stats, incubation_phase, last_screened_at
            ) VALUES ('dm_ok_single', 'NBA|full_game|home_total', 'NBA', 'full_game', 'home_total', 'home_total', '2026-11-20T00:00:00Z', -0.09, -4.0, 12, 'leaky', '{}', 'research_training', NULL)
            """
        )
        conn.commit()

    monkeypatch.setattr(
        "betting_engine.contracts.get_live_active_leagues",
        lambda data_dir=None: {"NBA", "NFL", "NCAAF", "NCAAM"},
    )
    engine = AutonomousModelDiscoveryEngine(data_dir=tmp_path, db_path=db_path)
    monkeypatch.setattr(engine.historical_trainer, "train_and_screen_demoted_market", lambda seg: None)

    synthesized = []

    def fake_synth(self_synth, segment_key, domain_problem="", **kwargs):
        synthesized.append(segment_key)
        from betting_engine.codex_model_synthesizer import SynthesizedModelRecord
        return SynthesizedModelRecord(
            model_id="m_fail",
            segment_key=segment_key,
            class_name="FailedCandidate",
            source_code="",
            generator_provider="claude",
            rationale="Failed",
            syntax_valid=True,
            safety_valid=True,
            validation_passed=True,
            validation_errors=["Failed"],
            crucible_passed=False,
            is_admitted_to_incubator=False,
        )

    with patch.object(CodexModelSynthesizer, "synthesize_and_screen_candidate", fake_synth):
        engine.run_discovery_cycle(max_markets=10)

    # Both data-backed markets (dual NFL first, then single-platform NBA) were synthesized in 1 cycle; 0 slots wasted on 0-wager NCAA!
    assert synthesized == ["NFL|full_game|spreads", "NBA|full_game|home_total"]
    with sqlite3.connect(str(db_path)) as conn:
        null_cnt = conn.execute("SELECT COUNT(*) FROM demoted_markets WHERE last_screened_at IS NULL").fetchone()[0]
    assert null_cnt == 0


def test_shared_circuit_breaker_blocks_quant_council_and_daily_council_when_open(tmp_path: Path, monkeypatch):
    """Regression: Tripping provider circuit breaker in synthesizer blocks council invoke() calls too."""
    from betting_engine import quant_council, daily_quant_council
    from betting_engine.codex_model_synthesizer import record_provider_cli_outcome, is_provider_circuit_open

    monkeypatch.setattr(quant_council, "DATA", tmp_path)
    monkeypatch.setattr(daily_quant_council, "DATA", tmp_path)

    record_provider_cli_outcome("codex", "quota_exhausted", returncode=1, data_dir=tmp_path, enforce_in_pytest=True)
    assert is_provider_circuit_open("codex", data_dir=tmp_path, enforce_in_pytest=True) is True

    policy = {"providers": {"codex": {"enabled": True, "model": "gpt-6-astra"}}}
    monkeypatch.setattr("betting_engine.codex_model_synthesizer.is_provider_circuit_open",
                        lambda prov, data_dir=tmp_path, **kw: is_provider_circuit_open(prov, data_dir=tmp_path, enforce_in_pytest=True))

    with patch.object(quant_council, "invoke") as m_qc_inv, \
         patch.object(daily_quant_council, "invoke") as m_dqc_inv:
        assert quant_council._query_council_member("codex", "quant_remedy", {"id": "b1"}, policy) is None
        assert daily_quant_council._query_daily_member("codex", "quant_remedy", {"id": "b2"}, policy) is None
        assert not m_qc_inv.called
        assert not m_dqc_inv.called

