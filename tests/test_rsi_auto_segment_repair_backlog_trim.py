import sqlite3

from betting_engine import learning
from betting_engine.learning import (
    QUEUE_DEPTH_CAPS,
    _queue_depth_cap_reached,
    _trim_queue_depth_overflow,
)


def _conn():
    c = sqlite3.connect(':memory:')
    c.execute(
        'CREATE TABLE learning_jobs(id TEXT PRIMARY KEY, kind TEXT NOT NULL, league TEXT, '
        'status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, '
        'next_attempt TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, payload TEXT NOT NULL, '
        'result TEXT, last_error TEXT)'
    )
    return c


def _ins(c, jid, kind, status, idx):
    ts = f'2026-12-01T00:{idx // 60:02d}:{idx % 60:02d}+00:00'
    c.execute(
        'INSERT INTO learning_jobs(id,kind,league,status,created_at,updated_at,next_attempt,payload) '
        'VALUES (?,?,?,?,?,?,?,?)',
        (jid, kind, 'NBA', status, ts, ts, ts, '{}'),
    )


def _count(c, kind, statuses):
    ph = ','.join('?' for _ in statuses)
    return c.execute(
        f'SELECT COUNT(*) FROM learning_jobs WHERE kind=? AND status IN ({ph})', (kind, *statuses)
    ).fetchone()[0]


def test_existing_backlog_is_trimmed_to_cap_fifo_and_running_untouched():
    cap = QUEUE_DEPTH_CAPS['segment_repair']
    c = _conn()
    idx = 0
    for i in range(3):
        _ins(c, f'run{i:03d}', 'segment_repair', 'running', idx); idx += 1
    for i in range(350):
        _ins(c, f'q{i:03d}', 'segment_repair', 'queued', idx); idx += 1
    for i in range(8):
        _ins(c, f'r{i:03d}', 'segment_repair', 'retry', idx); idx += 1
    for i in range(20):
        _ins(c, f'other{i:03d}', 'market_research', 'queued', idx); idx += 1

    trimmed = _trim_queue_depth_overflow(c, '2026-12-12T00:00:00+00:00')

    assert trimmed == 358 - (cap - 3)
    assert _count(c, 'segment_repair', ('queued', 'retry', 'running')) == cap
    assert _count(c, 'segment_repair', ('running',)) == 3
    assert _count(c, 'market_research', ('queued',)) == 20
    kept = [r[0] for r in c.execute(
        "SELECT id FROM learning_jobs WHERE kind='segment_repair' AND status='queued' ORDER BY created_at"
    ).fetchall()]
    assert kept == [f'q{i:03d}' for i in range(cap - 3)]
    reasons = {r[0] for r in c.execute(
        "SELECT last_error FROM learning_jobs WHERE status='superseded'"
    ).fetchall()}
    assert reasons == {'queue_depth_cap_trim'}
    # Idempotent and admission remains closed at the cap.
    assert _trim_queue_depth_overflow(c) == 0
    assert _queue_depth_cap_reached(c, 'segment_repair', 'brand_new_id', 'queued') is True


def test_running_above_cap_supersedes_all_waiting_but_never_running():
    cap = QUEUE_DEPTH_CAPS['segment_repair']
    c = _conn()
    for i in range(cap + 5):
        _ins(c, f'run{i:03d}', 'segment_repair', 'running', i)
    for i in range(4):
        _ins(c, f'q{i:03d}', 'segment_repair', 'queued', cap + 10 + i)
    assert _trim_queue_depth_overflow(c) == 4
    assert _count(c, 'segment_repair', ('running',)) == cap + 5
    assert _count(c, 'segment_repair', ('queued', 'retry')) == 0


def test_under_cap_is_noop():
    c = _conn()
    for i in range(5):
        _ins(c, f'q{i:03d}', 'segment_repair', 'queued', i)
    assert _trim_queue_depth_overflow(c) == 0
    assert _count(c, 'segment_repair', ('queued',)) == 5
    assert hasattr(learning, 'LearningWorker')
