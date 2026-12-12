"""Regression: LearningWorker.plan() must restore the segment_repair queue-depth cap.

A flooded backlog (e.g. 357 queued segment_repair rows) must be trimmed back to
QUEUE_DEPTH_CAPS['segment_repair'] on the planning pass, keeping running rows and the
oldest queued rows, and never touching kinds without a cap.
"""
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from betting_engine.learning import LearningWorker, QUEUE_DEPTH_CAPS

SCHEMA = (
    "CREATE TABLE learning_jobs(id TEXT PRIMARY KEY,kind TEXT NOT NULL,league TEXT,"
    "status TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,"
    "next_attempt TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,payload TEXT NOT NULL,"
    "result TEXT,last_error TEXT)"
)


class _FileStore:
    def __init__(self, path):
        self.path = str(path)

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


class _StopAfterTrim(Exception):
    pass


def _raise_stop(self, now):
    raise _StopAfterTrim()


def _seed(path, n_queued, n_running, n_other):
    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = []
    for i in range(n_running):
        ts = (base + timedelta(seconds=i)).isoformat()
        rows.append((f'run_{i:04d}', 'segment_repair', 'NBA', 'running', ts, ts, ts, json.dumps({})))
    for i in range(n_queued):
        ts = (base + timedelta(minutes=10, seconds=i)).isoformat()
        status = 'retry' if i % 7 == 0 else 'queued'
        rows.append((f'seg_{i:04d}', 'segment_repair', 'NBA', status, ts, ts, ts, json.dumps({})))
    for i in range(n_other):
        ts = (base + timedelta(seconds=i)).isoformat()
        rows.append((f'mr_{i:04d}', 'market_research', 'NFL', 'queued', ts, ts, ts, json.dumps({})))
    with closing(sqlite3.connect(str(path))) as conn:
        conn.execute(SCHEMA)
        conn.executemany(
            'INSERT INTO learning_jobs(id,kind,league,status,created_at,updated_at,next_attempt,payload) '
            'VALUES (?,?,?,?,?,?,?,?)',
            rows,
        )
        conn.commit()


def _worker(path, tmp_path):
    worker = LearningWorker.__new__(LearningWorker)
    worker.store = _FileStore(path)
    worker.data = tmp_path
    worker.trainer = None
    worker._executor = None
    worker._active_futures = {}
    worker._lock_handle = None
    return worker


def test_plan_trims_flooded_segment_repair_backlog_to_cap(tmp_path, monkeypatch):
    cap = int(QUEUE_DEPTH_CAPS['segment_repair'])
    n_running = 3
    n_queued = 357
    db = tmp_path / 'engine.sqlite3'
    _seed(db, n_queued=n_queued, n_running=n_running, n_other=13)

    monkeypatch.setattr(LearningWorker, 'plan_supreme_system_audit', _raise_stop)
    worker = _worker(db, tmp_path)
    with pytest.raises(_StopAfterTrim):
        worker.plan()

    with closing(sqlite3.connect(str(db))) as conn:
        active = conn.execute(
            "SELECT COUNT(*) FROM learning_jobs WHERE kind='segment_repair' "
            "AND status IN ('queued','retry','running')"
        ).fetchone()[0]
        running = conn.execute(
            "SELECT COUNT(*) FROM learning_jobs WHERE kind='segment_repair' AND status='running'"
        ).fetchone()[0]
        kept_ids = [r[0] for r in conn.execute(
            "SELECT id FROM learning_jobs WHERE kind='segment_repair' AND status IN ('queued','retry') "
            "ORDER BY id"
        ).fetchall()]
        superseded = conn.execute(
            "SELECT COUNT(*) FROM learning_jobs WHERE kind='segment_repair' AND status='superseded' "
            "AND last_error='queue_depth_cap_trim'"
        ).fetchone()[0]
        other_queued = conn.execute(
            "SELECT COUNT(*) FROM learning_jobs WHERE kind='market_research' AND status='queued'"
        ).fetchone()[0]

    assert active == cap
    assert running == n_running
    assert kept_ids == [f'seg_{i:04d}' for i in range(cap - n_running)]
    assert superseded == n_queued - (cap - n_running)
    assert other_queued == 13


def test_plan_trim_is_idempotent_and_enqueue_respects_cap(tmp_path, monkeypatch):
    cap = int(QUEUE_DEPTH_CAPS['segment_repair'])
    db = tmp_path / 'engine.sqlite3'
    _seed(db, n_queued=cap * 3, n_running=0, n_other=0)

    monkeypatch.setattr(LearningWorker, 'plan_supreme_system_audit', _raise_stop)
    worker = _worker(db, tmp_path)
    for _ in range(2):
        with pytest.raises(_StopAfterTrim):
            worker.plan()

    with closing(sqlite3.connect(str(db))) as conn:
        snapshot = sorted(conn.execute(
            "SELECT id, status FROM learning_jobs WHERE kind='segment_repair'"
        ).fetchall())
        worker.enqueue('segment_repair', 'brand-new-segment-key', payload={'segment': 'X'}, conn=conn)
        conn.commit()
        active = conn.execute(
            "SELECT COUNT(*) FROM learning_jobs WHERE kind='segment_repair' "
            "AND status IN ('queued','retry','running')"
        ).fetchone()[0]
        after = sorted(conn.execute(
            "SELECT id, status FROM learning_jobs WHERE kind='segment_repair'"
        ).fetchall())

    assert active == cap
    assert after == snapshot
