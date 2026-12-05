"""Regression: Stake tournament category text must not corrupt fixed-league endpoint paths."""
try:
    from betting_engine import stake_api
except ImportError:  # pragma: no cover - alternate layout
    from src.betting_engine import stake_api


class _LiveLikeFetcher:
    """Thread-safe in-memory fetcher; not a Replay/Feed, so live branches run."""

    def __init__(self, basketball_rows=(), england_rows=()):
        self.basketball_rows = [dict(r) for r in basketball_rows]
        self.england_rows = [dict(r) for r in england_rows]

    def json(self, url, ttl):
        base = stake_api.BASE
        meta = {'url': url}
        if url == f'{base}/sports':
            return [], meta
        if url == f'{base}/sports/basketball/usa/tournaments':
            return {'tournaments': [dict(r) for r in self.basketball_rows]}, meta
        if url == f'{base}/sports/soccer/england/tournaments':
            return {'tournaments': [dict(r) for r in self.england_rows]}, meta
        return {'tournaments': []}, meta


def _nba_rows(category):
    fetcher = _LiveLikeFetcher(basketball_rows=[
        {'slug': 'nba', 'name': 'NBA', 'enabled': True, 'category': category},
    ])
    result, available, _sources, _issues = stake_api.tournaments(fetcher)
    assert 'NBA' in available
    return result['NBA']


def test_display_name_dict_category_keeps_canonical_nba_path():
    rows = _nba_rows({'name': 'USA'})
    assert len(rows) == 1
    assert rows[0]['category'] == 'usa'
    assert rows[0]['league_path'] == 'basketball/usa/nba'


def test_free_text_string_category_keeps_canonical_nba_path():
    rows = _nba_rows('United States')
    assert [r['league_path'] for r in rows] == ['basketball/usa/nba']


def test_uppercase_slug_category_is_normalized():
    rows = _nba_rows({'slug': 'USA', 'name': 'USA'})
    assert [r['category'] for r in rows] == ['usa']


def test_live_soccer_category_still_resolves_epl():
    fetcher = _LiveLikeFetcher(england_rows=[
        {'slug': 'premier-league', 'name': 'Premier League', 'enabled': True},
    ])
    result, available, _sources, _issues = stake_api.tournaments(fetcher)
    assert 'EPL' in available
    assert [r['league_path'] for r in result['EPL']] == ['soccer/england/premier-league']
