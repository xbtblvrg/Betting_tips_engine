"""Regression: NCAAF Polymarket discovery must use the 72h weekly-football horizon."""
from datetime import timedelta
from types import SimpleNamespace

from betting_engine import markets


def _game(start_iso, gid='ncaaf-army-navy'):
    return SimpleNamespace(
        id=gid, league='NCAAF', start=start_iso, state='scheduled',
        home='Navy Midshipmen', home_abbr='NAVY',
        away='Army Black Knights', away_abbr='ARMY',
    )


def _event(start_iso):
    return {
        'id': 'e1', 'slug': 'cfb-army-navy', 'title': 'Army Black Knights vs. Navy Midshipmen',
        'startTime': start_iso,
        'teams': [
            {'name': 'Navy Midshipmen', 'abbreviation': 'NAVY', 'ordering': 'home'},
            {'name': 'Army Black Knights', 'abbreviation': 'ARMY', 'ordering': 'away'},
        ],
        'markets': [{
            'id': 'm1', 'active': True, 'closed': False, 'acceptingOrders': True,
            'sportsMarketType': 'moneyline', 'question': 'Army Black Knights vs. Navy Midshipmen',
            'outcomes': ['Navy Midshipmen', 'Army Black Knights'],
            'clobTokenIds': ['tok-home', 'tok-away'],
            'feesEnabled': False, 'conditionId': 'cond-1', 'description': '',
        }],
    }


class _FakeFetcher:
    def __init__(self, event):
        self.event = event

    def json(self, url, ttl):
        meta = {'fetched_at': markets.utcnow().isoformat()}
        if url.endswith('/sports'):
            return [{'sport': 'cfb', 'series': '777'}], meta
        if 'series_id=777' in url and url.endswith('offset=0'):
            return [self.event], meta
        return [], meta


def _discover(hours_out, monkeypatch, horizon=48):
    monkeypatch.setattr(markets, 'SUPPORTED_MODEL_LEAGUES', {'NCAAF'}, raising=False)
    start = (markets.utcnow() + timedelta(hours=hours_out)).isoformat()
    pm = markets.Polymarket(fetcher=_FakeFetcher(_event(start)))
    return pm.discover([_game(start)], horizon=horizon)


def test_ncaaf_game_between_48h_and_72h_is_discovered(monkeypatch):
    found, events, issues = _discover(60, monkeypatch)
    assert len(events) == 1, issues
    assert {m.side for m in found} == {'home', 'away'}
    assert all(m.league == 'NCAAF' and m.kind == 'moneyline' for m in found)


def test_ncaaf_game_beyond_72h_is_still_excluded(monkeypatch):
    found, events, _ = _discover(80, monkeypatch)
    assert found == [] and events == []


def test_explicit_dict_horizon_for_ncaaf_is_honoured(monkeypatch):
    found, events, _ = _discover(60, monkeypatch, horizon={'NCAAF': 24})
    assert found == [] and events == []
