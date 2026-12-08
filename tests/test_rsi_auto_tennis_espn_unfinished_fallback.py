from betting_engine import tennis_results as tr


GID = 'atp:rsi-auto-1'


def _bet():
    return {
        'status': 'open',
        'payload': {
            'league': 'ATP',
            'game_id': GID,
            'home': 'Alpha Player',
            'away': 'Beta Player',
            'start': '2026-01-01T10:00:00+00:00',
        },
    }


def _espn_comp(w1, w2):
    return [{
        'league': 'ATP', 'p1': 'Alpha Player', 'p2': 'Beta Player',
        'w1': w1, 'w2': w2, 'c1': 'c1', 'c2': 'c2', 'url': 'https://espn.example/x',
    }]


def _te_final():
    return [{
        'source': 'tennisexplorer', 'league': 'ATP', 'p1': 'Alpha Player', 'p2': 'Beta Player',
        'sets1': 2, 'sets2': 0, 'games1': 12, 'games2': 7,
        'set_scores': [(6, 3), (6, 4)], 'url': 'https://te.example/m',
    }]


def _find(games):
    return next((g for g in games if g.id == GID), None)


def test_unfinished_espn_match_falls_back_to_tennisexplorer(monkeypatch):
    assert 'ATP' in tr.TENNIS_LEAGUES
    monkeypatch.setattr(tr, 'fetch_espn_tennis_competitions', lambda *a, **k: _espn_comp(False, False))
    monkeypatch.setattr(tr, 'fetch_espn_linescores', lambda *a, **k: (0, 0, 0, 0, []))
    monkeypatch.setattr(tr, 'fetch_tennisexplorer_results', lambda *a, **k: _te_final())
    games, _status = tr.recover_pending_tennis([], [_bet()], [], data_dir=None)
    g = _find(games)
    assert g is not None, 'pending tennis game must be recovered via TennisExplorer'
    assert g.state == 'final'
    assert g.home_score == 12.0 and g.away_score == 7.0
    assert g.context['sets_home'] == 2 and g.context['sets_away'] == 0


def test_in_progress_espn_match_is_not_marked_final(monkeypatch):
    monkeypatch.setattr(tr, 'fetch_espn_tennis_competitions', lambda *a, **k: _espn_comp(False, False))
    monkeypatch.setattr(tr, 'fetch_espn_linescores', lambda *a, **k: (1, 0, 6, 3, [(6, 3)]))
    monkeypatch.setattr(tr, 'fetch_tennisexplorer_results', lambda *a, **k: [])
    games, _status = tr.recover_pending_tennis([], [_bet()], [], data_dir=None)
    g = _find(games)
    assert g is None or g.state != 'final'


def test_completed_espn_match_still_recovered(monkeypatch):
    monkeypatch.setattr(tr, 'fetch_espn_tennis_competitions', lambda *a, **k: _espn_comp(True, False))
    monkeypatch.setattr(tr, 'fetch_espn_linescores', lambda *a, **k: (2, 1, 16, 14, [(6, 4), (4, 6), (6, 4)]))
    monkeypatch.setattr(tr, 'fetch_tennisexplorer_results', lambda *a, **k: [])
    games, _status = tr.recover_pending_tennis([], [_bet()], [], data_dir=None)
    g = _find(games)
    assert g is not None and g.state == 'final'
    assert g.context['sets_home'] == 2 and g.context['sets_away'] == 1
    assert g.home_score == 16.0 and g.away_score == 14.0
