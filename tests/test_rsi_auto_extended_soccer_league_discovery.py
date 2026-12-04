from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from betting_engine import markets


CASES = [
    ('lal', 'LALIGA', 'Real Madrid', 'Barcelona'),
    ('bun', 'BUNDESLIGA', 'Bayern Munich', 'Borussia Dortmund'),
    ('sea', 'SERIEA', 'Juventus', 'Napoli'),
    ('epl', 'EPL', 'Liverpool', 'Aston Villa'),
]


def _event(idx, home, away, start):
    return {
        'id': f'e{idx}', 'slug': f'ev-{idx}', 'title': f'{home} vs. {away}',
        'startTime': start,
        'teams': [{'ordering': 'home', 'name': home}, {'ordering': 'away', 'name': away}],
        'markets': [{
            'id': f'm{idx}', 'active': True, 'closed': False, 'acceptingOrders': True,
            'sportsMarketType': 'totals', 'question': f'{home} vs. {away}: O/U 2.5',
            'description': '', 'outcomes': '["Over", "Under"]',
            'clobTokenIds': f'["t{idx}a", "t{idx}b"]', 'line': 2.5,
            'feesEnabled': False, 'conditionId': f'c{idx}', 'orderMinSize': 5,
        }],
    }


class _FakeFetcher:
    def __init__(self, start):
        self.start = start
        self.series_requested = []

    def json(self, url, ttl):
        meta = {'fetched_at': datetime.now(timezone.utc).isoformat()}
        if url.endswith('/sports'):
            return [{'sport': code, 'series': str(i)} for i, (code, _, _, _) in enumerate(CASES)], meta
        sid = url.split('series_id=')[1].split('&')[0]
        self.series_requested.append(sid)
        _, _, home, away = CASES[int(sid)]
        return [_event(int(sid), home, away, self.start)], meta


def _games(start):
    return [SimpleNamespace(id=f'g{i}', league=lg, start=start, home=h, away=a,
                            home_abbr='', away_abbr='', state='scheduled')
            for i, (_, lg, h, a) in enumerate(CASES)]


def test_extended_soccer_leagues_reach_market_discovery():
    start = (datetime.now(timezone.utc) + timedelta(hours=6)).replace(microsecond=0).isoformat()
    fetcher = _FakeFetcher(start)
    found, events, issues = markets.Polymarket(fetcher=fetcher).discover(_games(start), horizon=48)
    by_league = {}
    for m in found:
        by_league.setdefault(m.league, []).append(m)
    for _, league, _, _ in CASES:
        assert len(by_league.get(league, [])) == 2, (league, issues)
        assert {m.side for m in by_league[league]} == {'over', 'under'}
    assert sorted(fetcher.series_requested) == ['0', '1', '2', '3']
    assert {e['league'] for e in events} == {'LALIGA', 'BUNDESLIGA', 'SERIEA', 'EPL'}


def test_unknown_sport_code_still_excluded():
    start = (datetime.now(timezone.utc) + timedelta(hours=6)).replace(microsecond=0).isoformat()

    class _Only(_FakeFetcher):
        def json(self, url, ttl):
            if url.endswith('/sports'):
                return [{'sport': 'zzz_unknown', 'series': '0'}], {'fetched_at': ''}
            return super().json(url, ttl)

    fetcher = _Only(start)
    found, events, _ = markets.Polymarket(fetcher=fetcher).discover(_games(start), horizon=48)
    assert found == [] and events == [] and fetcher.series_requested == []
