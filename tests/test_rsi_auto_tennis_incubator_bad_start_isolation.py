import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import betting_engine.tennis_results as tr


def _make_incubator(path):
    with closing(sqlite3.connect(str(path))) as conn:
        conn.execute(
            "CREATE TABLE incubated_wagers (id INTEGER PRIMARY KEY, game_id TEXT, fixture_id TEXT, league TEXT, "
            "status TEXT, metadata TEXT, selection TEXT, side TEXT, family TEXT)"
        )
        # Poison row first so a non-isolated failure would abort enumeration before the good row.
        conn.execute(
            "INSERT INTO incubated_wagers (game_id, fixture_id, league, status, metadata, selection, side, family) "
            "VALUES ('bad-gid', '', 'ATP', 'open', '{}', 'home', 'home', 'moneyline')"
        )
        conn.execute(
            "INSERT INTO incubated_wagers (game_id, fixture_id, league, status, metadata, selection, side, family) "
            "VALUES ('good-gid', '', 'ATP', 'open', '{}', 'home', 'home', 'moneyline')"
        )
        conn.commit()


def _game(gid, start):
    return SimpleNamespace(
        id=gid, league='ATP', state='pre', context={}, home='Alpha One', away='Beta Two',
        start=start, source='', fetched_at='',
    )


def test_malformed_start_does_not_strand_other_tennis_incubator_wagers(tmp_path, monkeypatch):
    _make_incubator(tmp_path / 'shadow_incubator.sqlite3')
    good_start_dt = datetime.now(timezone.utc) - timedelta(days=2)
    good_start = good_start_dt.isoformat()
    games = [_game('bad-gid', 'BAD-START'), _game('good-gid', good_start)]

    real_parse = tr.parse_time

    def fake_parse(value):
        if value == 'BAD-START':
            raise AttributeError('malformed start')
        return real_parse(value)

    captured = {}

    def fake_te(days=None, **_kw):
        captured['days'] = days
        return []

    monkeypatch.setattr(tr, 'parse_time', fake_parse)
    monkeypatch.setattr(tr, 'fetch_espn_tennis_competitions', lambda *a, **k: [])
    monkeypatch.setattr(tr, 'fetch_tennisexplorer_results', fake_te)
    monkeypatch.setattr(tr, 'load_archive', lambda *a, **k: {})

    tr.recover_pending_tennis(games, [], [], data_dir=tmp_path)

    # The good wager must reach the result-fetch stage despite the poison row.
    assert 'days' in captured, 'tennis incubator enumeration aborted before result fetch'
    assert captured['days'] is not None
    assert good_start_dt.date() in set(captured['days'])


def test_datetime_typed_start_is_normalised_and_recovered(tmp_path, monkeypatch):
    _make_incubator(tmp_path / 'shadow_incubator.sqlite3')
    start_dt = datetime.now(timezone.utc) - timedelta(days=3)
    games = [_game('bad-gid', start_dt), _game('good-gid', start_dt.isoformat())]

    captured = {}

    def fake_te(days=None, **_kw):
        captured['days'] = days
        return []

    monkeypatch.setattr(tr, 'fetch_espn_tennis_competitions', lambda *a, **k: [])
    monkeypatch.setattr(tr, 'fetch_tennisexplorer_results', fake_te)
    monkeypatch.setattr(tr, 'load_archive', lambda *a, **k: {})

    tr.recover_pending_tennis(games, [], [], data_dir=tmp_path)

    assert captured.get('days') is not None
    assert start_dt.date() in set(captured['days'])
