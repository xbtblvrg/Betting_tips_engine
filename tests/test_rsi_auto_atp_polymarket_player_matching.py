from types import SimpleNamespace

from betting_engine.markets import match_event, parse_market

START = '2026-12-10T12:00:00+00:00'


def _game(gid, league, home, away, home_abbr='', away_abbr=''):
    return SimpleNamespace(id=gid, league=league, home=home, away=away, home_abbr=home_abbr,
                           away_abbr=away_abbr, start=START, state='scheduled')


def _event(home, away):
    return {'id': 'e1', 'slug': 'evt', 'title': f'{home} vs. {away}', 'startTime': START,
            'teams': [{'ordering': 'home', 'name': home}, {'ordering': 'away', 'name': away}]}


def _moneyline(outcomes):
    return {'id': 'm1', 'conditionId': 'c1', 'question': 'Match winner', 'description': '',
            'outcomes': outcomes, 'clobTokenIds': ['t1', 't2'], 'active': True, 'closed': False,
            'acceptingOrders': True, 'sportsMarketType': 'moneyline', 'feesEnabled': False}


def test_atp_event_matches_schedule_with_initial_convention():
    target = _game('g1', 'ATP', 'Djokovic N.', 'Sinner J.')
    other = _game('g2', 'ATP', 'Alcaraz C.', 'Zverev A.')
    assert match_event(_event('Novak Djokovic', 'Jannik Sinner'), [other, target], 'ATP') is target


def test_atp_event_matches_schedule_with_comma_convention():
    target = _game('g3', 'ATP', 'Alcaraz, Carlos', 'Zverev, Alexander')
    assert match_event(_event('Carlos Alcaraz', 'Alexander Zverev'), [target], 'ATP') is target


def test_atp_swapped_ordering_does_not_match():
    target = _game('g1', 'ATP', 'Djokovic N.', 'Sinner J.')
    assert match_event(_event('Jannik Sinner', 'Novak Djokovic'), [target], 'ATP') is None


def test_atp_moneyline_outcomes_map_to_sides():
    g = _game('g1', 'ATP', 'Djokovic N.', 'Sinner J.')
    markets, error = parse_market(_event('Novak Djokovic', 'Jannik Sinner'),
                                  _moneyline(['Jannik Sinner', 'Novak Djokovic']), g, START)
    assert error is None
    assert [m.side for m in markets] == ['away', 'home']
    assert [m.selection for m in markets] == ['Sinner J.', 'Djokovic N.']


def test_atp_label_naming_both_players_is_rejected():
    g = _game('g1', 'ATP', 'Djokovic N.', 'Sinner J.')
    markets, error = parse_market(_event('Novak Djokovic', 'Jannik Sinner'),
                                  _moneyline(['Djokovic Sinner', 'Jannik Sinner']), g, START)
    assert markets == [] and error == 'unmatched_outcome'


def test_atp_unknown_player_label_is_rejected():
    g = _game('g1', 'ATP', 'Djokovic N.', 'Sinner J.')
    markets, error = parse_market(_event('Novak Djokovic', 'Jannik Sinner'),
                                  _moneyline(['Roger Federer', 'Jannik Sinner']), g, START)
    assert markets == [] and error == 'unmatched_outcome'


def test_team_sport_matching_unchanged():
    g = _game('n1', 'NBA', 'Los Angeles Lakers', 'Boston Celtics', 'LAL', 'BOS')
    assert match_event(_event('Lakers', 'Celtics'), [g], 'NBA') is g
    markets, error = parse_market(_event('Lakers', 'Celtics'), _moneyline(['Lakers', 'Celtics']), g, START)
    assert error is None and [m.side for m in markets] == ['home', 'away']
    # Tennis-style token overlap must not loosen team-sport matching.
    assert match_event(_event('Los Angeles Clippers', 'Celtics'), [g], 'NBA') is None
