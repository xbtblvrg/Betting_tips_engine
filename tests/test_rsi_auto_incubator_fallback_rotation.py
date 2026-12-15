import inspect
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import betting_engine.engine as eng


def _make_db(path, n):
    with closing(sqlite3.connect(str(path))) as conn:
        conn.execute(
            'CREATE TABLE incubated_wagers (game_id TEXT, fixture_id TEXT, league TEXT, status TEXT, scope TEXT, metadata TEXT)'
        )
        for i in range(n):
            conn.execute(
                'INSERT INTO incubated_wagers VALUES (?, ?, ?, ?, ?, ?)',
                (f'NBA:g{i:02d}', '', 'NBA', 'open', 'full_game', '{}'),
            )
        conn.commit()


def _call(db, now, kwargs):
    return eng._incubator_espn_pending_tips(db, {}, set(), set(), {'NBA': 'basketball/nba'}, now, **kwargs)


def test_fallback_budget_rotates_across_stranded_fixtures(tmp_path, monkeypatch):
    db = tmp_path / 'shadow_incubator.sqlite3'
    _make_db(db, 20)
    monkeypatch.setattr(
        eng, '_incubator_wager_identity',
        lambda conn, key_expr, gid: ('Home ' + gid, 'Away ' + gid, '2026-12-10T00:00:00+00:00'),
    )
    kwargs = {}
    if 'max_fallback' in inspect.signature(eng._incubator_espn_pending_tips).parameters:
        kwargs['max_fallback'] = 1
    else:
        monkeypatch.setattr(eng, 'max_fallback', 1, raising=False)

    base = datetime(2026, 12, 15, tzinfo=timezone.utc)
    selected = set()
    for i in range(100):
        tips = _call(db, base + timedelta(minutes=15 * i), kwargs)
        # The per-cycle fallback budget is still respected.
        assert len(tips) == 1
        payload = tips[0]['payload']
        assert payload['league'] == 'NBA'
        assert payload['requires_scoped_scores'] is True
        selected.add(payload['game_id'])
    # A fixed key order would starve all but the head fixture; rotation must reach most of them.
    assert len(selected) >= 10


def test_rotation_is_deterministic_for_same_bucket(tmp_path, monkeypatch):
    db = tmp_path / 'shadow_incubator.sqlite3'
    _make_db(db, 20)
    monkeypatch.setattr(
        eng, '_incubator_wager_identity',
        lambda conn, key_expr, gid: ('Home ' + gid, 'Away ' + gid, '2026-12-10T00:00:00+00:00'),
    )
    kwargs = {}
    if 'max_fallback' in inspect.signature(eng._incubator_espn_pending_tips).parameters:
        kwargs['max_fallback'] = 1
    else:
        monkeypatch.setattr(eng, 'max_fallback', 1, raising=False)
    now = datetime(2026, 12, 15, 10, 3, tzinfo=timezone.utc)
    a = _call(db, now, kwargs)
    b = _call(db, now + timedelta(minutes=5), kwargs)
    assert [t['payload']['game_id'] for t in a] == [t['payload']['game_id'] for t in b]


def test_future_start_never_selected(tmp_path, monkeypatch):
    db = tmp_path / 'shadow_incubator.sqlite3'
    _make_db(db, 5)
    monkeypatch.setattr(
        eng, '_incubator_wager_identity',
        lambda conn, key_expr, gid: ('Home ' + gid, 'Away ' + gid, '2027-01-10T00:00:00+00:00'),
    )
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    assert _call(db, now, {}) == []
