import json
from datetime import timedelta
from types import SimpleNamespace

from betting_engine import markets
from betting_engine.domain import utcnow
from betting_engine.stake_api import college_league


def test_ncaaw_is_in_supported_universe():
    assert 'NCAAW' in markets.SUPPORTED_MODEL_LEAGUES
    # Prior contents preserved.
    for league in ('LALIGA', 'BUNDESLIGA', 'SERIEA', 'CHALLENGER'):
        assert league in markets.SUPPORTED_MODEL_LEAGUES


def test_college_league_classification():
    assert college_league('basketball', {'name': 'NCAA Women', 'slug': 'ncaa-women-regular-season'}) == 'NCAAW'
    assert college_league('basketball', {'name': 'NCAAW', 'slug': 'ncaaw'}) == 'NCAAW'
    assert college_league('basketball', {'name': 'NCAAW Regular Season', 'slug': 'ncaaw-regular-season'}) == 'NCAAW'
    assert college_league('basketball', {'name': 'NCAA Regular Season', 'slug': 'ncaa-regular-season'}) == 'NCAAM'
    assert college_league('american-football', {'name': 'NCAA', 'slug': 'ncaa-regular'}) == 'NCAAF'
    assert college_league('basketball', {'name': 'NBA', 'slug': 'nba'}) is None


class _FakeFetcher:
    def __init__(self, sport_code, event):
        self.sport_code = sport_code
        self.event = event
        self.event_calls = 0

    def json(self, url, ttl):
        meta = {'fetched_at': utcnow().isoformat()}
        if url.endswith('/sports'):
            return [{'sport': self.sport_code, 'series': '77'}], meta
        if '/events?' in url:
            self.event_calls += 1
            return ([self.event] if 'offset=0' in url else []), meta
        raise AssertionError(url)


def _fixture():
    start = (utcnow() + timedelta(hours=5)).replace(microsecond=0)
    iso = start.isoformat()
    home, away = 'Connecticut Huskies', 'South Carolina Gamecocks'
    game = SimpleNamespace(id='ncaaw-g1', league='NCAAW', start=iso, home=home, home_abbr='UCONN',
                           away=away, away_abbr='SC', state='scheduled')
    event = {
        'id': 'e1', 'slug': 'cwbb-uconn-sc', 'title': f'{away} vs. {home}', 'startTime': iso,
        'teams': [{'ordering': 'home', 'name': home + ' (W)'}, {'ordering': 'away', 'name': away + ' (W)'}],
        'markets': [{
            'id': 'm1', 'active': True, 'closed': False, 'acceptingOrders': True,
            'sportsMarketType': 'moneyline', 'question': f'{away} vs. {home}', 'description': '',
            'outcomes': json.dumps([home + ' (W)', away + ' (W)']), 'clobTokenIds': json.dumps(['t1', 't2']),
            'feesEnabled': False, 'conditionId': 'c1', 'orderMinSize': 5, 'gameStartTime': iso,
        }],
    }
    return game, event


def test_polymarket_discovers_ncaaw_series():
    for code in ('cwbb', 'wcbb'):
        game, event = _fixture()
        fetcher = _FakeFetcher(code, event)
        found, events, issues = markets.Polymarket(fetcher=fetcher).discover([game], horizon=72)
        assert fetcher.event_calls >= 1, code
        assert len(events) == 1 and events[0]['league'] == 'NCAAW', (code, issues)
        assert {m.side for m in found} == {'home', 'away'}, (code, issues)
        assert all(m.league == 'NCAAW' and m.game_id == 'ncaaw-g1' for m in found)
