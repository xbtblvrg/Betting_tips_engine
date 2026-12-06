"""Regression: NCAAF must resolve to Stake's 'ncaa-regular' football tournament."""
from betting_engine import stake_api
from betting_engine.markets import StakeSportsbook


class Feed:
    """Offline stub; class name 'Feed' makes every SPORTS value a core sport."""
    rows = ()

    def __init__(self, football_rows):
        self.football_rows = football_rows
        self.urls = []

    def json(self, url, ttl):
        self.urls.append(url)
        meta = {'url': url, 'fetched_at': '2026-12-05T00:00:00+00:00', 'sha256': 'x'}
        if url.endswith('/sports'):
            return [], meta
        if url.endswith('/sports/american-football/usa/tournaments'):
            return {'tournaments': list(self.football_rows)}, meta
        return {'tournaments': []}, meta


def test_ncaaf_fixed_slug_matches_documented_league_path():
    path_slug = StakeSportsbook.LEAGUE_PATH['NCAAF'].rsplit('/', 1)[-1]
    assert path_slug == 'ncaa-regular'
    assert stake_api.TOURNAMENTS['NCAAF'] == path_slug
    assert StakeSportsbook.TOURNAMENT_BY_LEAGUE['NCAAF'] == path_slug
    # Basketball NCAA also matches its documented in-season Stake slug.
    assert stake_api.TOURNAMENTS['NCAAM'] == StakeSportsbook.LEAGUE_PATH['NCAAM'].rsplit('/', 1)[-1]
    fallback = '{}/{}/{}'.format(stake_api.SPORTS['NCAAF'],
                                 stake_api.TOURNAMENT_CATEGORIES.get('NCAAF', 'usa'),
                                 stake_api.TOURNAMENTS['NCAAF'])
    assert fallback == StakeSportsbook.LEAGUE_PATH['NCAAF']


def test_tournament_discovery_maps_ncaa_regular_football_to_ncaaf():
    fetcher = Feed([{'slug': 'ncaa-regular', 'name': 'NCAA Regular', 'enabled': True}])
    result, available, _sources, _issues = stake_api.tournaments(fetcher)
    rows = result['NCAAF']
    assert len(rows) == 1
    assert rows[0]['league_path'] == 'american-football/usa/ncaa-regular'
    assert 'NCAAF' in available
    assert result['NCAAM'] == []


def test_legacy_football_ncaa_slug_still_classified_ncaaf():
    fetcher = Feed([{'slug': 'ncaa', 'name': 'NCAA', 'enabled': True}])
    result, _available, _sources, _issues = stake_api.tournaments(fetcher)
    assert [r['league_path'] for r in result['NCAAF']] == ['american-football/usa/ncaa']
