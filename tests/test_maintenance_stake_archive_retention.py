import os
import sqlite3
import time

from betting_engine import maintenance


def _setup(tmp_path, referenced_hash):
    archive = tmp_path / 'stake_api_archive'
    archive.mkdir()
    con = sqlite3.connect(tmp_path / 'engine.sqlite3')
    con.execute('CREATE TABLE system_decisions (family TEXT, tip_id TEXT, issued_at TEXT, payload TEXT, status TEXT, pnl REAL, outcome_evidence TEXT)')
    con.execute('CREATE TABLE bets (id TEXT, payload TEXT)')
    con.execute("INSERT INTO system_decisions VALUES ('f','t','2026-11-01', ?, 'open', NULL, NULL)",
                ('{"source": {"archive": "stake_api_archive/%s.json.gz"}}' % referenced_hash,))
    con.commit(); con.close()
    return archive


def _blob(archive, name, age_days):
    path = archive / (name + '.json.gz')
    path.write_bytes(b'x')
    t = time.time() - age_days * 86400
    os.utime(path, (t, t))
    return path


def test_referenced_old_archive_is_kept_unreferenced_old_is_pruned(tmp_path):
    ref = 'a' * 64
    archive = _setup(tmp_path, ref)
    kept = _blob(archive, ref, 30)
    old = _blob(archive, 'b' * 64, 30)
    fresh = _blob(archive, 'c' * 64, 0)
    maintenance.maintain(tmp_path)
    assert kept.exists() and fresh.exists() and not old.exists()


def test_count_cap_removes_oldest_unreferenced_first(tmp_path, monkeypatch):
    ref = 'a' * 64
    archive = _setup(tmp_path, ref)
    monkeypatch.setattr(maintenance, 'STAKE_ARCHIVE_MAX_FILES', 2)
    referenced = _blob(archive, ref, 3)       # oldest, but referenced
    oldest_free = _blob(archive, 'b' * 64, 2)
    newer = _blob(archive, 'c' * 64, 1)
    newest = _blob(archive, 'd' * 64, 0)
    maintenance.maintain(tmp_path)
    # 4 files, cap 2: the two oldest UNREFERENCED files go; the referenced one stays.
    assert referenced.exists() and newest.exists()
    assert not oldest_free.exists() and not newer.exists()


def test_unreadable_reference_db_disables_pruning(tmp_path, monkeypatch):
    archive = tmp_path / 'stake_api_archive'; archive.mkdir()
    old = _blob(archive, 'b' * 64, 30)
    monkeypatch.setattr(maintenance, '_referenced_stake_archives', lambda db: None)
    maintenance.maintain(tmp_path)
    assert old.exists()
