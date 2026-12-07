"""Regression: a malformed or failed Stake tennis category must not silently
erase CHALLENGER tournament discovery while the league is marked available."""
from betting_engine.stake_api import BASE, tournaments


class LiveFake:
    """Live-style fetcher: not named Replay and has no `rows` attribute."""

    def __init__(self, routes):
        self.routes = routes

    def json(self, url, ttl):
        value = self.routes.get(url)
        if value is None:
            raise RuntimeError(f'unrouted {url}')
        if isinstance(value, Exception):
            raise value
        return value, {'url': url, 'fetched_at': '2026-12-07T00:00:00+00:00', 'sha256': 'x' * 64}


def _tennis(cat):
    return f'{BASE}/sports/tennis/{cat}/tournaments'


def test_malformed_challenger_row_keeps_valid_tournaments():
    fetcher = LiveFake({
        _tennis('atp'): {'tournaments': [{'slug': 'paris', 'name': 'Paris', 'enabled': True}]},
        _tennis('wta'): {'tournaments': []},
        _tennis('challenger'): {'tournaments': [
            None,
            {'slug': 'challenger-yokohama', 'name': 'Yokohama', 'enabled': True},
        ]},
    })
    result, available, _sources, issues = tournaments(fetcher)
    assert [t['league_path'] for t in result['CHALLENGER']] == ['tennis/challenger/challenger-yokohama']
    assert 'CHALLENGER' in available
    assert any(i.get('league') == 'CHALLENGER' and i.get('row_index') == 0 for i in issues)
    assert [t['league_path'] for t in result['ATP']] == ['tennis/atp/paris']


def test_failed_challenger_category_is_surfaced_not_silent_zero():
    fetcher = LiveFake({
        _tennis('atp'): {'tournaments': [{'slug': 'paris', 'name': 'Paris', 'enabled': True}]},
        _tennis('wta'): {'tournaments': []},
        _tennis('challenger'): RuntimeError('HTTP 503'),
    })
    result, available, _sources, issues = tournaments(fetcher)
    assert result['CHALLENGER'] == []
    assert 'CHALLENGER' not in available
    assert any(
        i.get('league') == 'CHALLENGER'
        and i.get('reason') == 'stake_tournament_error'
        and 'HTTP 503' in i.get('detail', '')
        for i in issues
    )
    assert 'ATP' in available
