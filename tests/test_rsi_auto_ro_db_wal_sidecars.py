import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from betting_engine.storage import Store


def _drop_sidecars(db_path):
    for suffix in ('-wal', '-shm'):
        p = Path(str(db_path) + suffix)
        if p.exists():
            p.unlink()


def _make_store_without_sidecars(tmp_path):
    db_path = tmp_path / 'engine.sqlite3'
    store = Store(db_path)
    with store.db() as c:
        c.execute("INSERT OR REPLACE INTO kv VALUES ('rsi_probe','42')")
    # Simulate the state after the last writer closed: WAL fully checkpointed
    # and the -wal/-shm sidecars removed from disk.
    with closing(sqlite3.connect(str(db_path))) as raw:
        assert raw.execute('PRAGMA journal_mode').fetchone()[0].lower() == 'wal'
        raw.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    _drop_sidecars(db_path)
    assert not Path(str(db_path) + '-shm').exists()
    return store, db_path


def test_ro_db_reads_when_wal_sidecars_are_missing(tmp_path):
    store, db_path = _make_store_without_sidecars(tmp_path)
    with store.ro_db() as c:
        row = c.execute("SELECT value FROM kv WHERE key='rsi_probe'").fetchone()
        assert row is not None and row['value'] == '42'
        # The reader must be able to recreate the shared-memory sidecar itself;
        # a mode=ro handle cannot, which is what produced CANTOPEN in production.
        assert Path(str(db_path) + '-shm').exists()
    # Repeated reads across sidecar churn keep working.
    _drop_sidecars(db_path)
    with store.ro_db() as c:
        assert c.execute("SELECT value FROM kv WHERE key='rsi_probe'").fetchone()['value'] == '42'


def test_ro_db_still_rejects_writes(tmp_path):
    store, _ = _make_store_without_sidecars(tmp_path)
    with pytest.raises(sqlite3.OperationalError):
        with store.ro_db() as c:
            c.execute("INSERT INTO kv VALUES ('rsi_write','x')")
    with store.ro_db() as c:
        assert c.execute("SELECT 1 FROM kv WHERE key='rsi_write'").fetchone() is None
