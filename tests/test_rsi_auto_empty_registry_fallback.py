import threading

from betting_engine import stake_api


class RecordingFetcher:
    """Records requested URLs; returns an empty, well-formed payload."""

    def __init__(self):
        self.urls = []
        self._lock = threading.Lock()

    def json(self, url, ttl=None, *args, **kwargs):
        with self._lock:
            self.urls.append(str(url))
        return {'fixtures': [], 'events': []}, {'url': str(url), 'sha256': '0' * 64, 'http_status': 200}


def _run(league, registry):
    fetcher = RecordingFetcher()
    try:
        stake_api.league_fixtures(fetcher, league, registry=registry)
    except Exception:
        # Only the request contract is under test here.
        pass
    return fetcher.urls


def test_empty_registry_falls_back_to_documented_nba_tournament():
    urls = _run('NBA', [])
    assert urls, 'empty registry must not suppress all NBA fixture requests'
    assert any('nba' in u for u in urls)
    assert any(u.startswith(stake_api.BASE) for u in urls)


def test_none_registry_matches_empty_registry_for_fixed_league():
    assert sorted(set(_run('NBA', None))) == sorted(set(_run('NBA', [])))


def test_explicit_registry_is_honored_verbatim():
    registry = [{'slug': 'nba-preseason', 'sport': 'basketball', 'category': 'usa',
                 'league_path': 'basketball/usa/nba-preseason'}]
    urls = _run('NBA', registry)
    assert any('nba-preseason' in u for u in urls)


def test_empty_registry_for_non_fixed_league_does_not_invent_path():
    # Tennis has no single documented tournament path; nothing may be fabricated.
    assert 'ATP' not in stake_api.TOURNAMENTS
    assert _run('ATP', []) == []
