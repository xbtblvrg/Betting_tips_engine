import importlib
from datetime import datetime, timezone

import pytest

governance = importlib.import_module('betting_engine.governance')
decision_readiness = importlib.import_module('betting_engine.decision_readiness')

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def _fake_size_recommendation(tip, settings, cap, related):
    # Raw sizing is 2.62; only the per-bet max_bet clamps it. The cap is echoed.
    return {'bankroll': settings['bankroll'], 'base_unit': settings['unit_stake'],
            'kelly_fraction': settings['kelly_fraction'],
            'max_bankroll_fraction': settings['max_bankroll_fraction'],
            'maximum_stake': cap, 'related_contracts': related,
            'amount': round(min(2.62, settings['max_bet']), 2)}


@pytest.fixture(autouse=True)
def patched(monkeypatch):
    mods = {n: importlib.import_module('betting_engine.' + n) for n in (
        'stake_website_availability', 'professional_quality', 'outcome_sizing_runtime', 'funding_policy')}
    monkeypatch.setattr(mods['stake_website_availability'], 'website_availability_issue', lambda tip: None)
    monkeypatch.setattr(decision_readiness, 'missing_starter_policy', lambda x: 'fixed')
    monkeypatch.setattr(mods['professional_quality'], 'verify_quality_receipt', lambda *a, **k: {'passed': True, 'errors': []})
    monkeypatch.setattr(mods['outcome_sizing_runtime'], 'outcome_policy', lambda x: 'legacy')
    monkeypatch.setattr(mods['outcome_sizing_runtime'], 'verify_evidence', lambda *a, **k: None)
    monkeypatch.setattr(mods['funding_policy'], 'funding_basis', lambda tip, s: {'eligible': True, 'tier': 'value'})
    monkeypatch.setattr(mods['funding_policy'], 'size_recommendation', _fake_size_recommendation)
    monkeypatch.setattr(governance, 'allocation_family', lambda tip: 'spreads')
    monkeypatch.setattr(governance, 'probability_support_policy', lambda x: 'support')
    monkeypatch.setattr(governance, 'family_selection_policy', lambda x: 'legacy_selection')
    monkeypatch.setattr(governance, 'fresh_quote', lambda *a, **k: True)


def _tip(amount, stake):
    readiness = {'version': decision_readiness.READINESS_VERSION, 'passed': True, 'state': 'ready'}
    sizing = {'bankroll': 400.0, 'base_unit': 2.0, 'kelly_fraction': 0.25, 'max_bankroll_fraction': 0.02,
              'maximum_stake': 2.5, 'related_contracts': [], 'amount': amount}
    guard = {'passed': True, 'input_readiness': dict(readiness), 'candidate_sha256': 'digest',
             'minimum_roi': 0.02, 'recommendation_policy': 'tiered',
             'sizing_settings': {'bankroll': 400.0, 'unit_stake': 2.0, 'kelly_fraction': 0.25,
                                 'max_bankroll_fraction': 0.02, 'max_bet': 8.0, 'alpha_acceleration': True}}
    return {'id': 'ccec833af99d657e8af5', 'league': 'NBA', 'market': 'spreads', 'model_scope': 'full_game',
            'model_version': 'm', 'stake': stake, 'stake_sizing': sizing, 'input_readiness': readiness,
            'funding_basis': {'eligible': True, 'tier': 'value'}, 'decision_guard': guard}


def test_receipt_clamped_at_recorded_cap_reproduces():
    governance.verify_publication(_tip(2.5, 2.5), NOW, _preverified_digest='digest')


def test_widened_alpha_receipt_still_reproduces():
    governance.verify_publication(_tip(2.62, 2.62), NOW, _preverified_digest='digest')


def test_unreproducible_amount_is_still_blocked():
    with pytest.raises(ValueError, match='stake sizing does not reproduce'):
        governance.verify_publication(_tip(2.4, 2.4), NOW, _preverified_digest='digest')


def test_stake_differing_from_receipt_is_still_blocked():
    with pytest.raises(ValueError, match='stake sizing does not reproduce'):
        governance.verify_publication(_tip(2.5, 3.0), NOW, _preverified_digest='digest')
