"""Regression: a re-graduated (non-demoted) segment must not be zero-staked by a stale Tier 1/2 sibling alias
profile in the universe roster, while a genuinely demoted segment must still be quarantined to $0.00."""
import math
from types import SimpleNamespace

from betting_engine import outcome_sizing, decisions, providers
from betting_engine import autonomous_roi_governor, unified_market_universe, shadow_market_incubator
from betting_engine.contracts import canonical_segment_aliases


def _stale_tier2_profile():
    return SimpleNamespace(
        tier=2,
        stake_cap=0.0,
        phase_detail='Tier 2 shadow incubator (stale demotion-era alias)',
        rolling_pnl=0.0,
        rolling_roi_pct=0.0,
        sample_size=0,
    )


def _run(monkeypatch, tmp_path, graduated, demoted):
    keys = set(canonical_segment_aliases('EPL', 'full_game', 'spreads'))
    assert keys
    roster = {k: _stale_tier2_profile() for k in keys}
    grad = set(keys) if graduated else set()
    dem = set(keys) if demoted else set()
    monkeypatch.setattr(providers, 'DATA', tmp_path)
    monkeypatch.setattr(shadow_market_incubator, 'DATA', tmp_path, raising=False)
    monkeypatch.setattr(unified_market_universe, 'DATA', tmp_path, raising=False)
    monkeypatch.setattr(decisions, '_get_graduated_segments', lambda *a, **k: set(grad))
    monkeypatch.setattr(decisions, '_get_demoted_segments', lambda *a, **k: set(dem))
    monkeypatch.setattr(
        unified_market_universe.UnifiedMarketUniverse,
        'build_universe_roster',
        lambda self, force_refresh=False: dict(roster),
    )
    monkeypatch.setattr(autonomous_roi_governor, 'get_latest_governor_report', lambda *a, **k: {})
    tip = {
        'id': 'regrad-epl-spreads-1',
        'game_id': 'EPL:2026-12-12:ars-che',
        'league': 'EPL',
        'market': 'spreads',
        'model_scope': 'full_game',
        'created_at': '2026-12-12T10:00:00+00:00',
    }
    settings = {
        'outcome_sizing_policy': outcome_sizing.POLICY,
        'is_test': False,
        'max_bet': 8.0,
        'unit_stake': 1.0,
    }
    return outcome_sizing.apply_adjustment({'amount': 2.0}, tip, settings, math.inf)


def test_regraduated_segment_ignores_stale_tier2_alias(monkeypatch, tmp_path):
    result = _run(monkeypatch, tmp_path, graduated=True, demoted=False)
    amount = float(result['amount'])
    assert amount > 0.0
    assert amount <= 8.0


def test_genuinely_demoted_segment_still_quarantined(monkeypatch, tmp_path):
    result = _run(monkeypatch, tmp_path, graduated=True, demoted=True)
    assert float(result['amount']) == 0.0
