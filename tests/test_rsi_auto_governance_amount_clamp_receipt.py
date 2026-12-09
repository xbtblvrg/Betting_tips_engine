"""Regression: a stake_sizing receipt whose only difference from the
reproduced sizing is a downward clamp of ``amount`` must reproduce, while
any risk-increasing or inconsistent variant must still fail closed.

Observed failure: NBA|spreads tip blocked with diffs={'amount': (2.5, 2.62)}.
"""
import math

from betting_engine.governance import _receipt_reproduces


def _receipt(amount):
    return {
        'amount': amount,
        'bankroll': 100.0,
        'base_unit': 1.0,
        'maximum_stake': 8.0,
        'kelly_fraction': 0.25,
        'max_bankroll_fraction': 0.08,
        'related_contracts': [],
    }


def test_downward_clamp_without_limit_evidence_reproduces():
    recorded = _receipt(2.5)
    reproduced = _receipt(2.62)
    assert _receipt_reproduces(recorded, reproduced, 2.5) is True
    assert _receipt_reproduces(recorded, reproduced, 2.5, limit_bound=True) is True


def test_exact_match_reproduces():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.62) is True


def test_upward_drift_fails_closed():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.5), 2.62) is False
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.5), 2.62, limit_bound=True) is False


def test_published_stake_must_equal_clamped_amount():
    recorded = _receipt(2.5)
    reproduced = _receipt(2.62)
    assert _receipt_reproduces(recorded, reproduced, 2.62) is False
    assert _receipt_reproduces(recorded, reproduced, 2.4) is False


def test_clamp_below_minimum_stake_fails():
    assert _receipt_reproduces(_receipt(0.4), _receipt(2.62), 0.4) is False


def test_other_field_drift_fails_even_with_downward_amount():
    recorded = _receipt(2.5)
    reproduced = _receipt(2.62)
    reproduced['kelly_fraction'] = 0.5
    assert _receipt_reproduces(recorded, reproduced, 2.5) is False


def test_key_set_mismatch_fails():
    recorded = _receipt(2.5)
    reproduced = _receipt(2.62)
    reproduced['extra'] = 1
    assert _receipt_reproduces(recorded, reproduced, 2.5) is False


def test_non_real_amounts_fail():
    reproduced = _receipt(2.62)
    assert _receipt_reproduces(_receipt(math.nan), reproduced, 2.5) is False
    assert _receipt_reproduces(_receipt(True), reproduced, True) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(math.inf), 2.5) is False


def test_non_dict_inputs_fail():
    assert _receipt_reproduces(None, _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), None, 2.5) is False
