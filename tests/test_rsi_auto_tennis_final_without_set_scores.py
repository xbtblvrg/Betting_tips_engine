import json
import sqlite3
from datetime import timedelta

from betting_engine import tennis_results as tr
from betting_engine.domain import Game, utcnow


HOME = 'Jannik Sinner'
AWAY = 'Carlos Alcaraz'


def _make_incubator(tmp_path, gid):
    db = tmp_path / 'shadow_incubator.sqlite3'
    conn = sqlite3.connect(str(db))
    conn.execute(
        'CREATE TABLE incubated_wagers (game_id TEXT, fixture_id TEXT, league TEXT, status TEXT, '
        'metadata TEXT, selection TEXT, side TEXT, family TEXT)'
    )
    conn.execute(
        'INSERT INTO incubated_wagers VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (gid, '', 'ATP', 'open', json.dumps({'home': HOME, 'away': AWAY}), 'Over 2.5', 'over', 'tennis_sets'),
    )
    conn.commit()
    conn.close()


def _game(gid, start, context):
    return Game(
        id=gid, league='ATP', start=start, home=HOME, away=AWAY,
        home_id=f'{gid}:A', away_id=f'{gid}:B', home_abbr='JAN', away_abbr='CAR',
        state='final', season=utcnow().year, home_score=2.0, away_score=0.0,
        neutral=True, game_type='regular', source='schedule', fetched_at=utcnow().isoformat(),
        context=context,
    )


def test_feed_final_without_set_scores_is_recovered(tmp_path, monkeypatch):
    gid = 'ATP:rsi-final-no-sets'
    start = (utcnow() - timedelta(hours=10)).isoformat()
    _make_incubator(tmp_path, gid)
    game = _game(gid, start, {})
    te_row = {
        'source': 'tennisexplorer', 'league': 'ATP', 'p1': HOME, 'p2': AWAY,
        'sets1': 2, 'sets2': 0, 'games1': 12, 'games2': 7,
        'set_scores': [(6, 4), (6, 3)], 'url': 'https://example.invalid/m', 'is_walkover': False,
    }
    monkeypatch.setattr(tr, 'fetch_espn_tennis_competitions', lambda *a, **k: [])
    monkeypatch.setattr(tr, 'fetch_tennisexplorer_results', lambda *a, **k: [te_row])

    games, status = tr.recover_pending_tennis([game], [], [], data_dir=tmp_path)

    out = {g.id: g for g in games}[gid]
    assert out.state == 'final'
    assert out.context.get('set_scores'), 'final without set scores must be enriched with verified set scores'
    assert out.context.get('sets_home') == 2 and out.context.get('sets_away') == 0
    assert out.context.get('official_result', {}).get('basis') == 'verified_official_tennis_scores'


def test_final_with_verified_set_scores_is_not_requeued(tmp_path, monkeypatch):
    gid = 'ATP:rsi-final-with-sets'
    start = (utcnow() - timedelta(hours=10)).isoformat()
    _make_incubator(tmp_path, gid)
    game = _game(gid, start, {'set_scores': [(6, 4), (6, 3)], 'tennis': True})

    def _boom(*a, **k):
        raise AssertionError('network fetch must not run for already verified finals')

    monkeypatch.setattr(tr, 'fetch_espn_tennis_competitions', _boom)
    monkeypatch.setattr(tr, 'fetch_tennisexplorer_results', _boom)

    games, status = tr.recover_pending_tennis([game], [], [], data_dir=tmp_path)

    assert status.get('pending_count') == 0
    assert {g.id: g for g in games}[gid].context['set_scores'] == [(6, 4), (6, 3)]
