"""Regression: one malformed row in the shared basketball tournament feed
must not withhold NBA (a valid neighbouring row) from discovery."""
from betting_engine import stake_api


class LiveStub:
    """Live-looking fetcher: not named Replay and has no 'rows' attribute."""

    def __init__(self, bad_row):
        self.bad_row = bad_row
        self.urls = []

    def json(self, url, ttl):
        self.urls.append(url)
        base = stake_api.BASE
        if url == f'{base}/sports':
            return [], {}
        if url == f'{base}/sports/basketball/usa/tournaments':
            return {'tournaments': [
                {'slug': 'nba', 'name': 'NBA', 'enabled': True, 'category': 'usa'},
                self.bad_row,
            ]}, {}
        return {'tournaments': [], 'categories': []}, {}


def _collect(obj, depth=0):
    """Yield every dict/set/list-of-str reachable in the return value."""
    if depth > 3:
        return
    if isinstance(obj, (dict, set, frozenset)):
        yield obj
    if isinstance(obj, dict):
        for v in obj.values():
            if isinstance(v, (dict, list, tuple, set, frozenset)):
                yield from _collect(v, depth + 1)
    elif isinstance(obj, (list, tuple)):
        if obj and all(isinstance(x, str) for x in obj):
            yield set(obj)
        for v in obj:
            if isinstance(v, (dict, list, tuple, set, frozenset)):
                yield from _collect(v, depth + 1)


def _nba_registered(out):
    for item in _collect(out):
        if isinstance(item, dict) and isinstance(item.get('NBA'), list) and item['NBA']:
            return True
        if isinstance(item, (set, frozenset)) and 'NBA' in item:
            return True
    return False


def _issue_reported(out):
    stack = [out]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if cur.get('reason') == 'stake_tournament_error' and cur.get('detail') == 'Invalid tournament row':
                return True
            stack.extend(cur.values())
        elif isinstance(cur, (list, tuple)):
            stack.extend(cur)
    return False


def test_malformed_ncaa_row_does_not_withhold_nba():
    bad = {'slug': 'ncaa-regular-season', 'name': 'NCAA'}  # 'enabled' missing
    out = stake_api.tournaments(LiveStub(bad))
    assert _nba_registered(out), 'valid NBA tournament row was discarded by a neighbouring row fault'
    assert _issue_reported(out), 'malformed row must still be surfaced as an issue'


def test_clean_feed_registers_nba():
    good = {'slug': 'ncaa-regular-season', 'name': 'NCAA', 'enabled': True, 'category': 'usa'}
    out = stake_api.tournaments(LiveStub(good))
    assert _nba_registered(out)
