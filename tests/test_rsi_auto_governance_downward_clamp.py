"""Regression: a stake_sizing receipt whose only difference from the
independently reproduced receipt is a downward clamp of ``amount`` must be
accepted (risk-reducing), while upward drift, stake/amount mismatch, other
field drift and sub-minimum amounts must still fail closed.
"""
import copy

from betting_engine.governance import _receipt_reproduces


def _reproduced(amount=2.62):
    return {
        'amount': amount,
        'bankroll': 250.0,
        'base_unit': 2.0,
        'maximum_stake': 8.0,
        'kelly_fraction': 0.25,
        'max_bankroll_fraction': 0.03,
        'related_contracts': [],
        'outcome_adjustment': {'caps': {'remaining': 8.0}},
    }


def _clamped(amount=2.5):
    receipt = copy.deepcopy(_reproduced())
    receipt['amount'] = amount
    return receipt


def test_downward_amount_clamp_accepted_without_limit_evidence():
    # Mirrors the observed finding: recorded 2.5 vs reproduced 2.62.
    assert _receipt_reproduces(_clamped(2.5), _reproduced(2.62), 2.5) is True
    assert _receipt_reproduces(_clamped(2.5), _reproduced(2.62), 2.5, limit_bound=False) is True
    assert _receipt_reproduces(_clamped(2.5), _reproduced(2.62), 2.5, limit_bound=True) is True


def test_exact_match_accepted():
    assert _receipt_reproduces(_reproduced(2.62), _reproduced(2.62), 2.62) is True


def test_upward_drift_rejected():
    assert _receipt_reproduces(_clamped(2.75), _reproduced(2.62), 2.75) is False
    assert _receipt_reproduces(_clamped(2.75), _reproduced(2.62), 2.75, limit_bound=True) is False


def test_published_stake_must_equal_clamped_amount():
    assert _receipt_reproduces(_clamped(2.5), _reproduced(2.62), 2.62) is False
    assert _receipt_reproduces(_clamped(2.5), _reproduced(2.62), 2.0) is False


def test_other_field_drift_rejected():
    receipt = _clamped(2.5)
    receipt['kelly_fraction'] = 0.5
    assert _receipt_reproduces(receipt, _reproduced(2.62), 2.5) is False
    nested = _clamped(2.5)
    nested['outcome_adjustment']['caps']['remaining'] = 9.0
    assert _receipt_reproduces(nested, _reproduced(2.62), 2.5) is False


def test_key_set_mismatch_rejected():
    receipt = _clamped(2.5)
    receipt['extra'] = 1
    assert _receipt_reproduces(receipt, _reproduced(2.62), 2.5) is False


def test_sub_minimum_or_non_finite_amount_rejected():
    assert _receipt_reproduces(_clamped(0.4), _reproduced(2.62), 0.4) is False
    assert _receipt_reproduces(_clamped(float('nan')), _reproduced(2.62), float('nan')) is False
    assert _receipt_reproduces(_clamped(True), _reproduced(2.62), True) is False


def test_non_dict_inputs_rejected():
    assert _receipt_reproduces(None, _reproduced(2.62), 2.5) is False
    assert _receipt_reproduces(_clamped(2.5), None, 2.5) is False
