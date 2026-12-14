import sys
from pathlib import Path

try:
    from betting_engine import stake_api
except ImportError:  # pragma: no cover - src layout without install
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    from betting_engine import stake_api

BASE = 'https://odds-data.stake.com'
EPL_ROW = {'slug': 'premier-league', 'name': 'Premier League', 'enabled': True}
MLS_ROW = {'slug': 'major-league-soccer', 'name': 'Major League Soccer', 'enabled': True}


class FakeLive:
    """Live-shaped fetcher (not 'Replay', no 'rows'); per-URL scripted bodies."""

    def __init__(self, overrides):
        self.overrides = overrides

    def json(self, url, ttl):
        if url == f'{BASE}/sports':
            return [], {}
        value = self.overrides.get(url, {'tournaments': []})
        if isinstance(value, Exception):
            raise value
        return value, {}


def _url(cat):
    return f'{BASE}/sports/soccer/{cat}/tournaments'


def test_healthy_england_category_yields_epl_tournament():
    result, available, _, issues = stake_api.tournaments(FakeLive({_url('england'): {'tournaments': [EPL_ROW]}}))
    assert 'EPL' in available
    assert [t['league_path'] for t in result['EPL']] == ['soccer/england/premier-league']
    assert not [i for i in issues if i.get('league') == 'EPL']


def test_failed_england_category_is_surfaced_not_silently_available():
    fetcher = FakeLive({_url('england'): RuntimeError('HTTP 503'), _url('usa'): {'tournaments': [MLS_ROW]}})
    result, available, _, issues = stake_api.tournaments(fetcher)
    assert result['EPL'] == []
    assert 'EPL' not in available
    epl_issues = [i for i in issues if i.get('league') == 'EPL']
    assert epl_issues and epl_issues[0]['reason'] == 'stake_tournament_error'
    assert 'HTTP 503' in epl_issues[0]['detail']
    # Fault isolation: healthy soccer categories remain available.
    assert 'MLS' in available and len(result['MLS']) == 1
    assert {'LALIGA', 'BUNDESLIGA', 'SERIEA', 'UCL'} <= available


def test_non_dict_body_is_a_schema_fault():
    _, available, _, issues = stake_api.tournaments(FakeLive({_url('england'): ['unexpected']}))
    assert 'EPL' not in available
    assert any(i.get('league') == 'EPL' and i.get('detail') == 'Tournament schema is missing' for i in issues)


def test_malformed_row_does_not_discard_valid_neighbour():
    fetcher = FakeLive({_url('england'): {'tournaments': ['garbage', EPL_ROW]}})
    result, available, _, issues = stake_api.tournaments(fetcher)
    assert 'EPL' in available
    assert [t['slug'] for t in result['EPL']] == ['premier-league']
    assert any(i.get('league') == 'EPL' and i.get('row_index') == 0 for i in issues)
