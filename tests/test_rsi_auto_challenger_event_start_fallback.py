# Regression: Polymarket events that carry their start only on
# markets[0].gameStartTime (no event-level startTime) must not be silently
# dropped by discovery's horizon gate before ATP->CHALLENGER schedule binding.
from datetime import timedelta
from types import SimpleNamespace

import pytest

from betting_engine import markets


def _start_iso(hours=3):
    return (markets.utcnow() + timedelta(hours=hours)).isoformat()


def _game(start):
    return SimpleNamespace(id='g-ch-1', league='CHALLENGER', home='Alpha J.', away='Beta P.',
                           home_abbr='', away_abbr='', start=start, state='scheduled')


def _event(start, with_event_start=False):
    ev = {'id': 'e1', 'slug': 'alpha-beta', 'title': 'Juan Alpha vs Pedro Beta',
          'teams': [{'ordering': 'home', 'name': 'Juan Alpha'},
                    {'ordering': 'away', 'name': 'Pedro Beta'}],
          'markets': [{'id': 'm1', 'gameStartTime': start,
                       'question': 'Juan Alpha vs Pedro Beta'}]}
    if with_event_start:
        ev['startTime'] = start
    return ev


class _Fetcher:
    def __init__(self, event):
        self.event = event

    def json(self, url, ttl):
        meta = {'url': url, 'fetched_at': markets.utcnow().isoformat()}
        if url.endswith('/sports'):
            return [{'sport': 'atp', 'series': '1'}], meta
        if '/events?' in url and url.endswith('&offset=0'):
            return [self.event], meta
        return [], meta


def test_event_start_falls_back_to_market_game_start():
    start = _start_iso()
    assert markets._event_start(_event(start)) == markets.parse_time(start)


def test_event_start_prefers_event_level_start():
    ev = _event(_start_iso(5))
    ev['startTime'] = _start_iso(2)
    assert markets._event_start(ev) == markets.parse_time(ev['startTime'])


def test_event_start_without_any_start_raises_handled_error():
    with pytest.raises((ValueError, KeyError, IndexError, TypeError)):
        markets._event_start({'markets': []})


def test_match_event_binds_challenger_without_event_start():
    start = _start_iso()
    g = _game(start)
    assert markets.match_event(_event(start), [g], 'ATP') is g


def test_discover_does_not_drop_event_missing_event_start(monkeypatch):
    start = _start_iso()
    g = _game(start)
    seen = []

    def _record(event, raw, game, fetched_at):
        seen.append((event['id'], game.id))
        return [], None

    monkeypatch.setattr(markets, 'parse_market', _record)
    try:
        markets.Polymarket(fetcher=_Fetcher(_event(start))).discover([g])
    except Exception:
        # Post-discovery stages outside this regression may need real fetchers;
        # the invariant under test is that the event reached market parsing.
        pass
    assert seen == [('e1', 'g-ch-1')]
