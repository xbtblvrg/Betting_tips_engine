import sqlite3
from contextlib import contextmanager

from betting_engine import learning
from betting_engine.learning import LearningWorker, QUEUE_DEPTH_CAPS


class _SqliteStore:
    def __init__(self, path):
        self.path = str(path)

    @contextmanager
    def db(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        finally:
            c.close()


def _active(store, kind):
    with store.db() as c:
        return c.execute(
            "SELECT COUNT(*) FROM learning_jobs WHERE kind=? AND status IN ('queued','retry','running')",
            (kind,),
        ).fetchone()[0]


def _worker(tmp_path):
    store = _SqliteStore(tmp_path / 'engine.sqlite3')
    return LearningWorker(store=store, data_dir=tmp_path / 'data'), store


def test_segment_repair_queue_depth_is_bounded(tmp_path):
    worker, store = _worker(tmp_path)
    cap = QUEUE_DEPTH_CAPS['segment_repair']
    ids = [worker.enqueue('segment_repair', f'NBA|full_game|totals:{i}', payload={'segment': f'S{i}'}, league='NBA')
           for i in range(251)]
    assert len(set(ids)) == 251  # ids remain deterministic and distinct
    assert _active(store, 'segment_repair') == cap


def test_conn_path_is_also_bounded(tmp_path):
    worker, store = _worker(tmp_path)
    cap = QUEUE_DEPTH_CAPS['segment_repair']
    with store.db() as c:
        for i in range(cap + 30):
            worker.enqueue('segment_repair', f'k{i}', league='NHL', conn=c)
    assert _active(store, 'segment_repair') == cap


def test_capacity_frees_after_completion_and_other_kinds_unaffected(tmp_path):
    worker, store = _worker(tmp_path)
    cap = QUEUE_DEPTH_CAPS['segment_repair']
    for i in range(cap + 10):
        worker.enqueue('segment_repair', f'a{i}', league='NFL')
    with store.db() as c:
        c.execute("UPDATE learning_jobs SET status='completed' WHERE id IN (SELECT id FROM learning_jobs WHERE kind='segment_repair' LIMIT 5)")
    for i in range(20):
        worker.enqueue('segment_repair', f'b{i}', league='NFL')
    assert _active(store, 'segment_repair') == cap

    for i in range(cap + 25):
        worker.enqueue('market_research', f'm{i}', league='EPL')
    assert _active(store, 'market_research') == cap + 25


def test_existing_id_and_non_active_status_not_blocked(tmp_path):
    worker, store = _worker(tmp_path)
    cap = QUEUE_DEPTH_CAPS['segment_repair']
    first = worker.enqueue('segment_repair', 'x0', league='NBA')
    for i in range(1, cap + 5):
        worker.enqueue('segment_repair', f'x{i}', league='NBA')
    assert worker.enqueue('segment_repair', 'x0', league='NBA') == first
    parked = worker.enqueue('segment_repair', 'parked', league='NBA', status='needs_implementation')
    with store.db() as c:
        row = c.execute('SELECT status FROM learning_jobs WHERE id=?', (parked,)).fetchone()
    assert row is not None and row[0] == 'needs_implementation'
    assert learning._queue_depth_cap_reached is not None
