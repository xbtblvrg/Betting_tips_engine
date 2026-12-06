"""Regression: open tennis incubated wagers must be recovered after the fixture
has dropped off the rolling pre-match schedule (overdue_unsettled_wagers)."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from betting_engine import tennis_results as tr

HOME = 'Jannik Sinner'
AWAY = 'Carlos Alcaraz'
GID = 'ATP:offschedule-1'

COLS = ('id', 'fixture_id', 'game_id', 'league', 'scope', 'family', 'sub_family',
        'selection', 'side', 'status', 'metadata', 'captured_at')


def _iso(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def _make_db(data_dir, rows):
    db = data_dir / 'shadow_incubator.sqlite3'
    with closing(sqlite3.connect(db)) as conn:
        conn.execute('CREATE TABLE incubated_wagers (' + ', '.join(c + ' TEXT' for c in COLS) + ')')
        conn.executemany('INSERT INTO incubated_wagers VALUES (' + ','.join('?' * len(COLS)) + ')', rows)
        conn.commit()


def _row(wid, gid, family, selection, side, meta, status='open'):
    return (wid, gid, gid, 'ATP', 'full_game', family, family, selection, side, status,
            json.dumps(meta) if meta is not None else None, _iso(-30))


@pytest.fixture
def fetch_stubs(monkeypatch):
    calls = {'te': 0}

    def _te(*a, **k):
        calls['te'] += 1
        return [{
            'source': 'tennisexplorer', 'league': 'ATP', 'p1': HOME, 'p2': AWAY,
            'w1': True, 'w2': False, 'sets1': 2, 'sets2': 0, 'games1': 12, 'games2': 7,
            'set_scores': [(6, 4), (6, 3)], 'url': 'https://example.invalid/match',
        }]

    monkeypatch.setattr(tr, 'fetch_espn_tennis_competitions', lambda *a, **k: [])
    monkeypatch.setattr(tr, 'fetch_tennisexplorer_results', _te)
    return calls


def test_offschedule_wager_recovered_from_metadata_identity(tmp_path, fetch_stubs):
    _make_db(tmp_path, [_row('w1', GID, 'totals', 'Over 22.5', 'over',
                             {'home': HOME, 'away': AWAY, 'start': _iso(-10)})])
    games, status = tr.recover_pending_tennis([], [], [], data_dir=tmp_path)
    assert status['pending_count'] == 1
    assert status['recovered_games'] == 1
    g = {x.id: x for x in games}[GID]
    assert g.state == 'final'
    assert (g.home, g.away) == (HOME, AWAY)
    assert (g.home_score, g.away_score) == (12.0, 7.0)
    assert g.context['sets_home'] == 2 and g.context['sets_away'] == 0


def test_names_from_moneyline_selections_with_metadata_start(tmp_path, fetch_stubs):
    start = _iso(-9)
    _make_db(tmp_path, [
        _row('w1', GID, 'moneyline', HOME, 'home', {'start': start}),
        _row('w2', GID, 'moneyline', AWAY, 'away', {'start': start}),
    ])
    games, status = tr.recover_pending_tennis([], [], [], data_dir=tmp_path)
    assert status['recovered_games'] == 1
    g = {x.id: x for x in games}[GID]
    assert (g.home, g.away) == (HOME, AWAY)
    assert g.state == 'final'


def test_fail_closed_for_future_unidentified_startless_or_settled(tmp_path, fetch_stubs):
    _make_db(tmp_path, [
        _row('w1', 'ATP:f', 'moneyline', HOME, 'home', {'home': HOME, 'away': AWAY, 'start': _iso(5)}),
        _row('w2', 'ATP:n', 'totals', 'Over 22.5', 'over', {'start': _iso(-9)}),
        _row('w3', 'ATP:r', 'moneyline', HOME, 'home', {'home': HOME, 'away': AWAY}),
        _row('w4', 'ATP:s', 'moneyline', HOME, 'home', {'home': HOME, 'away': AWAY, 'start': _iso(-9)}, status='won'),
        _row('w5', 'ATP:d', 'moneyline', HOME, 'home', {'home': HOME, 'away': HOME.upper(), 'start': _iso(-9)}),
    ])
    games, status = tr.recover_pending_tennis([], [], [], data_dir=tmp_path)
    assert status['pending_count'] == 0
    assert status['recovered_games'] == 0
    assert fetch_stubs['te'] == 0
    assert games == []


def test_unverified_result_keeps_fixture_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(tr, 'fetch_espn_tennis_competitions', lambda *a, **k: [])
    monkeypatch.setattr(tr, 'fetch_tennisexplorer_results', lambda *a, **k: [])
    _make_db(tmp_path, [_row('w1', GID, 'moneyline', HOME, 'home',
                             {'home': HOME, 'away': AWAY, 'start': _iso(-10)})])
    games, status = tr.recover_pending_tennis([], [], [], data_dir=tmp_path)
    assert status['pending_count'] == 1
    assert status['recovered_games'] == 0
    assert status['unresolved_count'] == 1
    assert games == []
