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



def test_rsi_ingests_rotated_gz_swallowed_stages_and_shadow_capture(tmp_path):
    from datetime import datetime, timezone
    from betting_engine.autonomous_rsi_engine import (
        AutonomousRSIEngine,
        build_open_ended_discovery_prompt,
    )

    logs_dir = tmp_path / "data" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    now_iso = datetime.now(timezone.utc).isoformat()

    # Write rotated .1.gz backup with swallowed_exception, failed stage_trace, and correlated ERROR
    gz_records = [
        {
            "timestamp": now_iso,
            "level": "DEBUG",
            "component": "storage",
            "module": "storage",
            "event_type": "swallowed_exception",
            "trace_id": "tr_rsi_1",
            "cycle_id": "eng_rsi_1",
            "quant_data": {
                "context": "read_optional_meta",
                "exception_type": "KeyError",
                "exception_message": "'foo'",
            },
        },
        {
            "timestamp": now_iso,
            "level": "WARNING",
            "component": "learning",
            "module": "learning",
            "event_type": "stage_trace",
            "trace_id": "tr_rsi_2",
            "job_id": "job_99",
            "quant_data": {"stage": "segment_retrain", "status": "failed", "duration_ms": 1200.0},
        },
        {
            "timestamp": now_iso,
            "level": "ERROR",
            "module": "markets",
            "func": "fetch_markets",
            "lineno": 123,
            "message": "Simulated runtime error",
            "trace_id": "tr_rsi_3",
            "cycle_id": "eng_rsi_3",
        },
    ]
    with gzip.open(logs_dir / "verbose_debug.jsonl.1.gz", "wb") as gz_f:
        gz_f.write(("\n".join(json.dumps(r) for r in gz_records) + "\n").encode("utf-8"))
    # Empty active file simulates immediate post-rotation state
    (logs_dir / "verbose_debug.jsonl").write_text("", encoding="utf-8")

    # Write shadow_capture.json with attention_required and 12 rejections
    (tmp_path / "data" / "shadow_capture.json").write_text(
        json.dumps(
            {
                "checked_at": now_iso,
                "state": "attention_required",
                "accepted": 5,
                "duplicates": 0,
                "rejected": 12,
                "trials": [
                    {
                        "trial_id": "t1",
                        "rejected": [{"tip_id": f"id_{i}", "reason": "unsupported_contract_title"} for i in range(12)],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    rsi = AutonomousRSIEngine(root=tmp_path)
    report, findings = rsi._scan_pillar1_errors({}, datetime.now(timezone.utc), allow_http_fallback=False)

    assert len(report["swallowed_exception_clusters"]) == 1
    assert report["swallowed_exception_clusters"][0]["trace_id"] == "tr_rsi_1"
    assert len(report["failed_or_slow_stages"]) == 1
    assert report["failed_or_slow_stages"][0]["job_id"] == "job_99"
    assert any(tb.get("trace_id") == "tr_rsi_3" for tb in report["log_tracebacks"])
    assert report["shadow_capture_summary"]["rejected"] == 12
    assert any(f.get("code") == "shadow_capture_contract_rejections" for f in findings)

    holistic = rsi._build_holistic_telemetry_snapshot({}, {"pillars": {"errors": report}, "actionable_findings": findings})
    assert holistic["swallowed_exception_clusters"]
    assert holistic["failed_or_slow_stages"]
    assert holistic["shadow_capture_summary"]["rejected"] == 12
    # Must pass zero-anchoring check cleanly
    prompt = build_open_ended_discovery_prompt(holistic, [])
    assert "swallowed_exception_clusters" in prompt
    assert "shadow_capture_summary" in prompt



def test_rsi_detects_tier1_core_market_synthesis_starvation(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from betting_engine.autonomous_rsi_engine import (
        AutonomousRSIEngine,
        build_open_ended_discovery_prompt,
    )

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    now_dt = datetime.now(timezone.utc)
    old_iso = (now_dt - timedelta(hours=72)).isoformat()
    recent_iso = (now_dt - timedelta(hours=2)).isoformat()

    with sqlite3.connect(data_dir / "shadow_incubator.sqlite3") as ic:
        ic.execute(
            """
            CREATE TABLE demoted_markets (
                id TEXT PRIMARY KEY, segment_key TEXT, league TEXT, scope TEXT,
                family TEXT, sub_family TEXT, incubation_phase TEXT, demoted_at TEXT
            )
            """
        )
        ic.execute(
            "INSERT INTO demoted_markets VALUES ('d1', 'NHL|full_game|moneyline', 'NHL', 'full_game', 'moneyline', 'moneyline', 'research_training', ?)",
            (old_iso,),
        )
        ic.execute(
            "INSERT INTO demoted_markets VALUES ('d2', 'UCL|full_game|moneyline', 'UCL', 'full_game', 'moneyline', 'moneyline', 'research_training', ?)",
            (old_iso,),
        )

    with sqlite3.connect(data_dir / "engine.sqlite3") as ec:
        ec.execute(
            """
            CREATE TABLE learning_jobs (
                id TEXT PRIMARY KEY, kind TEXT, league TEXT, status TEXT,
                created_at TEXT, updated_at TEXT, next_attempt TEXT, attempts INTEGER, payload TEXT
            )
            """
        )
        # NHL moneyline HAS a recent synthesis job; UCL moneyline has NONE -> UCL must be flagged, NHL must NOT.
        ec.execute(
            "INSERT INTO learning_jobs VALUES ('j1', 'priority_model_synthesis', 'NHL', 'queued', ?, ?, ?, 0, ?)",
            (recent_iso, recent_iso, recent_iso, json.dumps({"segment_key": "NHL|full_game|moneyline", "sub_family": "moneyline"})),
        )

    pub = {"status": {"league_games": {"NHL": 10, "UCL": 8}}}
    rsi = AutonomousRSIEngine(root=tmp_path)
    report, findings = rsi._scan_pillar2_holes(pub, now_dt)

    starved = report.get("tier1_starved_core_markets") or []
    assert len(starved) == 1
    assert starved[0]["league"] == "UCL"
    assert starved[0]["market"] == "moneyline"
    assert any(f.get("code") == "tier1_core_market_synthesis_starvation" for f in findings)

    holistic = rsi._build_holistic_telemetry_snapshot(pub, {"pillars": {"holes": report}, "actionable_findings": findings})
    assert len(holistic["tier1_starved_core_markets"]) == 1
    prompt = build_open_ended_discovery_prompt(holistic, [])
    assert "tier1_starved_core_markets" in prompt



def test_rsi_detects_learning_jobs_queue_flood(tmp_path):
    import sqlite3
    from datetime import datetime, timezone
    from betting_engine.autonomous_rsi_engine import AutonomousRSIEngine

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    with sqlite3.connect(data_dir / "engine.sqlite3") as ec:
        ec.execute(
            """
            CREATE TABLE learning_jobs (
                id TEXT PRIMARY KEY, kind TEXT, league TEXT, status TEXT,
                created_at TEXT, updated_at TEXT, next_attempt TEXT, attempts INTEGER, payload TEXT
            )
            """
        )
        ec.executemany(
            "INSERT INTO learning_jobs VALUES (?, 'priority_model_synthesis', 'NBA', 'queued', ?, ?, ?, 0, '{}')",
            [(f"j_{i}", now_iso, now_iso, now_iso) for i in range(120)],
        )

    rsi = AutonomousRSIEngine(root=tmp_path)
    report, _, findings = rsi._scan_pillar3_congestions({}, [], now_dt, execute_remediations=False)
    assert report["queued_by_kind"]["priority_model_synthesis"] == 120
    assert any(f.get("code") == "learning_jobs_queue_flood:priority_model_synthesis" for f in findings)



def test_rsi_emergency_intraday_wake_and_auto_queue_trim_remediation(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from betting_engine.autonomous_rsi_engine import AutonomousRSIEngine, BUDAPEST_TZ

    data_dir = tmp_path / "data"
    rsi_dir = data_dir / "rsi"
    rsi_dir.mkdir(parents=True, exist_ok=True)
    now_dt = datetime.now(timezone.utc)
    today_bp = now_dt.astimezone(BUDAPEST_TZ).strftime("%Y-%m-%d")

    # Simulate daily RSI already completed 3 hours ago today
    (rsi_dir / "daily_rsi_status.json").write_text(
        json.dumps(
            {
                "state": "completed",
                "last_completed_budapest_date": today_bp,
                "last_run_at": (now_dt - timedelta(hours=3)).isoformat(),
            }
        ),
        encoding="utf-8",
    )

    with sqlite3.connect(data_dir / "engine.sqlite3") as ec:
        ec.execute(
            """
            CREATE TABLE learning_jobs (
                id TEXT PRIMARY KEY, kind TEXT, league TEXT, status TEXT,
                created_at TEXT, updated_at TEXT, next_attempt TEXT, attempts INTEGER,
                payload TEXT, result TEXT
            )
            """
        )
        now_iso = now_dt.isoformat()
        ec.executemany(
            "INSERT INTO learning_jobs VALUES (?, 'priority_model_synthesis', ?, 'queued', ?, ?, ?, 0, '{}', NULL)",
            [(f"q_{i}", ("NBA", "NHL", "NFL", "UCL", "NCAAM", "WTA")[i % 6], now_iso, now_iso, now_iso) for i in range(130)],
        )

    rsi = AutonomousRSIEngine(root=tmp_path)
    # Must wake intraday despite today's 04:15 run already being completed!
    assert rsi.is_due_today(now=now_dt) is True

    # Execute Pillar 3 remediation -> must automatically trim surplus queue down to <=15 and still emit finding
    report, rems, findings = rsi._scan_pillar3_congestions({}, [], now_dt, execute_remediations=True)
    assert any(r.get("action") == "trim_flooded_learning_queue" for r in rems)
    assert any(f.get("code") == "learning_jobs_queue_flood:priority_model_synthesis" for f in findings)

    with sqlite3.connect(data_dir / "engine.sqlite3") as ec:
        remaining_q = ec.execute(
            "SELECT COUNT(*) FROM learning_jobs WHERE kind='priority_model_synthesis' AND status='queued'"
        ).fetchone()[0]
    assert remaining_q <= 15
