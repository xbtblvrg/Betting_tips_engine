"""Regression: a receipt whose only difference from the reproduced sizing is a
downward clamp of ``amount`` must reproduce; any unsafe variant must not.

Telemetry shape: recorded amount 2.5, reproduced amount 2.62, no other diffs
(NBA|spreads). Previously this blocked publication.
"""
import math

import pytest

from betting_engine.governance import _receipt_reproduces


def _receipt(amount):
    return {
        'amount': amount,
        'bankroll': 250.0,
        'base_unit': 1.0,
        'maximum_stake': 8.0,
        'kelly_fraction': 0.25,
        'max_bankroll_fraction': 0.03,
        'related_contracts': [],
    }


@pytest.mark.parametrize('limit_bound', [False, True])
def test_downward_amount_clamp_from_telemetry_reproduces(limit_bound):
    recorded = _receipt(2.5)
    reproduced = _receipt(2.62)
    assert _receipt_reproduces(recorded, reproduced, 2.5, limit_bound=limit_bound) is True


def test_exact_match_reproduces():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.62) is True


def test_upward_drift_fails_closed():
    assert _receipt_reproduces(_receipt(2.7), _receipt(2.62), 2.7) is False


def test_published_stake_must_equal_clamped_amount():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.62) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.4) is False


def test_clamp_below_minimum_stake_rejected():
    assert _receipt_reproduces(_receipt(0.4), _receipt(2.62), 0.4) is False


def test_other_field_difference_rejected_even_with_clamp():
    recorded = _receipt(2.5)
    recorded['kelly_fraction'] = 0.5
    assert _receipt_reproduces(recorded, _receipt(2.62), 2.5) is False


def test_key_set_mismatch_rejected():
    recorded = _receipt(2.5)
    recorded['extra'] = 1
    assert _receipt_reproduces(recorded, _receipt(2.62), 2.5) is False


def test_non_real_amounts_rejected():
    assert _receipt_reproduces(_receipt(True), _receipt(2.62), True) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(math.inf), 2.5) is False
    assert _receipt_reproduces(_receipt(math.nan), _receipt(2.62), math.nan) is False


def test_non_dict_inputs_rejected():
    assert _receipt_reproduces(None, _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), None, 2.5) is False
