"""Regression: open tennis incubated wagers keyed by fixture_id or non-canonical league casing
must enter tennis result recovery instead of stalling unsettled."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from betting_engine import tennis_results as tr


def _make_incubator(data_dir, rows):
    db = data_dir / 'shadow_incubator.sqlite3'
    conn = sqlite3.connect(str(db))
    conn.execute(
        'CREATE TABLE incubated_wagers (id INTEGER PRIMARY KEY, game_id TEXT, fixture_id TEXT, league TEXT, '
        'status TEXT, scope TEXT, metadata TEXT, selection TEXT, side TEXT, family TEXT)'
    )
    for r in rows:
        conn.execute(
            'INSERT INTO incubated_wagers (game_id, fixture_id, league, status, scope, metadata, selection, side, family) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            r,
        )
    conn.commit()
    conn.close()


def _stub_io(monkeypatch, te_results):
    monkeypatch.setattr(tr, 'fetch_espn_tennis_competitions', lambda *a, **k: [])
    monkeypatch.setattr(tr, 'fetch_tennisexplorer_results', lambda *a, **k: list(te_results))
    monkeypatch.setattr(tr, 'load_archive', lambda *a, **k: {})
    monkeypatch.setattr(tr, 'save_archive', lambda *a, **k: None)


def _meta(home, away, start):
    return json.dumps({'home': home, 'away': away, 'start': start})


def test_fixture_id_only_tennis_wager_is_recovered(tmp_path, monkeypatch):
    start = (datetime.now(timezone.utc) - timedelta(hours=10)).isoformat()
    home, away = 'Alpha Testplayer', 'Bravo Sampleman'
    fixture = 'ATP:fx-rsi-001'
    _make_incubator(tmp_path, [
        ('', fixture, 'ATP', 'open', 'full_game', _meta(home, away, start), home, 'home', 'moneyline'),
    ])
    _stub_io(monkeypatch, [{
        'source': 'tennisexplorer', 'league': 'ATP', 'p1': home, 'p2': away,
        'sets1': 2, 'sets2': 0, 'games1': 12, 'games2': 7,
        'set_scores': [(6, 3), (6, 4)], 'url': 'https://example.invalid/m', 'is_walkover': False,
    }])

    games, status = tr.recover_pending_tennis([], [], [], data_dir=tmp_path)

    assert status['pending_count'] == 1
    assert status['recovered_games'] == 1
    by_id = {g.id: g for g in games}
    assert fixture in by_id
    g = by_id[fixture]
    assert g.state == 'final'
    assert g.home == home and g.away == away
    assert g.context['sets_home'] == 2 and g.context['sets_away'] == 0


def test_lowercase_league_tennis_wager_enters_pending(tmp_path, monkeypatch):
    start = (datetime.now(timezone.utc) - timedelta(hours=8)).isoformat()
    _make_incubator(tmp_path, [
        ('WTA:g-rsi-002', '', 'wta', 'open', 'full_game', _meta('Charlie One', 'Delta Two', start), 'Charlie One', 'home', 'moneyline'),
    ])
    _stub_io(monkeypatch, [])

    _, status = tr.recover_pending_tennis([], [], [], data_dir=tmp_path)

    assert status['pending_count'] == 1
    assert status['recovered_games'] == 0


def test_future_or_settled_rows_remain_excluded(tmp_path, monkeypatch):
    future = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
    past = (datetime.now(timezone.utc) - timedelta(hours=9)).isoformat()
    _make_incubator(tmp_path, [
        ('', 'ATP:fx-future', 'ATP', 'open', 'full_game', _meta('Echo A', 'Foxtrot B', future), 'Echo A', 'home', 'moneyline'),
        ('', 'ATP:fx-settled', 'ATP', 'settled', 'full_game', _meta('Golf C', 'Hotel D', past), 'Golf C', 'home', 'moneyline'),
        ('', '', 'ATP', 'open', 'full_game', _meta('India E', 'Juliet F', past), 'India E', 'home', 'moneyline'),
    ])
    _stub_io(monkeypatch, [])

    _, status = tr.recover_pending_tennis([], [], [], data_dir=tmp_path)

    assert status['pending_count'] == 0
