import sys
import types
from datetime import datetime, timedelta, timezone

try:
    from betting_engine import schedule
except ImportError:  # pragma: no cover - alternate layout
    from src.betting_engine import schedule


EXPECTED_SLUGS = {
    'LALIGA': 'soccer/esp.1',
    'BUNDESLIGA': 'soccer/ger.1',
    'SERIEA': 'soccer/ita.1',
    'UEL': 'soccer/uefa.europa',
}


class _DummyClient:
    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url):  # pragma: no cover - fetch is always injected
        raise AssertionError('network access attempted: ' + url)


def _isolate_transport(monkeypatch):
    fake_egress = types.ModuleType(schedule.__package__ + '.direct_egress')
    fake_egress.httpx_mounts = lambda *a, **k: None
    monkeypatch.setitem(sys.modules, schedule.__package__ + '.direct_egress', fake_egress)
    monkeypatch.setattr(schedule, 'httpx', types.SimpleNamespace(Client=_DummyClient))


def _event(event_id, start):
    iso = start.strftime('%Y-%m-%dT%H:%M:%SZ')
    return {
        'id': event_id,
        'date': iso,
        'season': {'type': 1},
        'competitions': [{
            'date': iso,
            'status': {'type': {'name': 'STATUS_SCHEDULED', 'state': 'pre'}},
            'competitors': [
                {'homeAway': 'home', 'team': {'displayName': 'Home ' + event_id}},
                {'homeAway': 'away', 'team': {'displayName': 'Away ' + event_id}},
            ],
        }],
    }


def test_domestic_soccer_leagues_are_projected_with_correct_espn_slugs(tmp_path, monkeypatch):
    _isolate_transport(monkeypatch)
    now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    # Inside both the 72h extract window and the 24h view window.
    kickoff = now + timedelta(hours=20)
    requested = []

    def fetch(url):
        requested.append(url)
        for league, slug in EXPECTED_SLUGS.items():
            if '/sports/' + slug + '/scoreboard' in url:
                return {'events': [_event(league.lower() + '1', kickoff)]}
        return {'events': []}

    (tmp_path / 'schedule').mkdir(parents=True, exist_ok=True)
    result = schedule.refresh(tmp_path, now=now, fetch=fetch)

    for league, slug in EXPECTED_SLUGS.items():
        assert schedule.LEAGUES.get(league) == slug, league
        assert any('/sports/' + slug + '/scoreboard' in u for u in requested), league
        source = result['sources'][league]
        assert source['state'] == 'ok', (league, source)
        assert slug in source['source_url']
        games = source['games']
        # The same event is returned for all five date windows; it must dedupe to one row.
        assert len(games) == 1, (league, games)
        assert games[0]['league'] == league
        assert games[0]['id'] == league + ':' + league.lower() + '1'
        assert datetime.fromisoformat(games[0]['start']) == kickoff

    # Existing mappings untouched.
    assert schedule.LEAGUES['EPL'] == 'soccer/eng.1'
    assert schedule.LEAGUES['UCL'] == 'soccer/uefa.champions'
    assert schedule.LEAGUES['MLS'] == 'soccer/usa.1'
    # Other leagues still fetched and reported ok with zero games.
    assert result['sources']['EPL']['state'] == 'ok'
    assert result['sources']['EPL']['games'] == []

    projected = schedule.view(tmp_path, now=now + timedelta(minutes=1))
    projected_leagues = {g['league'] for g in projected['games']}
    assert set(EXPECTED_SLUGS) <= projected_leagues, projected
    for league in EXPECTED_SLUGS:
        assert league not in projected['unavailable']
        assert league not in projected['no_games']
