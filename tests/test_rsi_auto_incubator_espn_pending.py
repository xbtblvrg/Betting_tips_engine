import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from betting_engine.engine import _incubator_espn_pending_tips  # noqa: E402

LEAGUES = {'NBA': 'basketball/nba', 'EPL': 'soccer/eng.1'}


def _make_db(path, rows):
    with sqlite3.connect(path) as c:
        c.execute('CREATE TABLE incubated_wagers (id INTEGER PRIMARY KEY, game_id TEXT, fixture_id TEXT, league TEXT, scope TEXT, status TEXT, metadata TEXT)')
        c.executemany('INSERT INTO incubated_wagers (game_id, fixture_id, league, scope, status, metadata) VALUES (?,?,?,?,?,?)', rows)


def test_schedule_absent_started_wagers_are_recovered_fail_closed(tmp_path):
    now = datetime.now(timezone.utc)
    past = (now - timedelta(hours=10)).isoformat()
    future = (now + timedelta(hours=10)).isoformat()
    db = tmp_path / 'shadow_incubator.sqlite3'
    _make_db(db, [
        ('nba:absent', None, 'nba ', 'full_game', 'open', json.dumps({'game': {'home_team': 'Hawks', 'away_team': 'Bulls', 'commence_time': past}})),
        ('', 'epl:fx1', 'EPL', 'full_game', 'open', json.dumps({'home': 'Arsenal', 'away': 'Chelsea', 'start': past})),
        ('nba:future', None, 'NBA', 'full_game', 'open', json.dumps({'home': 'A', 'away': 'B', 'start': future})),
        ('nba:noaway', None, 'NBA', 'full_game', 'open', json.dumps({'home': 'A', 'start': past})),
        ('nba:tracked', None, 'NBA', 'full_game', 'open', json.dumps({'home': 'A', 'away': 'B', 'start': past})),
        ('nba:final', None, 'NBA', 'full_game', 'open', '{}'),
        ('nba:scoped', None, 'NBA', 'half_1', 'open', '{}'),
        ('atp:x', None, 'ATP', 'full_game', 'open', json.dumps({'home': 'A', 'away': 'B', 'start': past})),
        ('nba:settled', None, 'NBA', 'full_game', 'won', json.dumps({'home': 'A', 'away': 'B', 'start': past})),
    ])
    games = {
        'nba:final': SimpleNamespace(home='Knicks', away='Nets', start=past, context={}),
        'nba:scoped': SimpleNamespace(home='Heat', away='Magic', start=past, context={}),
    }
    open_ids = {'nba:tracked'}
    tips = _incubator_espn_pending_tips(db, games, open_ids, {'nba:final', 'nba:scoped'}, LEAGUES, now)
    by_id = {t['payload']['game_id']: t['payload'] for t in tips}
    assert set(by_id) == {'nba:absent', 'epl:fx1', 'nba:scoped'}
    assert by_id['nba:absent']['league'] == 'NBA'
    assert (by_id['nba:absent']['home'], by_id['nba:absent']['away']) == ('Hawks', 'Bulls')
    assert by_id['epl:fx1']['home'] == 'Arsenal'
    assert by_id['nba:scoped']['home'] == 'Heat'
    assert all(t['status'] == 'open' and t['payload']['requires_scoped_scores'] for t in tips)
    assert {'nba:absent', 'epl:fx1', 'nba:scoped'} <= open_ids


def test_fallback_cap_and_missing_db(tmp_path):
    now = datetime.now(timezone.utc)
    past = (now - timedelta(hours=8)).isoformat()
    db = tmp_path / 'inc.sqlite3'
    _make_db(db, [(f'nba:g{i}', None, 'NBA', 'full_game', 'open', json.dumps({'home': f'H{i}', 'away': f'A{i}', 'start': past})) for i in range(5)])
    assert len(_incubator_espn_pending_tips(db, {}, set(), set(), LEAGUES, now, max_fallback=3)) == 3
    assert _incubator_espn_pending_tips(tmp_path / 'missing.sqlite3', {}, set(), set(), LEAGUES, now) == []
