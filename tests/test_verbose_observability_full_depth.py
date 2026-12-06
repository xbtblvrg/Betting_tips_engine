"""Anti-tautological verification suite for full-depth verbose debug observability."""
import ast
import gzip
import json
from pathlib import Path
import time

from betting_engine.verbose_logger import (
    JsonlLogHandler,
    QuantVerboseLogger,
    current_trace_context,
    trace_scope,
)


def test_trace_scope_correlates_full_quant_pipeline(tmp_path):
    vlogger = QuantVerboseLogger(data_dir=tmp_path)
    try:
        with trace_scope(trace_id="tr_e2e_001", cycle_id="eng_abc123", job_id="job_42", stage="refresh"):
            ctx = current_trace_context()
            assert ctx["trace_id"] == "tr_e2e_001"
            assert ctx["cycle_id"] == "eng_abc123"
            assert ctx["job_id"] == "job_42"

            vlogger.trace_stage("engine", "refresh_cycle", status="started", metrics={"leagues": 12})
            vlogger.trace_model_calc(
                league="NBA",
                scope="full_game",
                market="spreads",
                fixture_id="fix_99",
                inputs={"raw_p": 0.56},
                outputs={"home_p": 0.572, "margin": 4.2},
                model_name="nba_v4",
            )
            vlogger.trace_sizing(
                candidate_id="cand_99",
                raw_kelly=0.025,
                bounded_stake=3.50,
                scaling_factors={"uncertainty": 0.85},
                applied_clamps=["max_bet_8"],
            )
            vlogger.trace_decision(
                candidate_id="cand_99",
                fixture="BOS @ LAL",
                market="spreads",
                prob=0.572,
                odds=1.95,
                ev=0.1154,
                kelly_fraction=0.025,
                final_stake=3.50,
                accepted=True,
            )
            vlogger.trace_crucible(
                segment="NBA:full_game:spreads",
                model_name="nba_v4",
                phase="walk_forward",
                metric="roi_delta_pct",
                value=4.8,
                threshold=0.2,
                passed=True,
                sample_size=60,
            )
            vlogger.trace_settlement(
                source="shadow_incubator",
                wager_id="w_99",
                league="NBA",
                market="spreads",
                score="112-104",
                outcome="won",
                pnl=3.325,
            )

        # Outside trace_scope, context must reset cleanly
        assert current_trace_context() == {}

        lines = (tmp_path / "logs" / "verbose_debug.jsonl").read_text(encoding="utf-8").splitlines()
        records = [json.loads(ln) for ln in lines if ln.strip()]
        event_types = [r.get("event_type") for r in records]
        for expected in (
            "stage_trace",
            "model_calculation",
            "stake_calculation",
            "candidate_evaluation",
            "rule_evaluation",
            "wager_settlement",
        ):
            assert expected in event_types, f"Missing {expected} in {event_types}"
        for rec in records:
            assert rec.get("trace_id") == "tr_e2e_001"
            assert rec.get("cycle_id") == "eng_abc123"
            assert rec.get("job_id") == "job_42"
            assert isinstance(rec.get("quant_data"), dict) and rec["quant_data"]
    finally:
        vlogger.close()


def test_jsonl_handler_flock_gzip_rotation_preserves_valid_json(tmp_path):
    log_path = tmp_path / "logs" / "verbose_debug.jsonl"
    handler = JsonlLogHandler(log_path, max_bytes=4096, backup_count=4, compress_backups=True)
    import logging

    logger = logging.getLogger("test.rotation.check")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.addHandler(handler)
    try:
        for i in range(250):
            logger.debug("rotation test payload %d %s", i, "x" * 64)
    finally:
        logger.removeHandler(handler)
        handler.close()

    gz_files = sorted((tmp_path / "logs").glob("verbose_debug.jsonl.*.gz"))
    assert len(gz_files) == 4
    total_valid = 0
    seen_last = False
    for gz in gz_files:
        raw = gzip.decompress(gz.read_bytes()).decode("utf-8")
        for ln in raw.splitlines():
            obj = json.loads(ln)
            assert obj["level"] == "DEBUG"
            total_valid += 1
    if log_path.exists():
        for ln in log_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                obj = json.loads(ln)
                assert obj["level"] == "DEBUG"
                if "rotation test payload 249 " in obj.get("message", ""):
                    seen_last = True
                total_valid += 1
    assert 40 <= total_valid <= 80
    assert seen_last is True


def test_swallowed_exception_logged_at_debug_without_triggering_self_healing(tmp_path):
    vlogger = QuantVerboseLogger(data_dir=tmp_path)
    try:
        err = ValueError("optional field absent")
        vlogger.trace_swallowed_exception("storage", "unit_test_ctx", err, cooldown_seconds=60.0)
        # Second identical call within cooldown should be rate-limited
        vlogger.trace_swallowed_exception("storage", "unit_test_ctx", err, cooldown_seconds=60.0)

        lines = (tmp_path / "logs" / "verbose_debug.jsonl").read_text(encoding="utf-8").splitlines()
        swallowed = [json.loads(ln) for ln in lines if "swallowed_exception" in ln]
        assert len(swallowed) == 1
        assert swallowed[0]["level"] == "DEBUG"
        assert swallowed[0]["quant_data"]["exception_type"] == "ValueError"
        # Must NEVER enqueue a P0 self-healing trigger
        triggers_path = tmp_path / "logs" / "self_healing_triggers.jsonl"
        assert not triggers_path.exists()
    finally:
        vlogger.close()


def test_hardened_critical_modules_have_zero_silent_except_swallows():
    hardened = [
        "src/betting_engine/shadow_market_incubator.py",
        "src/betting_engine/autonomous_rsi_engine.py",
        "src/betting_engine/storage.py",
        "src/betting_engine/learning.py",
        "src/betting_engine/codex_model_synthesizer.py",
        "src/betting_engine/tournament_engine.py",
        "src/betting_engine/release_coordinator.py",
        "src/betting_engine/unified_market_universe.py",
    ]
    root = Path(__file__).resolve().parents[1]
    offenders = []
    for rel in hardened:
        tree = ast.parse((root / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                if len(node.body) == 1 and isinstance(node.body[0], (ast.Pass, ast.Continue)):
                    offenders.append(f"{rel}:L{node.lineno}")
    assert offenders == [], f"Found silent except swallows: {offenders}"


def test_structured_logging_throughput_overhead_is_bounded(tmp_path):
    vlogger = QuantVerboseLogger(data_dir=tmp_path)
    try:
        t0 = time.monotonic()
        with trace_scope(trace_id="perf_001", cycle_id="eng_perf"):
            for i in range(500):
                vlogger.trace_sizing(
                    candidate_id=f"c_{i}",
                    raw_kelly=0.02,
                    bounded_stake=2.50,
                    scaling_factors={"vol": 0.9},
                    applied_clamps=[],
                )
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5, f"500 structured sizing logs took too long: {elapsed:.3f}s"
    finally:
        vlogger.close()
