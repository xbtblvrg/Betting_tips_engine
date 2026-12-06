"""Regression: every soccer league with model priors must enter Polymarket discovery."""
from betting_engine import markets
from betting_engine.soccer_model import SOCCER_LEAGUE_SCORING_PRIORS


class _RecordingFetcher:
    def __init__(self, sports):
        self.sports = sports
        self.urls = []

    def json(self, url, ttl):
        self.urls.append(url)
        if url.endswith('/sports'):
            return self.sports, {'fetched_at': '2026-12-06T00:00:00+00:00'}
        return [], {'fetched_at': '2026-12-06T00:00:00+00:00'}


def test_every_soccer_prior_league_is_in_supported_universe():
    missing = sorted(set(SOCCER_LEAGUE_SCORING_PRIORS) - set(markets.SUPPORTED_MODEL_LEAGUES))
    assert missing == []


def test_polymarket_discovery_requests_all_soccer_series_and_skips_unknown():
    sports = [
        {'sport': 'epl', 'series': '101'},
        {'sport': 'ucl', 'series': '102'},
        {'sport': 'mls', 'series': '103'},
        {'sport': 'lal', 'series': '104'},
        {'sport': 'bun', 'series': '105'},
        {'sport': 'sea', 'series': '106'},
        {'sport': 'uel', 'series': '107'},
        {'sport': 'zzz_not_a_league', 'series': '999'},
    ]
    fetcher = _RecordingFetcher(sports)
    found, events, issues = markets.Polymarket(fetcher=fetcher).discover([], horizon=72)
    requested = {u.split('series_id=')[1].split('&')[0] for u in fetcher.urls if 'series_id=' in u}
    assert {'101', '102', '103', '104', '105', '106', '107'} <= requested
    assert '999' not in requested
    assert found == [] and events == []
    assert not [i for i in issues if i.get('reason') == 'source_error']
