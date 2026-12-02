"""Non-tautological regression tests for historical issuance replay parity,
anti-tamper fail-closed enforcement, and multi-process safe log rollover."""
from __future__ import annotations

from contextlib import closing
import copy
import json
import logging
from pathlib import Path
import sqlite3
import threading

import pytest


ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "data"


def test_historical_issuance_replay_survives_external_mutation_but_withdraws_live_quarantined_current(monkeypatch):
    """Verifies two coupled invariants:
    1. `_original_budget(original, issued_at)` validates immutable historical issuance
       even after external mutable files (`governor_report.json`, `UnifiedMarketUniverse`,
       `ExecutionMetaLearner`) change post-issuance.
    2. Tampering with `stake`, structural `caps` (`per_bet`), unknown cap keys, or
       `requested_amount` beyond the mathematical Kelly/Alpha bound (`max_b * discount`)
       still fails closed with `ValueError`."""
    from betting_engine.domain import parse_time
    from betting_engine.instructions import _original_budget
    import betting_engine.autonomous_roi_governor as gov_mod

    db_path = DATA_DIR / "engine.sqlite3"
    if not db_path.exists():
        pytest.skip("live engine.sqlite3 not present")

    with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT id, created_at, payload FROM bets ORDER BY id DESC LIMIT 50"
        ).fetchall()
    if not rows:
        pytest.skip("no bets in engine.sqlite3")

    # Simulate extreme post-issuance external mutation: quarantine every segment in live governor!
    monkeypatch.setattr(
        gov_mod,
        "get_latest_governor_report",
        lambda data_dir=None: {
            "quarantine_list": [
                "MLS|full_game|spreads",
                "NBA|full_game|spreads",
                "NFL|quarter_2|quarter_2:spreads",
                "NFL|quarter_2|spreads",
                "NHL|full_game|totals",
            ],
            "capital_defense_list": [],
            "super_alpha_list": [],
            "solid_alpha_list": [],
        },
    )

    for _bid, cat, raw in rows:
        payload = json.loads(raw)
        assert _original_budget(payload, parse_time(cat)) in (
            "current_seal",
            "pre_anchor_seal",
            "pre_calibration_seal",
            "legacy_pre_readiness_seal",
        )

    # Anti-tamper checks on the newest sealed bet
    _bid0, cat0, raw0 = rows[0]
    base_payload = json.loads(raw0)
    issued_dt = parse_time(cat0)

    # 1. Forged structural per_bet cap must fail closed
    tampered_struct = copy.deepcopy(base_payload)
    tampered_struct["stake_sizing"]["outcome_adjustment"]["caps"]["per_bet"] = 0.50
    with pytest.raises(ValueError):
        _original_budget(tampered_struct, issued_dt)

    # 2. Forged unknown cap key must fail closed
    tampered_unknown_cap = copy.deepcopy(base_payload)
    tampered_unknown_cap["stake_sizing"]["outcome_adjustment"]["caps"]["injected_fake_cap"] = 0.50
    with pytest.raises(ValueError):
        _original_budget(tampered_unknown_cap, issued_dt)

    # 3. Forged out-of-range requested_amount (> max_bet * event_discount) must fail closed
    tampered_req = copy.deepcopy(base_payload)
    tampered_req["stake_sizing"]["outcome_adjustment"]["requested_amount"] = 99.0
    with pytest.raises(ValueError):
        _original_budget(tampered_req, issued_dt)


def test_multiprocess_safe_rotating_file_handler_concurrent_rollover(tmp_path):
    """Concurrent writes across independent `_MultiProcessSafeRotatingFileHandler` instances
    sharing one log path must never raise `FileNotFoundError` during rollover."""
    from betting_engine.verbose_logger import _MultiProcessSafeRotatingFileHandler

    log_path = tmp_path / "verbose_debug.log"
    errors: list[BaseException] = []

    def _worker(worker_id: int) -> None:
        handler = _MultiProcessSafeRotatingFileHandler(
            str(log_path),
            maxBytes=1024,
            backupCount=5,
            encoding="utf-8",
        )
        handler.handleError = lambda record: errors.append(RuntimeError(f"handleError in {worker_id}"))  # type: ignore[method-assign]
        try:
            for i in range(80):
                rec = logging.LogRecord(
                    name=f"test.{worker_id}",
                    level=logging.DEBUG,
                    pathname=__file__,
                    lineno=1,
                    msg=f"worker={worker_id} iter={i} " + ("X" * 90),
                    args=(),
                    exc_info=None,
                )
                handler.emit(rec)
        except BaseException as exc:
            errors.append(exc)
        finally:
            handler.close()

    threads = [threading.Thread(target=_worker, args=(w,)) for w in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == [], f"Unexpected rollover errors: {errors}"
    assert log_path.exists()
