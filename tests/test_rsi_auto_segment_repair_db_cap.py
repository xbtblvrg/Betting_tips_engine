import sqlite3

import pytest

try:
    from betting_engine import learning as L
except ImportError:  # pragma: no cover - layout fallback
    from src.betting_engine import learning as L

SCHEMA = '''
CREATE TABLE learning_jobs(
  id TEXT PRIMARY KEY,kind TEXT NOT NULL,league TEXT,status TEXT NOT NULL,
  created_at TEXT NOT NULL,updated_at TEXT NOT NULL,next_attempt TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,payload TEXT NOT NULL,result TEXT,last_error TEXT);
'''

CAP = L.QUEUE_DEPTH_CAPS['segment_repair']


def _conn():
    conn = sqlite3.connect(':memory:')
    conn.executescript(SCHEMA)
    L._install_queue_depth_triggers(conn)
    return conn


def _raw_insert(conn, jid, kind='segment_repair', status='queued', ts='2026-12-12T00:00:00'):
    # Mimics bypass writers (watchdog/supervisor style raw upsert), NOT LearningWorker.enqueue.
    conn.execute(
        "INSERT INTO learning_jobs (id, kind, league, status, created_at, updated_at, next_attempt, attempts, payload) "
        "VALUES (?, ?, 'NBA', ?, ?, ?, ?, 0, '{}') "
        "ON CONFLICT(id) DO UPDATE SET status='queued', updated_at=excluded.updated_at",
        (jid, kind, status, ts, ts, ts),
    )


def _active(conn, kind='segment_repair'):
    return conn.execute(
        "SELECT COUNT(*) FROM learning_jobs WHERE kind=? AND status IN ('queued','retry','running')",
        (kind,),
    ).fetchone()[0]


def test_raw_sql_flood_is_capped():
    conn = _conn()
    for i in range(357):
        _raw_insert(conn, f'sr_{i}')
    assert _active(conn) == CAP


def test_other_kinds_unaffected():
    conn = _conn()
    for i in range(CAP + 25):
        _raw_insert(conn, f'pms_{i}', kind='priority_model_synthesis')
    assert _active(conn, 'priority_model_synthesis') == CAP + 25


def test_worker_lifecycle_not_blocked_at_cap():
    conn = _conn()
    for i in range(CAP):
        _raw_insert(conn, f'sr_{i}')
    conn.execute("UPDATE learning_jobs SET status='running' WHERE id='sr_0'")
    assert conn.execute("SELECT status FROM learning_jobs WHERE id='sr_0'").fetchone()[0] == 'running'
    conn.execute("UPDATE learning_jobs SET status='retry' WHERE id='sr_0'")
    assert conn.execute("SELECT status FROM learning_jobs WHERE id='sr_0'").fetchone()[0] == 'retry'
    conn.execute("UPDATE learning_jobs SET status='completed' WHERE id='sr_0'")
    assert _active(conn) == CAP - 1
    # A slot freed -> exactly one new job admitted, the next one ignored.
    _raw_insert(conn, 'sr_new_a')
    _raw_insert(conn, 'sr_new_b')
    ids = {r[0] for r in conn.execute("SELECT id FROM learning_jobs")}
    assert 'sr_new_a' in ids and 'sr_new_b' not in ids
    assert _active(conn) == CAP


def test_revival_of_superseded_blocked_at_cap_but_allowed_below():
    conn = _conn()
    _raw_insert(conn, 'old', status='superseded')
    for i in range(CAP):
        _raw_insert(conn, f'sr_{i}')
    _raw_insert(conn, 'old')  # upsert tries to revive -> blocked
    assert conn.execute("SELECT status FROM learning_jobs WHERE id='old'").fetchone()[0] == 'superseded'
    conn.execute("UPDATE learning_jobs SET status='completed' WHERE id='sr_0'")
    _raw_insert(conn, 'old')
    assert conn.execute("SELECT status FROM learning_jobs WHERE id='old'").fetchone()[0] == 'queued'


def test_trim_still_drains_preexisting_backlog():
    conn = sqlite3.connect(':memory:')
    conn.executescript(SCHEMA)
    for i in range(120):
        _raw_insert(conn, f'sr_{i:03d}', ts=f'2026-12-12T00:{i // 60:02d}:{i % 60:02d}')
    L._install_queue_depth_triggers(conn)
    trimmed = L._trim_queue_depth_overflow(conn, '2026-12-12T01:00:00')
    assert trimmed == 120 - CAP
    assert _active(conn) == CAP
    # Oldest rows are the ones kept (FIFO).
    kept = {r[0] for r in conn.execute("SELECT id FROM learning_jobs WHERE status='queued'")}
    assert kept == {f'sr_{i:03d}' for i in range(CAP)}


def test_trigger_install_is_idempotent():
    conn = _conn()
    L._install_queue_depth_triggers(conn)
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'trg%'")]
    assert len(names) == 2 * len(L.QUEUE_DEPTH_CAPS)
