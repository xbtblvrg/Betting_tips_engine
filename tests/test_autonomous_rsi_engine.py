"""Anti-tautological unit & integration tests for AutonomousRSIEngine and RSI endpoints."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import pytest

from betting_engine.autonomous_rsi_engine import (
    BUDAPEST_TZ,
    AutonomousRSIEngine,
    build_first_principles_rsi_prompt,
    get_rsi_status_readonly,
    verify_zero_prompt_anchoring,
)
from betting_engine.development import task_due
from betting_engine.domain import Game
from betting_engine.io_utils import atomic_json
from betting_engine.markets import Polymarket, StakeSportsbook, team_matches
from betting_engine.presentation import stake_market
from betting_engine.stake_api import BASE, TOURNAMENTS, TOURNAMENT_ALIASES, tournaments


def _write_minimal_test_repo(root: Path) -> Path:
    """Creates an isolated miniature repository layout with root, accepted, and workspace mirrors."""
    for base in (root, root / "data/development/accepted", root / "data/development/workspace"):
        pkg = base / "src/betting_engine"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "sample_calc.py").write_text(
            "def compute_edge(prob: float, odds: float) -> float:\n"
            "    return prob * odds - 2.0\n",
            encoding="utf-8",
        )
    tests_dir = root / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "test_sample_calc.py").write_text(
        "import pytest\n"
        "from betting_engine.sample_calc import compute_edge\n\n"
        "def test_expected_value_axiom():\n"
        "    assert compute_edge(0.55, 2.0) == pytest.approx(0.10)\n",
        encoding="utf-8",
    )
    # Create pinned placeholder on root so boundary protection tests verify exact byte preservation
    (root / "src/betting_engine/domain.py").write_text("# pinned domain stub\n", encoding="utf-8")
    return root


def test_verify_zero_prompt_anchoring_rejects_buzzwords_and_exemplars():
    bad_prompts = [
        "Try fitting a Negative Binomial distribution to team scores.",
        "Model joint marginals via a Copula formulation.",
        "Apply Bayesian shrinkage to low-sample rates.",
        "Estimate goal arrivals with Renewal Hazards.",
        "Calibrate soccer totals using Dixon-Coles low-score adjustments.",
        "Compute goal differences with a Skellam pmf.",
        "Használj eloszlást (pl. Poisson) a becsléshez.",
        "Consider an alternative dispersion family, e.g. overdispersed count process.",
        "Adjust the threshold, i.e. clamp values above 3.0.",
        "Use a parametric family such as Gamma mixtures.",
        "For example, shift the intercept by 0.5.",
        "Choose one of the following candidate templates.",
    ]
    for bad in bad_prompts:
        ok, violations = verify_zero_prompt_anchoring(bad)
        assert not ok, f"Expected prompt to be rejected: {bad}"
        assert len(violations) >= 1

    ok_empty, v_empty = verify_zero_prompt_anchoring("   ")
    assert not ok_empty and v_empty == ["empty_or_non_string_prompt"]

    finding = {
        "pillar": "holes",
        "code": "unexpected_zero_candidates:NCAAW",
        "upcoming_games_72h": 152,
        "evaluated_candidates": 0,
    }
    windows = [
        {
            "path": "src/betting_engine/sample_calc.py",
            "start_line": 1,
            "end_line": 2,
            "content": "def compute_edge(prob: float, odds: float) -> float:\n    return prob * odds - 1.0\n",
        }
    ]
    clean_prompt = build_first_principles_rsi_prompt(finding, windows)
    ok_clean, v_clean = verify_zero_prompt_anchoring(clean_prompt)
    assert ok_clean is True and v_clean == []
    assert "unexpected_zero_candidates:NCAAW" in clean_prompt
    assert "stake_bounds_usd" in clean_prompt


def test_is_due_today_budapest_idempotency_and_lock_safety(tmp_path):
    engine = AutonomousRSIEngine(tmp_path, target_hour_bp=4, target_minute_bp=15)

    # 03:30 Budapest time -> before 04:15 target hour
    t_early = datetime(2026, 12, 2, 3, 30, tzinfo=BUDAPEST_TZ).astimezone(timezone.utc)
    assert engine.is_due_today(now=t_early) is False
    res_early = engine.run_daily_cycle(force=False, now=t_early)
    assert res_early["state"] == "skipped_not_due"
    assert not engine.status_path.exists()

    # 04:15 Budapest time -> due!
    t_due = datetime(2026, 12, 2, 4, 15, tzinfo=BUDAPEST_TZ).astimezone(timezone.utc)
    assert engine.is_due_today(now=t_due) is True
    res_first = engine.run_daily_cycle(force=False, now=t_due)
    assert res_first["state"] == "completed"
    assert res_first["last_completed_budapest_date"] == "2026-12-02"

    # Later on the SAME Budapest calendar day (23:45 Budapest = 22:45 UTC) -> NOT due!
    t_same_day_late = datetime(2026, 12, 2, 23, 45, tzinfo=BUDAPEST_TZ).astimezone(timezone.utc)
    assert engine.is_due_today(now=t_same_day_late) is False
    res_second = engine.run_daily_cycle(force=False, now=t_same_day_late)
    assert res_second["state"] == "skipped_not_due"

    # Next Budapest day before 04:15 -> still waiting for target hour
    t_next_early = datetime(2026, 12, 3, 4, 10, tzinfo=BUDAPEST_TZ).astimezone(timezone.utc)
    assert engine.is_due_today(now=t_next_early) is False

    # Next Budapest day at 04:20 -> due again!
    t_next_due = datetime(2026, 12, 3, 4, 20, tzinfo=BUDAPEST_TZ).astimezone(timezone.utc)
    assert engine.is_due_today(now=t_next_due) is True
    res_next = engine.run_daily_cycle(force=False, now=t_next_due)
    assert res_next["state"] == "completed"
    assert res_next["last_completed_budapest_date"] == "2026-12-03"

    journal_lines = engine.journal_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(journal_lines) == 2

    # Non-blocking flock collision test
    with engine.lock_path.open("a+") as held_lock:
        fcntl.flock(held_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            assert engine.is_locked() is True
            busy_res = engine.run_daily_cycle(force=True, now=t_next_due)
            assert busy_res["state"] == "busy" and busy_res["busy"] is True
        finally:
            fcntl.flock(held_lock.fileno(), fcntl.LOCK_UN)
    assert engine.is_locked() is False


def test_four_pillar_sweep_and_deterministic_remediations(tmp_path, request):
    now_dt = datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc)
    data_dir = tmp_path / "data"
    logs_dir = data_dir / "logs"
    dev_dir = data_dir / "development"
    logs_dir.mkdir(parents=True)
    dev_dir.mkdir(parents=True)

    # 1. Pillar 1: log traceback followed by trailing normal log lines + verbose_debug.jsonl ERROR
    (logs_dir / "worker.log").write_text(
        "INFO starting cycle\n"
        "Traceback (most recent call last):\n"
        '  File "src/betting_engine/worker.py", line 42, in run\n'
        "    raise ZeroDivisionError('division by zero in worker')\n"
        "ZeroDivisionError: division by zero in worker\n"
        "=== Sync to GitHub completed successfully! ===\n",
        encoding="utf-8",
    )
    (logs_dir / "verbose_debug.jsonl").write_text(
        json.dumps({
            "timestamp": (now_dt - timedelta(minutes=15)).isoformat(),
            "level": "ERROR",
            "module": "markets",
            "func": "discover",
            "lineno": 812,
            "message": "Unexpected schema mismatch",
        }) + "\n",
        encoding="utf-8",
    )

    # 2. Pillar 1, 2, 3, 4: engine.sqlite3 with stale publication, holes, learning_jobs, overdue bet
    eng_db = data_dir / "engine.sqlite3"
    with sqlite3.connect(str(eng_db)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE publications (id INTEGER PRIMARY KEY, created_at TEXT, payload TEXT)")
        conn.execute("CREATE TABLE learning_jobs (id INTEGER PRIMARY KEY, kind TEXT, status TEXT, last_error TEXT, updated_at TEXT)")
        conn.execute("CREATE TABLE bets (id INTEGER PRIMARY KEY, status TEXT, payload TEXT)")
        conn.execute("CREATE TABLE system_decisions (id INTEGER PRIMARY KEY, status TEXT, payload TEXT)")

        pub_payload = {
            "generated_at": (now_dt - timedelta(seconds=650)).isoformat(),  # > 300s stale!
            "evaluated_candidates": [
                {"id": "nba-1", "league": "NBA", "market": "moneyline"},
            ],
            "opportunity_inventory": {
                "schedule_counts": {"NBA": 5, "LALIGA": 3, "NCAAW": 0, "NHL": 4},
                "issues": [],
            },
            "status": {
                "league_games": {"NBA": 5, "LALIGA": 3, "NCAAW": 152, "NHL": 4},
                "league_coverage": {
                    "NBA": {"games": 5, "markets": 20, "model_available": True},
                    "LALIGA": {"games": 3, "markets": 0, "model_available": True},
                    "NCAAW": {"games": 152, "markets": 0, "model_available": True},
                    "NHL": {"games": 4, "markets": 12, "model_available": True},
                },
                "errors": [{"game": "NHL:1", "error": "singular matrix"}],
                "model_load_errors": {"WNBA": "missing artifact"},
                "operations": {
                    "daily_progress": {"date": "2026-12-02", "issued": 36, "target": 100, "shortfall": 64}
                },
                "governance": {
                    "guard": {
                        "checked": 10,
                        "passed": 8,
                        "rejected": 2,
                        "failures": [
                            {"tip_id": "t1", "game_id": "EPL:1", "passed": False, "errors": ["model_pick_website_route_unconfirmed"]},
                            {"tip_id": "t2", "game_id": "EPL:1", "passed": False, "errors": ["model_pick_website_route_unconfirmed"]},
                        ],
                    }
                },
            },
        }
        conn.execute(
            "INSERT INTO publications (created_at, payload) VALUES (?, ?)",
            (pub_payload["generated_at"], json.dumps(pub_payload)),
        )
        conn.execute(
            "INSERT INTO learning_jobs (kind, status, last_error, updated_at) VALUES (?, ?, ?, ?)",
            ("retrain", "retry", "ValueError: NaN calibration bin", now_dt.isoformat()),
        )
        conn.execute(
            "INSERT INTO learning_jobs (kind, status, last_error, updated_at) VALUES (?, ?, ?, ?)",
            ("retrain", "retry", "capacity_busy: transient lock", now_dt.isoformat()),
        )
        conn.execute(
            "INSERT INTO learning_jobs (kind, status, last_error, updated_at) VALUES (?, ?, ?, ?)",
            ("player_prop_audit", "superseded", "RuntimeError: Source generation changed before execution", now_dt.isoformat()),
        )
        conn.execute(
            "INSERT INTO bets (status, payload) VALUES ('open', ?)",
            (json.dumps({"game_id": "NBA:old", "start": (now_dt - timedelta(hours=8)).isoformat()}),),
        )
        conn.commit()

    # Inflate shadow_evidence.sqlite3-wal > 32 MiB using real WAL frames with autocheckpoint disabled
    ev_db = data_dir / "shadow_evidence.sqlite3"
    ev_holder = sqlite3.connect(str(ev_db))
    request.addfinalizer(ev_holder.close)
    ev_holder.execute("PRAGMA journal_mode=WAL")
    ev_holder.execute("PRAGMA wal_autocheckpoint=0")
    ev_holder.execute("CREATE TABLE t (x BLOB)")
    chunk = b"A" * (4 * 1024 * 1024)
    for _ in range(9):  # 36 MiB in real SQLite WAL frames
        ev_holder.execute("INSERT INTO t (x) VALUES (?)", (chunk,))
    ev_holder.commit()

    # 3. Pillar 2: shadow_incubator.sqlite3 initialized via REAL production _init_db schema!
    from betting_engine.shadow_market_incubator import _init_db

    inc_db = data_dir / "shadow_incubator.sqlite3"
    _init_db(inc_db)
    with sqlite3.connect(str(inc_db)) as conn:
        conn.execute(
            "INSERT INTO demoted_markets (segment_key, league, scope, family, sub_family, demoted_at, rolling_roi, rolling_pnl, games, reason, stats, incubation_phase, incubated_model_id) "
            "VALUES ('NBA|quarter_1|totals', 'NBA', 'quarter_1', 'totals', 'totals', ?, -0.05, -2.0, 10, 'wobble', '{}', 'incubating_with_new_model', 'nba_cand_q1')",
            (now_dt.isoformat(),),
        )
        for i in range(30):
            pnl_val = 0.90 if i < 20 else -1.0  # 20*0.90 - 10*1.0 = +8.0 over 30 -> +26.7% ROI
            conn.execute(
                "INSERT INTO incubated_wagers ("
                "id, fixture_id, game_id, league, scope, family, sub_family, raw_market_name, selection, side, line, odds, "
                "model_prob, push_prob, market_prob, ev, dynamic_sample_power_req, captured_at, status, settled_at, result, "
                "pnl, brier_model, brier_market, metadata, cohort, model_id"
                ") VALUES (?, ?, ?, 'NBA', 'quarter_1', 'totals', 'totals', '1st Quarter - Total', 'Over 55.5', 'over', 55.5, 1.90, "
                "0.58, 0.0, 0.526, 0.102, 25, ?, 'settled', ?, ?, ?, 0.21, 0.24, '{}', 'tournament_challenger', 'nba_cand_q1')",
                (
                    f"iw-{i}",
                    f"fx-{i}",
                    f"NBA:g{i}",
                    now_dt.isoformat(),
                    now_dt.isoformat(),
                    "won" if i < 20 else "lost",
                    pnl_val,
                ),
            )
        conn.commit()

    # 4. Pillar 4: development/state.json with spinning task (attempts=4) + fresh task (attempts=1)
    state_path = dev_dir / "state.json"
    initial_dev_state = {
        "tasks": {
            "D_SPIN": {
                "state": "retry",
                "attempts": 4,
                "run_id": "20261202T050000-D_SPIN",
                "next_attempt_at": (now_dt - timedelta(minutes=5)).isoformat(),
                "last_error": "Task remains incomplete: Supply missing controller publication export.",
                "failure_class": "evidence_required",
            },
            "D_FRESH": {
                "state": "retry",
                "attempts": 1,
                "run_id": "20261202T090000-D_FRESH",
                "next_attempt_at": (now_dt - timedelta(minutes=5)).isoformat(),
                "last_error": "Temporary syntax mistake",
            },
        }
    }
    atomic_json(state_path, initial_dev_state)
    state_bytes_before = state_path.read_bytes()

    engine = AutonomousRSIEngine(tmp_path)

    # First verify --audit-only mutates ZERO files
    audit_res = engine.run_daily_cycle(audit_only=True, now=now_dt)
    assert audit_res["state"] == "audit_only"
    assert state_path.read_bytes() == state_bytes_before
    assert not engine.status_path.exists()

    sweep = audit_res["sweep"]
    # Verify Pillar 1 detections (including accurate traceback exception extraction ignoring trailing log lines)
    assert len(sweep["pillars"]["errors"]["log_tracebacks"]) == 2
    tb_worker = next(t for t in sweep["pillars"]["errors"]["log_tracebacks"] if t.get("log_file") == "worker.log")
    assert tb_worker["exception"] == "ZeroDivisionError: division by zero in worker"
    assert len(sweep["pillars"]["errors"]["learning_job_exceptions"]) == 1  # transient & superseded filtered out!
    assert sweep["pillars"]["errors"]["model_load_errors"] == {"WNBA": "missing artifact"}

    # Verify Pillar 2 hole classifications
    by_lg = {x["league"]: x for x in sweep["pillars"]["holes"]["zero_candidate_leagues"]}
    assert by_lg["LALIGA"]["classification"] == "tier2_incubating_expansion_league"
    assert by_lg["NCAAW"]["classification"] == "upstream_zero_posted_fixtures"
    assert by_lg["NHL"]["classification"] == "unexpected_zero_candidate_drop"
    assert len(sweep["pillars"]["holes"]["ripe_ungraduated_tier2_segments"]) == 1
    assert sweep["pillars"]["holes"]["daily_volume"]["shortfall"] == 64

    # Verify Pillar 3 & Pillar 4 detections
    assert sweep["pillars"]["congestions"]["publication_stale"] is True
    assert sweep["pillars"]["congestions"]["sqlite_wal_files"]["shadow_evidence.sqlite3"]["exceeds_threshold"] is True
    assert [t["task_id"] for t in sweep["pillars"]["stalls"]["spinning_development_tasks"]] == ["D_SPIN"]
    assert sweep["pillars"]["stalls"]["overdue_unsettled"]["bets_over_6h"] == 1

    # Now execute real remediation pass and verify D_SPIN is deterministically parked while D_FRESH stays runnable
    rem_res = engine.run_daily_cycle(remediate_only=True, now=now_dt)
    assert rem_res["state"] == "completed"
    # --remediate-only MUST NOT prematurely mark today's full daily sweep completed!
    assert rem_res["last_completed_budapest_date"] is None
    assert engine.is_due_today(now=now_dt) is True
    updated_state = json.loads(state_path.read_text(encoding="utf-8"))
    spin_row = updated_state["tasks"]["D_SPIN"]
    fresh_row = updated_state["tasks"]["D_FRESH"]
    assert spin_row["runtime_failure_gate"]["state"] == "awaiting_changed_evidence"
    assert spin_row["runtime_failure_gate"]["source_run_id"] == "20261202T050000-D_SPIN"
    assert task_due(spin_row, now_dt) is False
    assert "runtime_failure_gate" not in fresh_row
    assert task_due(fresh_row, now_dt) is True
    assert any(r["action"] == "sqlite_wal_passive_checkpoint" for r in rem_res["remediations_executed"])
    grad_rem = next(
        (r for r in rem_res["remediations_executed"] if r["action"] == "trigger_tier2_graduation_evaluation"),
        None,
    )
    assert grad_rem is not None and "error" not in grad_rem


def test_fail_closed_boundary_rejection_and_atomic_rollback(tmp_path):
    root = _write_minimal_test_repo(tmp_path)
    engine = AutonomousRSIEngine(root)

    orig_calc_bytes = (root / "src/betting_engine/sample_calc.py").read_bytes()
    orig_domain_bytes = (root / "src/betting_engine/domain.py").read_bytes()
    orig_test_bytes = (root / "tests/test_sample_calc.py").read_bytes()

    # 1. Rejects PINNED file edit
    res_pinned = engine.validate_and_promote_patch(
        "cycle-pinned",
        {
            "root_cause": "test",
            "edits": [{"path": "src/betting_engine/domain.py", "target_code": "# pinned domain stub\n", "replacement_code": "# mutated\n"}],
            "target_tests": ["tests/test_sample_calc.py"],
        },
        allow_service_reload=False,
    )
    assert res_pinned["promoted"] is False
    assert "protected_file_forbidden" in res_pinned["reason"]
    assert (root / "src/betting_engine/domain.py").read_bytes() == orig_domain_bytes

    # 2. Rejects modifying an existing tests/ file
    res_existing_test = engine.validate_and_promote_patch(
        "cycle-test-mod",
        {
            "root_cause": "test",
            "edits": [{"path": "tests/test_sample_calc.py", "target_code": "0.10", "replacement_code": "-0.90"}],
            "target_tests": ["tests/test_sample_calc.py"],
        },
        allow_service_reload=False,
    )
    assert res_existing_test["promoted"] is False
    assert "existing_test_modification_forbidden" in res_existing_test["reason"]
    assert (root / "tests/test_sample_calc.py").read_bytes() == orig_test_bytes

    # 3. Failing pytest patch + newly added auto-test rolls back 100% byte-for-byte
    bad_patch = {
        "root_cause": "wrong constant",
        "edits": [
            {
                "path": "src/betting_engine/sample_calc.py",
                "target_code": "return prob * odds - 2.0",
                "replacement_code": "return prob * odds - 3.0",  # still fails EV = P*O - 1.0!
            },
            {
                "path": "tests/test_rsi_auto_bad.py",
                "target_code": "",
                "replacement_code": "def test_extra():\n    assert True\n",
            },
        ],
        "target_tests": ["tests/test_sample_calc.py"],
    }
    res_rollback = engine.validate_and_promote_patch("cycle-bad-pytest", bad_patch, allow_service_reload=False)
    assert res_rollback["promoted"] is False
    assert res_rollback["rolled_back"] is True
    assert "pytest_failed" in res_rollback["reason"]
    assert (root / "src/betting_engine/sample_calc.py").read_bytes() == orig_calc_bytes
    assert (root / "data/development/accepted/src/betting_engine/sample_calc.py").read_bytes() == orig_calc_bytes
    assert (root / "data/development/workspace/src/betting_engine/sample_calc.py").read_bytes() == orig_calc_bytes
    assert not (root / "tests/test_rsi_auto_bad.py").exists()


def test_successful_first_principles_patch_promotes_across_3_way_mirrors(tmp_path):
    root = _write_minimal_test_repo(tmp_path)

    valid_patch_json = json.dumps({
        "root_cause": "Expected value formula subtracted 2.0 instead of 1.0 unit stake.",
        "edits": [
            {
                "path": "src/betting_engine/sample_calc.py",
                "target_code": "return prob * odds - 2.0",
                "replacement_code": "return prob * odds - 1.0",
            },
            {
                "path": "tests/test_rsi_auto_ev_axiom.py",
                "target_code": "",
                "replacement_code": (
                    "import pytest\n"
                    "from betting_engine.sample_calc import compute_edge\n\n"
                    "def test_fair_odds_zero_ev():\n"
                    "    assert compute_edge(0.5, 2.0) == pytest.approx(0.0)\n"
                    "    assert compute_edge(0.25, 5.0) == pytest.approx(0.25)\n"
                ),
            },
        ],
        "target_tests": ["tests/test_sample_calc.py"],
    })

    captured_prompts = []

    def fake_ai_runner(provider, cfg, prompt, timeout=90):
        captured_prompts.append((provider, prompt))
        stdout = json.dumps({"response": valid_patch_json})
        return {"returncode": 0, "state": None, "stdout": stdout, "stderr": ""}

    # Seed an actionable finding via engine.sqlite3 model_load_errors
    eng_db = root / "data/engine.sqlite3"
    eng_db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(eng_db)) as conn:
        conn.execute("CREATE TABLE publications (id INTEGER PRIMARY KEY, created_at TEXT, payload TEXT)")
        pub = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": {"model_load_errors": {"SAMPLE": "edge formula offset"}},
        }
        conn.execute("INSERT INTO publications (created_at, payload) VALUES (?, ?)", (pub["generated_at"], json.dumps(pub)))
        conn.commit()

    # Configure codex provider so decode('codex', ...) accepts JSON response
    (root / "config").mkdir(parents=True, exist_ok=True)
    atomic_json(
        root / "config/ai_delegation.json",
        {"enabled": True, "providers": {"codex": {"enabled": True, "binary": "codex"}}},
    )

    engine = AutonomousRSIEngine(root, ai_runner=fake_ai_runner)
    res = engine.run_daily_cycle(force=True)
    assert res["state"] == "completed"
    assert res["promoted_patch_count"] == 1
    assert len(captured_prompts) == 1
    ok_prompt, violations = verify_zero_prompt_anchoring(captured_prompts[0][1])
    assert ok_prompt and not violations

    # Verify 3-way mirror byte-for-byte identity across root, accepted, and workspace
    root_bytes = (root / "src/betting_engine/sample_calc.py").read_bytes()
    acc_bytes = (root / "data/development/accepted/src/betting_engine/sample_calc.py").read_bytes()
    ws_bytes = (root / "data/development/workspace/src/betting_engine/sample_calc.py").read_bytes()
    assert b"prob * odds - 1.0" in root_bytes
    assert root_bytes == acc_bytes == ws_bytes

    auto_test_bytes = (root / "tests/test_rsi_auto_ev_axiom.py").read_bytes()
    assert auto_test_bytes == (root / "data/development/accepted/tests/test_rsi_auto_ev_axiom.py").read_bytes()
    assert auto_test_bytes == (root / "data/development/workspace/tests/test_rsi_auto_ev_axiom.py").read_bytes()


def test_rsi_status_endpoint_and_reader_are_strictly_read_pure(tmp_path, monkeypatch):
    # 1. Direct reader on completely empty directory creates ZERO files/folders
    snap = get_rsi_status_readonly(tmp_path)
    assert snap["running"] is False
    assert snap["completed_today"] is False
    assert snap["recent_journal"] == []
    assert list(tmp_path.iterdir()) == []

    # 2. HTTP GET /api/rsi/status creates ZERO files/locks/DB mutations (R38 read-purity)
    import betting_engine.providers as providers_mod
    empty_data = tmp_path / "empty_data"
    empty_data.mkdir()
    monkeypatch.setattr(providers_mod, "DATA", empty_data)
    from betting_engine.server import app

    client = TestClient(app, raise_server_exceptions=True)
    resp = client.get("/api/rsi/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["running"] is False
    assert body["recent_journal"] == []
    assert list(empty_data.iterdir()) == []


def test_soccer_1st2ndhalfmarkets_route_and_ncaaw_pipeline_repairs():
    # 1. EPL observed Stake group '1st2ndhalfmarkets' resolves to 'Halves' without inventing missing routes
    epl_tip = {
        "league": "EPL",
        "market": "half_1:three_way",
        "selection": "Hull City",
        "reference_platform": "Stake.com",
        "reference_url": "https://stake.com/sports/soccer/england/premier-league/1796239800000-hull-city-nottingham-forest",
        "reference_contract_description": "1st Half - 1x2",
        "stake_evidence": {
            "league_path": "soccer/england/premier-league",
            "market_groups": [{"id": "e7712bf7", "name": "1st2ndhalfmarkets"}],
        },
    }
    nav = stake_market(epl_tip)
    assert nav["tab"] == "Halves"
    assert nav["navigation_status"] == "recognized_group_route"

    # Empty group evidence STILL never invents a website tab
    no_grp = stake_market({**epl_tip, "stake_evidence": {"league_path": "soccer/england/premier-league", "market_groups": []}})
    assert no_grp["tab"] is None
    assert no_grp["navigation_status"] == "website_tab_unconfirmed"

    # Tennis 'games' group resolves cleanly
    atp_games = stake_market({
        "league": "ATP",
        "market": "totals",
        "reference_platform": "Stake.com",
        "reference_url": "https://stake.com/sports/tennis/atp/match-1",
        "stake_evidence": {"league_path": "tennis/atp", "market_groups": [{"id": "g1", "name": "games"}]},
    })
    assert atp_games["tab"] == "Games"

    # 2. NCAAW Stake tournament slug & clean-registry availability
    assert TOURNAMENTS["NCAAW"] == "ncaa-women-regular-season"
    assert TOURNAMENT_ALIASES[("basketball", "ncaa-women-regular-season")] == "NCAAW"
    assert StakeSportsbook.LEAGUE_PATH["NCAAW"] == "basketball/usa/ncaa-women-regular-season"

    # 3. Polymarket.discover maps CWBB -> NCAAW, CBB -> NCAAM, CFB -> NCAAF
    now = datetime.now(timezone.utc)
    start_iso = (now + timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
    w_game = Game(
        "NCAAW:401", "NCAAW", start_iso,
        "North Florida Ospreys", "Florida Tech Panthers",
        "UNF", "FT", "UNF", "FT", "scheduled", 2026,
    )

    class FakePMFetcher:
        def json(self, url, ttl):
            meta = {"fetched_at": now.isoformat(), "url": url, "sha256": hashlib.sha256(url.encode()).hexdigest()}
            if url.endswith("/sports"):
                return [{"sport": "cwbb", "series": "10471"}], meta
            if "series_id=10471" in url:
                return [
                    {
                        "id": "ev-cwbb-1",
                        "slug": "cwbb-ft-unf",
                        "title": "Florida Tech Panthers vs. North Florida Ospreys (W)",
                        "startTime": start_iso,
                        "teams": [
                            {"name": "Florida Tech Panthers", "ordering": "away"},
                            {"name": "North Florida Ospreys", "ordering": "home"},
                        ],
                        "markets": [
                            {
                                "id": "m-cwbb-1",
                                "active": True,
                                "closed": False,
                                "acceptingOrders": True,
                                "sportsMarketType": "moneyline",
                                "question": "Florida Tech Panthers vs. North Florida Ospreys (W)",
                                "description": "Full game winner including overtime.",
                                "outcomes": ["Florida Tech Panthers", "North Florida Ospreys"],
                                "clobTokenIds": ["tok_away", "tok_home"],
                                "conditionId": "cond_1",
                                "feesEnabled": False,
                            }
                        ],
                    }
                ], meta
            return [], meta

    pm_markets, pm_events, pm_issues = Polymarket(FakePMFetcher()).discover([w_game], horizon=48)
    assert not pm_issues
    assert len(pm_events) == 1 and pm_events[0]["league"] == "NCAAW"
    assert len(pm_markets) == 2 and {m.side for m in pm_markets} == {"home", "away"}

    # 4. NCAA complete-name & women's Lady school aliases match unambiguously + Polymarket.quotes returns (result, issues)
    assert team_matches("UMASS Minutemen", "Massachusetts Minutemen")
    assert team_matches("USC Upstate Spartans", "South Carolina Upstate Spartans")
    assert team_matches("Tulane Green Waves", "Tulane Green Wave")
    assert team_matches("FIU Panthers", "Florida International Panthers")
    assert team_matches("Tennessee Volunteers", "Tennessee Lady Volunteers")
    assert team_matches("SIUE Cougars", "SIU Edwardsville Cougars")
    assert team_matches("Connecticut Huskies", "UConn Huskies")

    empty_quotes, empty_q_issues = Polymarket(FakePMFetcher()).quotes([])
    assert empty_quotes == {} and empty_q_issues == []

    # Polymarket (W) suffix on NCAAW outcomes resolves cleanly
    w_game2 = Game(
        "NCAAW:402", "NCAAW", start_iso,
        "Virginia Tech Hokies", "Tennessee Lady Volunteers",
        "VT", "TENN", "VT", "TENN", "scheduled", 2026,
    )

    class FakePMWomenSuffixFetcher:
        def json(self, url, ttl):
            meta = {"fetched_at": now.isoformat(), "url": url, "sha256": hashlib.sha256(url.encode()).hexdigest()}
            if url.endswith("/sports"):
                return [{"sport": "cwbb", "series": "10471"}], meta
            if "series_id=10471" in url:
                return [{
                    "id": "ev-cwbb-2",
                    "slug": "cwbb-tenn-vt",
                    "title": "Tennessee Volunteers vs. Virginia Tech Hokies (W)",
                    "startTime": start_iso,
                    "teams": [
                        {"name": "Tennessee Volunteers (W)", "ordering": "away"},
                        {"name": "Virginia Tech Hokies (W)", "ordering": "home"},
                    ],
                    "markets": [{
                        "id": "m-cwbb-2",
                        "active": True,
                        "closed": False,
                        "acceptingOrders": True,
                        "sportsMarketType": "moneyline",
                        "question": "Tennessee Volunteers vs. Virginia Tech Hokies (W)",
                        "description": "Full game winner including overtime.",
                        "outcomes": ["Tennessee Volunteers (W)", "Virginia Tech Hokies (W)"],
                        "clobTokenIds": ["tok_away2", "tok_home2"],
                        "conditionId": "cond_2",
                        "feesEnabled": False,
                    }],
                }], meta
            return [], meta

    pm_mkts2, pm_evs2, pm_iss2 = Polymarket(FakePMWomenSuffixFetcher()).discover([w_game2], horizon=48)
    assert not pm_iss2 and len(pm_evs2) == 1 and len(pm_mkts2) == 2


def test_edge_cases_syntax_error_path_traversal_db_guard_health_rollback_and_plist(tmp_path, monkeypatch):
    root = _write_minimal_test_repo(tmp_path)
    engine = AutonomousRSIEngine(root)
    orig_calc_bytes = (root / "src/betting_engine/sample_calc.py").read_bytes()

    # 1. SyntaxError rejected cleanly before mutating root
    syn_res = engine.validate_and_promote_patch(
        "cycle-syntax",
        {
            "root_cause": "broken syntax",
            "edits": [{"path": "src/betting_engine/sample_calc.py", "target_code": "return prob * odds - 2.0", "replacement_code": "def broken(:"}],
            "target_tests": ["tests/test_sample_calc.py"],
        },
        allow_service_reload=False,
    )
    assert syn_res["promoted"] is False and "syntax_or_compile_error" in syn_res["reason"]
    assert (root / "src/betting_engine/sample_calc.py").read_bytes() == orig_calc_bytes

    # 2. Path traversal and SQLite DB mutation rejected
    for bad_path, expected_tag in [
        ("../escape.py", "path_traversal_forbidden"),
        ("data/engine.sqlite3", "database_or_data_mutation_forbidden"),
        ("src/betting_engine/development.py", "protected_file_forbidden"),
    ]:
        bad_res = engine.validate_and_promote_patch(
            "cycle-bad-path",
            {"root_cause": "x", "edits": [{"path": bad_path, "target_code": "a", "replacement_code": "b"}], "target_tests": []},
            allow_service_reload=False,
        )
        assert bad_res["promoted"] is False and expected_tag in bad_res["reason"]

    # 3. Live health check failure AFTER 3-way mirror sync rolls back ALL THREE trees atomically!
    health_fail_res = engine.validate_and_promote_patch(
        "cycle-health-fail",
        {
            "root_cause": "passes unit test but fails health endpoint",
            "edits": [{"path": "src/betting_engine/sample_calc.py", "target_code": "return prob * odds - 2.0", "replacement_code": "return prob * odds - 1.0"}],
            "target_tests": ["tests/test_sample_calc.py"],
        },
        allow_service_reload=False,
        health_checker=lambda: False,
    )
    assert health_fail_res["promoted"] is False and health_fail_res["rolled_back"] is True
    assert "live_health_verification_failed" in health_fail_res["reason"]
    assert (root / "src/betting_engine/sample_calc.py").read_bytes() == orig_calc_bytes
    assert (root / "data/development/accepted/src/betting_engine/sample_calc.py").read_bytes() == orig_calc_bytes
    assert (root / "data/development/workspace/src/betting_engine/sample_calc.py").read_bytes() == orig_calc_bytes

    # 4. POST /api/rsi/run returns busy=True when daily_rsi.lock is held
    import betting_engine.providers as providers_mod
    data_dir = root / "data"
    (data_dir / "rsi").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(providers_mod, "DATA", data_dir)
    from betting_engine.server import app

    client = TestClient(app, raise_server_exceptions=True)
    with (data_dir / "rsi/daily_rsi.lock").open("a+") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            post_resp = client.post("/api/rsi/run")
            assert post_resp.status_code == 200
            pbody = post_resp.json()
            assert pbody["started"] is False and pbody["busy"] is True
        finally:
            fcntl.flock(held.fileno(), fcntl.LOCK_UN)

    # 5. Verify launchd plist builder in scripts/rsi_daily_service.py
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "rsi_daily_service",
        Path(__file__).resolve().parents[1] / "scripts/rsi_daily_service.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    plist_cfg = mod.build_plist_config(root)
    assert plist_cfg["Label"] == "hu.belavarga.betting-rsi-daily"
    assert plist_cfg["StartCalendarInterval"] == {"Hour": 4, "Minute": 15}
    assert plist_cfg["StartInterval"] == 3600
    assert "--run-if-due" in plist_cfg["ProgramArguments"]


def test_zero_anchoring_prompt_handles_real_repo_files_and_rejects_authored_anchors():
    repo_root = Path(__file__).resolve().parents[1]
    eng = AutonomousRSIEngine(repo_root)
    for target in (
        "src/betting_engine/markets.py",
        "src/betting_engine/decisions.py",
        "src/betting_engine/contracts.py",
        "src/betting_engine/soccer_model.py",
        "src/betting_engine/presentation.py",
    ):
        wins = eng._collect_source_windows([target], max_lines_per_file=250)
        assert wins, f"Expected window for {target}"
        prompt = build_first_principles_rsi_prompt(
            {"pillar": "errors", "code": f"log_traceback:{Path(target).stem}", "target_paths": [target]},
            wins,
        )
        ok, violations = verify_zero_prompt_anchoring(prompt)
        assert ok is True and violations == [], f"False-positive anchor failure on {target}: {violations}"

    # Authored anchor smuggled into invariants or finding hint MUST still be rejected!
    with pytest.raises(ValueError, match="zero-anchoring"):
        build_first_principles_rsi_prompt(
            {"pillar": "errors", "code": "x", "hint": "Use a Copula formulation"},
            [],
        )
    with pytest.raises(ValueError, match="zero-anchoring"):
        build_first_principles_rsi_prompt(
            {"pillar": "errors", "code": "x"},
            [],
            invariants={"recipe_override": "Fit a Negative Binomial process"},
        )


def test_deep_source_window_centers_around_traceback_lineno_above_500(tmp_path):
    root = _write_minimal_test_repo(tmp_path)
    deep_file = root / "src/betting_engine/deep_module.py"
    lines = [f"CONST_{i} = {i}" for i in range(1, 651)]
    lines[539] = "def buggy_deep_function(prob, odds): return prob * odds - 99.0"
    deep_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    eng = AutonomousRSIEngine(root)
    finding = {
        "pillar": "errors",
        "code": "log_traceback:deep_module",
        "target_paths": ["src/betting_engine/deep_module.py"],
        "target_lines": {"src/betting_engine/deep_module.py": [540]},
    }
    wins = eng._collect_source_windows(finding["target_paths"], max_lines_per_file=180, finding=finding)
    assert len(wins) == 1
    w = wins[0]
    assert w["start_line"] <= 540 <= w["end_line"]
    assert w["start_line"] > 400
    assert "def buggy_deep_function(prob, odds): return prob * odds - 99.0" in w["content"]


def test_development_worker_absorbs_and_preserves_rsi_parked_runtime_failure_gate(tmp_path):
    from betting_engine.development import DevelopmentWorker

    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    atomic_json(tmp_path / "config/development_runner.json", {"enabled": True})
    plan = {"milestones": [], "tasks": [{"id": "D_SPIN", "milestone": "M1", "priority": 1, "title": "Spin"}]}
    atomic_json(tmp_path / "config/development_plan.json", plan)

    now_dt = datetime(2026, 12, 2, 11, 0, tzinfo=timezone.utc)
    dev_dir = tmp_path / "data/development"
    run_dir = dev_dir / "runs/20261202T100000-D_SPIN"
    run_dir.mkdir(parents=True, exist_ok=True)
    atomic_json(
        run_dir / "result.json",
        {
            "id": "20261202T100000-D_SPIN",
            "task_id": "D_SPIN",
            "state": "failed",
            "failure_class": "evidence_required",
            "error": "Task remains incomplete: missing export",
            "finished_at": (now_dt - timedelta(minutes=20)).isoformat(),
        },
    )
    atomic_json(
        dev_dir / "state.json",
        {
            "tasks": {
                "D_SPIN": {
                    "state": "retry",
                    "attempts": 4,
                    "run_id": "20261202T100000-D_SPIN",
                    "next_attempt_at": (now_dt - timedelta(minutes=5)).isoformat(),
                    "last_error": "Task remains incomplete: missing export",
                    "failure_class": "evidence_required",
                }
            },
            "runs": [],
        },
    )

    # Worker loads initial un-gated state into memory BEFORE RSI parks the spinning task
    worker = DevelopmentWorker(tmp_path)
    assert "runtime_failure_gate" not in worker.state["tasks"]["D_SPIN"]

    # AutonomousRSIEngine parks D_SPIN on disk
    rsi = AutonomousRSIEngine(tmp_path)
    rsi._scan_pillar4_stalls(now_dt, execute_remediations=True)

    # Simulate DevelopmentWorker loop maintenance + save; gate MUST be absorbed & preserved!
    worker._sync_disk_state()
    worker._schedule_recoveries(plan)
    worker.save()

    reloaded = json.loads((dev_dir / "state.json").read_text(encoding="utf-8"))
    row = reloaded["tasks"]["D_SPIN"]
    assert row["runtime_failure_gate"]["state"] == "awaiting_changed_evidence"
    assert row["runtime_failure_gate"]["gated_by"] == "autonomous_rsi_engine"
    assert task_due(row, now_dt) is False


def test_open_ended_ai_discovery_catches_and_repairs_unscripted_silent_defect(tmp_path):
    from betting_engine.autonomous_rsi_engine import build_open_ended_discovery_prompt

    # 1. Verify zero-anchoring on the REAL repository's full 200+ editable module catalog
    real_root = Path(__file__).resolve().parents[1]
    real_rsi = AutonomousRSIEngine(real_root)
    real_catalog = real_rsi._build_editable_module_catalog()
    assert len(real_catalog) >= 150
    real_open_prompt = build_open_ended_discovery_prompt(
        {"funnel_by_league": {"NBA": {"upcoming_games_72h": 8, "evaluated_candidates": 40}}, "already_detected_codes": []},
        real_catalog,
    )
    ok_real, viol_real = verify_zero_prompt_anchoring(real_open_prompt)
    assert ok_real is True and viol_real == []

    # 2. Seed isolated repo with ZERO deterministic findings, yet a silent EV math defect in sample_calc.py
    root = _write_minimal_test_repo(tmp_path)
    (root / "config").mkdir(parents=True, exist_ok=True)
    atomic_json(
        root / "config/ai_delegation.json",
        {
            "enabled": True,
            "providers": {
                "agy": {"enabled": True, "binary": "agy"},
                "claude": {"enabled": True, "binary": "claude"},
            },
        },
    )

    discovery_json = json.dumps({
        "anomalies": [
            {
                "code": "silent_ev_offset_defect",
                "observed_evidence": "evaluated_candidates yield systematically shifted edge values",
                "hypothesis": "Expected value subtraction constant in sample_calc.compute_edge is miscalibrated",
                "target_paths": [
                    "src/betting_engine/sample_calc.py",
                    "src/betting_engine/domain.py",  # OFF_LIMITS path must be stripped automatically!
                ],
                "search_tokens": ["compute_edge"],
            }
        ]
    })
    patch_json = json.dumps({
        "root_cause": "compute_edge subtracted 2.0 instead of 1.0 unit stake.",
        "edits": [
            {
                "path": "src/betting_engine/sample_calc.py",
                "target_code": "return prob * odds - 2.0",
                "replacement_code": "return prob * odds - 1.0",
            }
        ],
        "target_tests": ["tests/test_sample_calc.py"],
    })

    calls = []

    def waterfall_ai_runner(provider, cfg, prompt, timeout=90):
        calls.append((provider, prompt))
        ok_p, v_p = verify_zero_prompt_anchoring(prompt)
        assert ok_p and not v_p
        # Simulate agy CLI unavailable outside IDE -> must fail over to claude without starving attempt budget!
        if provider == "agy":
            return {"returncode": 127, "state": "cli_missing", "stdout": "", "stderr": "agy not found"}
        if "Autonomous First-Principles System Anomaly & Bottleneck Investigator" in prompt:
            return {"returncode": 0, "state": None, "stdout": json.dumps({"result": discovery_json}), "stderr": ""}
        return {"returncode": 0, "state": None, "stdout": json.dumps({"result": patch_json}), "stderr": ""}

    engine = AutonomousRSIEngine(root, ai_runner=waterfall_ai_runner)
    res = engine.run_daily_cycle(force=True)
    assert res["state"] == "completed"
    assert res["open_ended_ai_discovery"]["discovered_count"] == 1
    assert res["open_ended_ai_discovery"]["provider"] == "claude"
    assert res["open_ended_ai_discovery"]["codes"] == ["open_discovery:silent_ev_offset_defect"]
    assert res["promoted_patch_count"] == 1
    # Only 2 answered evaluations (1 discovery + 1 patch synthesis), even though agy failed twice!
    assert res["synthesis_attempts_used"] == 2

    # Verify independent mathematical invariant EV = P*O - 1.0 holds across all 3 synced trees
    fixed_src = (root / "src/betting_engine/sample_calc.py").read_text(encoding="utf-8")
    ns = {}
    exec(fixed_src, ns)
    assert ns["compute_edge"](0.50, 2.00) == pytest.approx(0.0)
    assert ns["compute_edge"](0.60, 2.00) == pytest.approx(0.20)
    assert (root / "src/betting_engine/sample_calc.py").read_bytes() == (
        root / "data/development/accepted/src/betting_engine/sample_calc.py"
    ).read_bytes()
    assert (root / "src/betting_engine/sample_calc.py").read_bytes() == (
        root / "data/development/workspace/src/betting_engine/sample_calc.py"
    ).read_bytes()


def test_stale_log_tracebacks_older_than_24h_ignored_and_nofile_limit_raised(tmp_path):
    from betting_engine.verbose_logger import ensure_adequate_nofile_limit

    soft, hard = ensure_adequate_nofile_limit(8192)
    assert soft >= 4096 or hard != -1

    now_dt = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    logs_dir = tmp_path / "data/logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "mixed.log").write_text(
        "Timestamp: 2026-11-25T07:10:00Z\n"
        "Traceback (most recent call last):\n"
        '  File "src/betting_engine/old_mod.py", line 10, in f\n'
        "    raise RuntimeError('five days old')\n"
        "RuntimeError: five days old\n"
        "Timestamp: 2026-12-02T11:45:00Z\n"
        "Traceback (most recent call last):\n"
        '  File "src/betting_engine/fresh_mod.py", line 22, in g\n'
        "    raise ValueError('fifteen minutes old')\n"
        "ValueError: fifteen minutes old\n",
        encoding="utf-8",
    )
    eng = AutonomousRSIEngine(tmp_path)
    sweep = eng.discover_system_anomalies(now=now_dt, execute_remediations=False)
    tbs = sweep["pillars"]["errors"]["log_tracebacks"]
    assert len(tbs) == 1
    assert tbs[0]["exception"] == "ValueError: fifteen minutes old"


def test_ast_complete_window_and_closed_loop_pytest_self_correction(tmp_path):
    root = _write_minimal_test_repo(tmp_path)
    # 1. Verify AST-complete function boundary + module_imports_header extraction on a large file
    large_mod = root / "src/betting_engine/large_quant.py"
    header = ["import math", "from typing import Tuple", ""]
    filler_before = [f"PAD_A_{i} = {i}" for i in range(1, 380)]
    func_lines = [
        "def multi_line_kelly_helper(prob: float, odds: float) -> float:",
        "    b = odds - 1.0",
        "    if b <= 0.0:",
        "        return 0.0",
    ] + [f"    step_{k} = prob * {k}" for k in range(1, 45)] + [
        "    return (prob * odds - 1.0) / b",  # crash/target near bottom of 50-line function!
    ]
    filler_after = [f"PAD_B_{j} = {j}" for j in range(1, 200)]
    all_lines = header + filler_before + func_lines + filler_after
    large_mod.write_text("\n".join(all_lines) + "\n", encoding="utf-8")
    crash_line = len(header) + len(filler_before) + len(func_lines)

    eng_ast = AutonomousRSIEngine(root)
    wins = eng_ast._collect_source_windows(
        ["src/betting_engine/large_quant.py"],
        max_lines_per_file=80,
        finding={"target_lines": {"src/betting_engine/large_quant.py": [crash_line]}},
    )
    assert len(wins) == 1
    # Complete function signature AND return line AND top imports header are all preserved!
    assert "def multi_line_kelly_helper(prob: float, odds: float) -> float:" in wins[0]["content"]
    assert "return (prob * odds - 1.0) / b" in wins[0]["content"]
    assert "import math" in wins[0].get("module_imports_header", "")

    # 2. Verify Closed-Loop Self-Correction: Attempt 1 fails pytest (-1.5 instead of -1.0),
    # RSI feeds exact pytest failure back to Attempt 2 (still zero-anchored!), which fixes it to -1.0!
    (root / "config").mkdir(parents=True, exist_ok=True)
    atomic_json(
        root / "config/ai_delegation.json",
        {"enabled": True, "providers": {"claude": {"enabled": True, "binary": "claude"}}},
    )
    eng_db = root / "data/engine.sqlite3"
    eng_db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(eng_db)) as conn:
        conn.execute("CREATE TABLE publications (id INTEGER PRIMARY KEY, created_at TEXT, payload TEXT)")
        pub = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": {"model_load_errors": {"SAMPLE": "edge offset"}},
        }
        conn.execute("INSERT INTO publications (created_at, payload) VALUES (?, ?)", (pub["generated_at"], json.dumps(pub)))
        conn.commit()

    seen_prompts = []

    def self_correcting_runner(provider, cfg, prompt, timeout=240):
        seen_prompts.append(prompt)
        ok_z, viol_z = verify_zero_prompt_anchoring(prompt)
        assert ok_z and not viol_z
        if '"prior_attempt_feedback": {' not in prompt:
            # First attempt proposes an imperfect formula (-1.5) that will fail test_expected_value_axiom!
            bad_try = json.dumps({
                "causal_mechanism": "Initial offset hypothesis",
                "invariant_check": "Pending test verification",
                "root_cause": "Wrong subtraction constant",
                "edits": [{
                    "path": "src/betting_engine/sample_calc.py",
                    "target_code": "return prob * odds - 2.0",
                    "replacement_code": "return prob * odds - 1.5",
                }],
                "target_tests": ["tests/test_sample_calc.py"],
            })
            return {"returncode": 0, "state": None, "stdout": json.dumps({"result": bad_try}), "stderr": ""}
        # Second attempt inspects prior_attempt_feedback (real pytest AssertionError!) and deduces -1.0!
        assert "pytest_failed" in prompt
        good_try = json.dumps({
            "causal_mechanism": "Pytest feedback showed EV(0.55, 2.0) must equal 0.10 -> P*O - 1.0",
            "invariant_check": "Satisfies EV = P*O - 1.0 unit stake identity",
            "root_cause": "Unit stake subtraction must be 1.0",
            "edits": [{
                "path": "src/betting_engine/sample_calc.py",
                "target_code": "return prob * odds - 2.0",
                "replacement_code": "return prob * odds - 1.0",
            }],
            "target_tests": ["tests/test_sample_calc.py"],
        })
        return {"returncode": 0, "state": None, "stdout": json.dumps({"result": good_try}), "stderr": ""}

    eng_loop = AutonomousRSIEngine(root, ai_runner=self_correcting_runner)
    res = eng_loop.run_daily_cycle(force=True, open_ai_discovery=False)
    assert res["promoted_patch_count"] == 1
    assert res["rolled_back_patch_count"] == 0
    assert len(seen_prompts) == 2
    assert "self_correction_retry" in res["synthesis_results"][0]
    assert b"prob * odds - 1.0" in (root / "src/betting_engine/sample_calc.py").read_bytes()
    assert (root / "src/betting_engine/sample_calc.py").read_bytes() == (
        root / "data/development/accepted/src/betting_engine/sample_calc.py"
    ).read_bytes()


def test_durable_wip_dossier_persists_failed_work_and_resumes_across_continuation_cycles(tmp_path):
    root = _write_minimal_test_repo(tmp_path)
    (root / "config").mkdir(parents=True, exist_ok=True)
    atomic_json(
        root / "config/ai_delegation.json",
        {"enabled": True, "providers": {"claude": {"enabled": True, "binary": "claude"}}},
    )
    eng_db = root / "data/engine.sqlite3"
    eng_db.parent.mkdir(parents=True, exist_ok=True)
    t_0415 = datetime(2026, 12, 2, 4, 15, tzinfo=BUDAPEST_TZ).astimezone(timezone.utc)
    with sqlite3.connect(str(eng_db)) as conn:
        conn.execute("CREATE TABLE publications (id INTEGER PRIMARY KEY, created_at TEXT, payload TEXT)")
        pub = {
            "generated_at": t_0415.isoformat(),
            "status": {"model_load_errors": {"SAMPLE": "edge offset"}},
        }
        conn.execute("INSERT INTO publications (created_at, payload) VALUES (?, ?)", (pub["generated_at"], json.dumps(pub)))
        conn.commit()

    call_idx = {"n": 0}
    continuation_prompts = []

    def multi_cycle_runner(provider, cfg, prompt, timeout=240):
        call_idx["n"] += 1
        ok_z, viol_z = verify_zero_prompt_anchoring(prompt)
        assert ok_z and not viol_z
        n = call_idx["n"]
        if n == 1:
            cand = "-1.8"
        elif n == 2:
            assert "retained_wip_dossier" in prompt
            cand = "-1.6"
        elif n == 3:
            assert "retained_wip_dossier" in prompt
            assert "-1.8" in prompt and "-1.6" in prompt
            cand = "-1.4"
        else:
            continuation_prompts.append(prompt)
            assert "retained_wip_dossier" in prompt
            assert "-1.8" in prompt and "-1.6" in prompt and "-1.4" in prompt
            cand = "-1.0"
        body = json.dumps({
            "causal_mechanism": f"Step {n} deduction",
            "invariant_check": "Checking unit stake axiom",
            "root_cause": f"Candidate offset {cand}",
            "edits": [{
                "path": "src/betting_engine/sample_calc.py",
                "target_code": "return prob * odds - 2.0",
                "replacement_code": f"return prob * odds {cand.replace('-', '- ')}",
            }],
            "target_tests": ["tests/test_sample_calc.py"],
        })
        return {"returncode": 0, "state": None, "stdout": json.dumps({"result": body}), "stderr": ""}

    eng = AutonomousRSIEngine(root, ai_runner=multi_cycle_runner)

    # Cycle 1 at 04:15 Budapest: both in-run attempts (-1.8 and -1.4) fail pytest!
    r1 = eng.run_daily_cycle(force=False, open_ai_discovery=False, now=t_0415)
    assert r1["promoted_patch_count"] == 0
    assert r1["rolled_back_patch_count"] == 1
    assert r1["pending_continuation"] is not None
    assert r1["pending_continuation"]["unresolved_codes"] == ["model_load_errors"]

    # Production stays 100% clean (-2.0 untouched), while WIP dossier preserves BOTH failed candidates!
    assert b"prob * odds - 2.0" in (root / "src/betting_engine/sample_calc.py").read_bytes()
    wip_files = list((root / "data/rsi/wip_candidates").glob("*.json"))
    assert len(wip_files) == 1
    wip_doc = json.loads(wip_files[0].read_text(encoding="utf-8"))
    assert wip_doc["state"] == "unresolved_wip"
    assert wip_doc["total_attempts"] == 3
    assert len(wip_doc["attempts"]) == 3

    # 2 hours later (06:15 Budapest < 4h backoff): NOT due yet (zero spin!)
    t_0615 = t_0415 + timedelta(hours=2)
    assert eng.is_due_today(now=t_0615) is False

    # 4h05m later (08:20 Budapest >= 4h backoff): automatically due for continuation!
    t_0820 = t_0415 + timedelta(hours=4, minutes=5)
    assert eng.is_due_today(now=t_0820) is True
    r2 = eng.run_daily_cycle(force=False, open_ai_discovery=False, now=t_0820)
    assert r2["mode"] == "continuation_retry"
    assert r2["promoted_patch_count"] == 1
    assert r2["pending_continuation"] is None
    assert len(continuation_prompts) == 1

    # WIP dossier transitions to resolved_and_promoted while retaining full R&D history
    wip_after = json.loads(wip_files[0].read_text(encoding="utf-8"))
    assert wip_after["state"] == "resolved_and_promoted"
    assert wip_after["total_attempts"] == 3
    assert b"prob * odds - 1.0" in (root / "src/betting_engine/sample_calc.py").read_bytes()


def test_rsi_detects_tier2_capture_starvation_and_container_prefixed_ripe_graduation(tmp_path):
    root = _write_minimal_test_repo(tmp_path)
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    now_dt = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)

    eng_db = data_dir / "engine.sqlite3"
    with sqlite3.connect(str(eng_db)) as conn:
        conn.execute("CREATE TABLE publications (id INTEGER PRIMARY KEY, created_at TEXT, payload TEXT)")
        pub = {
            "generated_at": now_dt.isoformat(),
            "status": {"league_games": {"MLS": 6, "NHL": 5}},
            "evaluated_candidates": [
                {"league": "MLS", "market": "half_1:three_way", "probability": 0.44, "reference_odds": 2.45, "expected_roi": 0.078},
                {"league": "NHL", "market": "regulation:three_way", "probability": 0.48, "reference_odds": 2.20, "expected_roi": 0.056},
            ],
        }
        conn.execute("INSERT INTO publications (created_at, payload) VALUES (?, ?)", (now_dt.isoformat(), json.dumps(pub)))
        conn.commit()

    inc_db = data_dir / "shadow_incubator.sqlite3"
    with sqlite3.connect(str(inc_db)) as conn:
        conn.execute(
            """
            CREATE TABLE demoted_markets (
                id TEXT PRIMARY KEY, segment_key TEXT UNIQUE, league TEXT, scope TEXT,
                family TEXT, sub_family TEXT, demoted_at TEXT, rolling_roi REAL, rolling_pnl REAL,
                games INT, reason TEXT, stats TEXT, incubated_model_id TEXT,
                incubation_phase TEXT, admitted_to_incubator_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE incubated_wagers (
                id TEXT PRIMARY KEY, fixture_id TEXT, game_id TEXT, league TEXT, scope TEXT,
                family TEXT, sub_family TEXT, model_id TEXT, status TEXT, pnl REAL,
                brier_model REAL, brier_market REAL, captured_at TEXT
            )
            """
        )
        old_adm = (now_dt - timedelta(hours=48)).isoformat()
        # 1. Starved Tier 2 container-prefixed segment: live candidates exist, admitted 48h ago, 0 wagers captured!
        conn.execute(
            "INSERT INTO demoted_markets VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, 0.0, 0, 'test', '{}', ?, 'incubating_with_new_model', ?)",
            ("d1", "MLS|half_1|bivariate_derivatives:three_way", "MLS", "half_1", "half_1:three_way", "half_1:three_way", old_adm, "mls_h1_3w_cand", old_adm),
        )
        # 2. Ripe Tier 2 segment stored with scope-prefixed dm.family ('regulation:three_way') while iw.family is 'three_way'
        conn.execute(
            "INSERT INTO demoted_markets VALUES (?, ?, ?, ?, ?, ?, ?, -0.1, -2.0, 10, 'drawdown', '{}', ?, 'incubating_with_new_model', ?)",
            ("d2", "NHL|regulation|regulation:three_way", "NHL", "regulation", "regulation:three_way", "regulation:three_way", old_adm, "nhl_reg_3w_champ", old_adm),
        )
        rec_cap = (now_dt - timedelta(hours=4)).isoformat()
        for i in range(26):
            conn.execute(
                "INSERT INTO incubated_wagers VALUES (?, ?, ?, 'NHL', 'regulation', 'three_way', 'three_way', 'nhl_reg_3w_champ', 'settled', 0.12, 0.19, 0.23, ?)",
                (f"w_{i}", f"g_{i}", f"g_{i}", rec_cap),
            )
        conn.commit()

    rsi = AutonomousRSIEngine(root)
    sweep = rsi.discover_system_anomalies(now=now_dt, execute_remediations=False)
    holes = sweep["pillars"]["holes"]
    codes = {f["code"] for f in sweep["actionable_findings"]}

    assert "tier2_shadow_capture_starvation:MLS:half_1:three_way" in codes
    assert any(r["segment_key"] == "NHL|regulation|regulation:three_way" for r in holes["ripe_ungraduated_tier2_segments"])






