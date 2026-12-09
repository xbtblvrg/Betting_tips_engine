from types import SimpleNamespace

from betting_engine.markets import match_event, parse_market

START = '2026-12-10T12:00:00Z'


def _game(gid, league, home='Djokovic N.', away='Alcaraz C.'):
    return SimpleNamespace(id=gid, league=league, start=START, home=home, away=away,
                           home_abbr='', away_abbr='', state='scheduled')


def _event():
    return {
        'id': 'ev1', 'slug': 'djokovic-alcaraz', 'title': 'Djokovic vs Alcaraz', 'startTime': START,
        'teams': [{'ordering': 'home', 'name': 'Novak Djokovic'},
                  {'ordering': 'away', 'name': 'Carlos Alcaraz'}],
        'markets': [],
    }


def test_atp_series_event_binds_to_challenger_schedule_game():
    g = _game('c1', 'CHALLENGER')
    assert match_event(_event(), [g], 'ATP') is g


def test_exact_atp_game_takes_precedence_over_challenger():
    atp = _game('a1', 'ATP')
    ch = _game('c1', 'CHALLENGER')
    assert match_event(_event(), [ch, atp], 'ATP') is atp


def test_wta_series_never_falls_back_to_challenger():
    assert match_event(_event(), [_game('c1', 'CHALLENGER')], 'WTA') is None


def test_unrelated_challenger_players_do_not_match():
    g = _game('c1', 'CHALLENGER', home='Smith J.', away='Jones K.')
    assert match_event(_event(), [g], 'ATP') is None


def test_parsed_markets_carry_challenger_league():
    g = _game('c1', 'CHALLENGER')
    ev = _event()
    assert match_event(ev, [g], 'ATP') is g
    raw = {'id': 'm1', 'active': True, 'closed': False, 'acceptingOrders': True,
           'sportsMarketType': 'moneyline', 'question': 'Djokovic vs Alcaraz', 'description': '',
           'outcomes': ['Novak Djokovic', 'Carlos Alcaraz'], 'clobTokenIds': ['t1', 't2'],
           'feesEnabled': False, 'conditionId': 'c', 'orderMinSize': 1}
    markets, err = parse_market(ev, raw, g, START)
    assert err is None
    assert len(markets) == 2
    assert {m.league for m in markets} == {'CHALLENGER'}
    assert {m.side for m in markets} == {'home', 'away'}
