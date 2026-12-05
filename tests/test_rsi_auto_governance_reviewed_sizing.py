"""Regression: stake reproduction must not depend on unreviewed live settings."""
import pytest

from betting_engine import governance, decisions
from betting_engine import decision_readiness, professional_quality
from betting_engine import outcome_sizing_runtime, stake_website_availability

RECEIPT = {
    'amount': 2.5, 'bankroll': 100.0, 'base_unit': 2.5, 'maximum_stake': 8.0,
    'kelly_fraction': 0.25, 'max_bankroll_fraction': 0.08, 'related_contracts': [],
}
REVIEWED = {'bankroll': 100.0, 'unit_stake': 2.5, 'max_bet': 8.0,
            'kelly_fraction': 0.25, 'max_bankroll_fraction': 0.08}


def _fake_stake_assessment(probability, push, odds, settings, cap, related):
    # Live alpha acceleration (never reviewed) inflates the stake to 2.62.
    amount = 2.62 if settings.get('alpha_acceleration') is True else 2.5
    return {**RECEIPT, 'amount': amount}


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(stake_website_availability, 'website_availability_issue', lambda tip: None)
    monkeypatch.setattr(decision_readiness, 'missing_starter_policy', lambda value: 'same')
    monkeypatch.setattr(professional_quality, 'verify_quality_receipt', lambda *a, **k: {'passed': True, 'errors': []})
    monkeypatch.setattr(governance, 'allocation_family', lambda tip: 'spreads')
    monkeypatch.setattr(governance, 'probability_support_policy', lambda value: 'legacy')
    monkeypatch.setattr(governance, 'family_selection_policy', lambda value: 'legacy')
    monkeypatch.setattr(governance, 'fresh_quote', lambda *a, **k: True)
    monkeypatch.setattr(outcome_sizing_runtime, 'outcome_policy', lambda value: 'legacy')
    monkeypatch.setattr(outcome_sizing_runtime, 'verify_evidence', lambda *a, **k: None)
    monkeypatch.setattr(decisions, 'publication_limits', lambda settings: None)
    monkeypatch.setattr(decisions, 'stake_assessment', _fake_stake_assessment)
    defaults = {k: v for k, v in decisions.DEFAULT_SETTINGS.items() if k != 'alpha_acceleration'}
    monkeypatch.setattr(decisions, 'DEFAULT_SETTINGS', defaults)


def _tip(amount):
    readiness = {'version': decision_readiness.READINESS_VERSION, 'passed': True, 'state': 'ready'}
    guard = {'passed': True, 'input_readiness': readiness, 'candidate_sha256': 'sealed',
             'minimum_roi': 0.0, 'sizing_settings': dict(REVIEWED)}
    return {'id': 'rsi-auto', 'league': 'NBA', 'market': 'spreads', 'model_version': 'v',
            'input_readiness': readiness, 'decision_guard': guard, 'stake': amount,
            'stress_roi': 0.1, 'stress_probability': 0.55, 'push_probability': 0.0,
            'reference_odds': 1.95, 'stake_sizing': {**RECEIPT, 'amount': amount}}


def test_reviewed_receipt_reproduces_despite_live_alpha_acceleration(patched):
    governance.verify_publication(_tip(2.5), None, active_settings={'alpha_acceleration': True},
                                  _preverified_digest='sealed')


def test_unreproducible_amount_is_still_blocked(patched):
    with pytest.raises(ValueError, match='stake sizing does not reproduce'):
        governance.verify_publication(_tip(2.4), None, active_settings={'alpha_acceleration': True},
                                      _preverified_digest='sealed')


def test_reviewed_receipt_without_live_fallback_unchanged(patched):
    governance.verify_publication(_tip(2.5), None, active_settings={}, _preverified_digest='sealed')
