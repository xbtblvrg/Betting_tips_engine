"""Regression: malformed graduated raw_market_names must not abort NBA market discovery."""
from types import SimpleNamespace

import pytest

from betting_engine import markets, overtime_contracts, scope_markets, shadow_market_incubator

_CRASH_SIGNATURES = (
    "'NoneType' object is not iterable",
    "'int' object is not iterable",
    "'dict' object has no attribute 'lower'",
    "'NoneType' object has no attribute 'lower'",
    "'int' object has no attribute 'lower'",
)


def _game():
    return SimpleNamespace(
        id='NBA:rsi-probe', league='NBA', home='Boston Celtics', away='Los Angeles Lakers',
        home_abbr='BOS', away_abbr='LAL', start='2026-12-10T00:30:00+00:00',
    )


def _payload():
    market = {
        'id': 'rsi-probe-market', 'name': 'Rsi Probe Market', 'status': 'active', 'specifiers': '',
        'outcomes': [
            {'name': 'Yes', 'odds': 1.9, 'active': True, 'status': 'active'},
            {'name': 'No', 'odds': 1.9, 'active': True, 'status': 'active'},
        ],
    }
    return {'groups': [{'id': 'g1', 'name': 'Main', 'markets': [[market]]}]}


@pytest.mark.parametrize('raw_names', [None, 17, {'x': 1}, ['Valid Probe Market', None, 42, {'x': 1}]])
def test_malformed_graduated_raw_names_do_not_abort_nba(monkeypatch, raw_names):
    graduated = {
        'NBA|full_game|derivatives': {
            'league': 'NBA', 'scope': 'full_game', 'family': 'derivatives',
            'stats': {'raw_market_names': raw_names},
        }
    }
    monkeypatch.setattr(shadow_market_incubator, 'load_graduated_markets', lambda _d: graduated)
    monkeypatch.setattr(shadow_market_incubator, 'get_demoted_segments', lambda _d: set())
    monkeypatch.setattr(scope_markets, 'named_scopes', lambda *a, **k: {})
    monkeypatch.setattr(overtime_contracts, 'TITLES', frozenset())
    monkeypatch.setattr(markets, '_stake_contract_rejection', lambda m: None)
    monkeypatch.setattr(markets, '_stake_contract_key', lambda m: str(m.get('id')))

    book = markets.StakeSportsbook(fetcher=object())
    fixture = {'id': 'rsi-probe', 'slug': 'boston-celtics-los-angeles-lakers',
               'name': 'Boston Celtics - Los Angeles Lakers'}
    try:
        book._markets_for_fixture(_payload(), fixture, _game(), 'NBA', '2026-12-09T00:00:00+00:00')
    except Exception as exc:  # downstream code outside this repair may reject the probe game
        message = str(exc)
        assert not any(sig in message for sig in _CRASH_SIGNATURES), (
            f'graduated raw_market_names={raw_names!r} aborted NBA discovery: {message}'
        )
