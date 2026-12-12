# Regression: a roster-funded Tier 3 re-graduated market must not be zeroed by stale governor quarantine aliases,
# while explicit demotions must still clamp to $0.00.
import math
from types import SimpleNamespace

import pytest

from betting_engine import outcome_sizing
from betting_engine import decisions
from betting_engine import providers
from betting_engine import shadow_market_incubator
from betting_engine import unified_market_universe
from betting_engine import autonomous_roi_governor
from betting_engine.contracts import canonical_segment_aliases


def _profile(key, tier, stake_cap):
    return SimpleNamespace(
        segment_key=key, tier=tier, stake_cap=stake_cap,
        phase_detail='Tier 3 production', rolling_pnl=0.0, rolling_roi_pct=0.0,
    )


@pytest.fixture
def env(monkeypatch, tmp_path):
    aliases = set(canonical_segment_aliases('EPL', 'full_game', 'spreads'))
    state = {'demoted': set()}
    roster = {k: _profile(k, 3, 2.0) for k in aliases}
    for mod in (providers, shadow_market_incubator, unified_market_universe):
        monkeypatch.setattr(mod, 'DATA', tmp_path, raising=False)
    monkeypatch.setattr(outcome_sizing, '_cached_sizing_env_get', lambda key, factory: factory())
    monkeypatch.setattr(outcome_sizing, '_sizing_data_signature', lambda d: ())
    monkeypatch.setattr(outcome_sizing, 'summary_for', lambda snapshot, tip: None)
    monkeypatch.setattr(decisions, '_get_graduated_segments', lambda: set())
    monkeypatch.setattr(decisions, '_get_demoted_segments', lambda: set(state['demoted']))
    monkeypatch.setattr(
        unified_market_universe.UnifiedMarketUniverse, 'build_universe_roster',
        lambda self, force_refresh=False: dict(roster),
    )
    monkeypatch.setattr(
        autonomous_roi_governor, 'get_latest_governor_report',
        lambda data_dir=None: {'quarantine_list': sorted(aliases), 'demoted_list': [], 'capital_defense_list': []},
    )
    state['aliases'] = aliases
    return state


def _size():
    tip = {
        'id': 'live-epl-spread-1',
        'game_id': 'EPL:2026-12-13:home-away',
        'league': 'EPL',
        'market': 'spreads',
        'model_scope': 'full_game',
        'odds': 1.95,
        'outcome_sizing_evidence': None,
    }
    settings = {
        'outcome_sizing_policy': outcome_sizing.POLICY,
        'capital_defense': True,
        'is_test': False,
        'max_bet': 8.0,
        'unit_stake': 1.0,
    }
    return outcome_sizing.apply_adjustment({'amount': 2.0}, tip, settings, math.inf)


def test_roster_tier3_regraduated_market_not_zeroed_by_stale_quarantine(env):
    result = _size()
    assert float(result['amount']) > 0.0
    assert float(result['amount']) <= 8.0


def test_explicit_demotion_still_clamps_to_zero(env):
    env['demoted'] = set(env['aliases'])
    result = _size()
    assert float(result['amount']) == 0.0
