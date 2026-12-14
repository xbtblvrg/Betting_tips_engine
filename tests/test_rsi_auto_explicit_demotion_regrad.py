import math
from types import SimpleNamespace

import pytest

from betting_engine import outcome_sizing
from betting_engine import decisions as dec_mod
from betting_engine import providers as prov_mod
from betting_engine import shadow_market_incubator as smi_mod
from betting_engine import unified_market_universe as umu_mod
from betting_engine import autonomous_roi_governor as gov_mod
from betting_engine.contracts import canonical_segment_aliases


def _setup(monkeypatch, tmp_path, explicit_demoted):
    aliases = set(canonical_segment_aliases('EPL', 'full_game', 'spreads'))
    for mod in (prov_mod, smi_mod, umu_mod):
        monkeypatch.setattr(mod, 'DATA', tmp_path, raising=False)
    # Stale broad demotion view covering every alias of the contract.
    stale = set(aliases)
    monkeypatch.setattr(dec_mod, '_get_demoted_segments', lambda *a, **k: set(stale))
    monkeypatch.setattr(dec_mod, '_get_graduated_segments', lambda *a, **k: set())
    explicit = set(explicit_demoted(aliases))
    monkeypatch.setattr(smi_mod, 'get_demoted_segments', lambda *a, **k: set(explicit))
    roster = {
        k: SimpleNamespace(
            segment_key=k, tier=3, stake_cap=8.0, phase_detail='Tier 3 Production',
            rolling_pnl=5.0, rolling_roi_pct=12.0,
        )
        for k in aliases
    }
    monkeypatch.setattr(
        umu_mod.UnifiedMarketUniverse, 'build_universe_roster',
        lambda self, force_refresh=False: dict(roster),
    )
    monkeypatch.setattr(gov_mod, 'get_latest_governor_report', lambda *a, **k: {})


def _run():
    tip = {
        'id': 'live-epl-spread-001',
        'game_id': 'EPL:2026-12-14:ars-che',
        'league': 'EPL',
        'model_scope': 'full_game',
        'market': 'spreads',
        'created_at': '2026-12-14T10:00:00+00:00',
    }
    settings = {
        'outcome_sizing_policy': outcome_sizing.POLICY,
        'is_test': False,
        'max_bet': 8.0,
        'unit_stake': 1.0,
    }
    return outcome_sizing.apply_adjustment({'amount': 2.0}, tip, settings, math.inf)


def test_stale_broad_demotion_does_not_zero_regraduated_tier3(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, lambda aliases: set())
    result = _run()
    amount = float(result['amount'])
    assert amount > 0.0
    assert amount <= 8.0


def test_genuine_explicit_demotion_still_quarantines(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, lambda aliases: set(aliases))
    result = _run()
    assert float(result['amount']) == pytest.approx(0.0)
