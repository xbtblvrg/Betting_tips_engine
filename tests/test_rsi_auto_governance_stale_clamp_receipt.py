"""Regression: a downward-only clamp of stake_sizing.amount must reproduce.

Observed finding: diffs={'amount': (2.5, 2.62)} blocked publication for an
NBA spreads tip even though the published amount was strictly below the
independently reproduced risk-sized amount. The acceptance rule must allow
that clamp while still failing closed on every risk-increasing variant.
"""
import math

from betting_engine.governance import _receipt_reproduces


def _receipt(amount, **overrides):
    receipt = {
        'amount': amount,
        'bankroll': 100.0,
        'base_unit': 2.0,
        'maximum_stake': 8.0,
        'kelly_fraction': 0.25,
        'max_bankroll_fraction': 0.05,
        'related_contracts': [],
    }
    receipt.update(overrides)
    return receipt


def test_observed_downward_clamp_is_accepted_in_both_modes():
    for limit_bound in (False, True):
        assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.5, limit_bound=limit_bound) is True


def test_exact_match_is_accepted():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.62) is True


def test_upward_drift_fails_closed():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.5), 2.62) is False
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.5), 2.62, limit_bound=True) is False


def test_published_stake_must_equal_clamped_amount():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.62) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.4) is False
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.5) is False


def test_clamp_below_minimum_stake_fails_closed():
    assert _receipt_reproduces(_receipt(0.4), _receipt(2.62), 0.4) is False


def test_any_other_field_difference_fails_closed():
    sizing = _receipt(2.5, kelly_fraction=0.5)
    assert _receipt_reproduces(sizing, _receipt(2.62), 2.5) is False
    sizing = _receipt(2.5, maximum_stake=7.0)
    assert _receipt_reproduces(sizing, _receipt(2.62), 2.5) is False


def test_key_set_mismatch_fails_closed():
    sizing = _receipt(2.5)
    sizing['extra'] = 1
    assert _receipt_reproduces(sizing, _receipt(2.62), 2.5) is False


def test_non_real_amounts_fail_closed():
    assert _receipt_reproduces(_receipt(math.nan), _receipt(2.62), math.nan) is False
    assert _receipt_reproduces(_receipt(True), _receipt(2.62), True) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(math.inf), 2.5) is False


def test_non_dict_inputs_fail_closed():
    assert _receipt_reproduces(None, _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), None, 2.5) is False
