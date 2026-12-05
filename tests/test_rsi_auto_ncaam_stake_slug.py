from betting_engine import stake_api
from betting_engine.markets import StakeSportsbook


class Feed:
    rows = []

    def __init__(self, tournaments_by_sport):
        self.tournaments_by_sport = tournaments_by_sport

    def json(self, url, ttl):
        meta = {'url': url, 'fetched_at': '2026-12-05T00:00:00+00:00', 'sha256': 'x'}
        if url.endswith('/sports'):
            return [], meta
        for sport, rows in self.tournaments_by_sport.items():
            if url.endswith(f'/sports/{sport}/usa/tournaments'):
                return {'tournaments': rows}, meta
        return {'tournaments': []}, meta


def test_ncaam_documented_slug_is_in_season_and_consistent():
    slug = stake_api.TOURNAMENTS['NCAAM']
    assert slug == 'ncaa-regular-season'
    assert StakeSportsbook.TOURNAMENT_BY_LEAGUE['NCAAM'] == slug
    assert StakeSportsbook.LEAGUE_PATH['NCAAM'] == f'basketball/usa/{slug}'
    # The documented slug must itself be a recognised NCAAM alias.
    assert stake_api.TOURNAMENT_ALIASES[('basketball', slug)] == 'NCAAM'


def test_ncaam_postseason_slug_still_discoverable():
    assert stake_api.TOURNAMENT_ALIASES[('basketball', 'ncaa')] == 'NCAAM'
    feed = Feed({'basketball': [
        {'slug': 'ncaa-regular-season', 'name': 'NCAA, Regular Season', 'enabled': True},
        {'slug': 'ncaa', 'name': 'NCAA', 'enabled': True},
        {'slug': 'ncaa-women-regular-season', 'name': 'NCAA Women, Regular Season', 'enabled': True},
    ]})
    result, available, _sources, _issues = stake_api.tournaments(feed)
    paths = {row['league_path'] for row in result['NCAAM']}
    assert 'basketball/usa/ncaa-regular-season' in paths
    assert 'basketball/usa/ncaa' in paths
    assert all(row['league_path'] != 'basketball/usa/ncaa-women-regular-season' for row in result['NCAAM'])
    assert 'NCAAM' in available
