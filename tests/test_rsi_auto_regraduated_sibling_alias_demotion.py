"""Regression: a stale demotion on a sibling alias must not zero a re-graduated, funded Tier 3 contract.

Mirrors autonomous_roi_governor: a segment is demoted only when none of its canonical aliases remains
graduated (grad_markets -= explicit demoted keys). Control case: when every alias is demoted, stake stays $0.00.
"""
import math
from types import SimpleNamespace

import pytest

from betting_engine import outcome_sizing, decisions, providers, autonomous_roi_governor
from betting_engine import shadow_market_incubator, unified_market_universe
from betting_engine.contracts import canonical_segment_aliases

LEAGUE, SCOPE, MARKET = 'EPL', 'full_game', 'spreads'


def _profile(tier, cap):
    return SimpleNamespace(
        segment_key=f'{LEAGUE}|{SCOPE}|{MARKET}', tier=tier, stake_cap=cap,
        phase_detail='Tier 3 Production Graduated', rolling_pnl=4.0, rolling_roi_pct=12.0,
    )


def _aliases():
    return set(canonical_segment_aliases(LEAGUE, SCOPE, MARKET))


def _roster_key(aliases):
    k = f'{LEAGUE}|{SCOPE}|{MARKET}'
    return k if k in aliases else sorted(aliases)[0]


def _size(monkeypatch, tmp_path, demoted_keys, roster):
    for mod in (providers, shadow_market_incubator, unified_market_universe):
        monkeypatch.setattr(mod, 'DATA', tmp_path, raising=False)
    dem = frozenset(demoted_keys)
    monkeypatch.setattr(decisions, '_get_graduated_segments', lambda: set())
    monkeypatch.setattr(decisions, '_get_demoted_segments', lambda: set(dem))
    roster_copy = dict(roster)
    monkeypatch.setattr(
        unified_market_universe.UnifiedMarketUniverse, 'build_universe_roster',
        lambda self, force_refresh=False: dict(roster_copy),
    )
    monkeypatch.setattr(autonomous_roi_governor, 'get_latest_governor_report', lambda *a, **k: {})
    tip = {
        'id': 'live-epl-spreads-1',
        'game_id': 'EPL:2026-12-14:ars-che',
        'league': LEAGUE,
        'model_scope': SCOPE,
        'market': MARKET,
        'odds': 1.95,
        'probability': 0.60,
        'expected_roi': 0.1664,
        'created_at': '2026-12-13T15:00:00+00:00',
    }
    settings = {
        'outcome_sizing_policy': outcome_sizing.POLICY,
        'is_test': False,
        'capital_defense': False,
        'max_bet': 8.0,
        'unit_stake': 1.0,
    }
    out = outcome_sizing.apply_adjustment({'amount': 2.0}, tip, settings, math.inf)
    return float(out['amount'])


def test_sibling_alias_demotion_does_not_zero_funded_tier3_regraduation(monkeypatch, tmp_path):
    aliases = _aliases()
    if len(aliases) < 2:
        pytest.skip('contract has no sibling aliases')
    rk = _roster_key(aliases)
    amount = _size(monkeypatch, tmp_path, aliases - {rk}, {rk: _profile(3, 2.0)})
    assert 0.0 < amount <= 8.0


def test_all_alias_demotion_still_quarantines(monkeypatch, tmp_path):
    aliases = _aliases()
    rk = _roster_key(aliases)
    amount = _size(monkeypatch, tmp_path, aliases, {rk: _profile(3, 2.0)})
    assert amount == 0.0
