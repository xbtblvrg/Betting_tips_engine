"""Regression: telemetry case diffs={'amount': (2.5, 2.62)} for an NBA spreads tip.

A stored stake_sizing receipt whose only difference from the independently
reproduced receipt is a downward clamp of ``amount`` must be accepted when the
published stake equals the clamped amount. Every upward or inconsistent drift
must still fail closed.
"""
import copy
import math

import pytest

from betting_engine.governance import _receipt_reproduces


def _receipt(amount):
    return {
        'amount': amount,
        'bankroll': 400.0,
        'base_unit': 2.0,
        'maximum_stake': 8.0,
        'kelly_fraction': 0.25,
        'max_bankroll_fraction': 0.02,
        'related_contracts': [],
        'outcome_adjustment': {'caps': {'remaining': None}},
    }


@pytest.mark.parametrize('limit_bound', [False, True])
def test_telemetry_downward_clamp_is_accepted(limit_bound):
    stored = _receipt(2.5)
    reproduced = _receipt(2.62)
    assert _receipt_reproduces(stored, reproduced, 2.5, limit_bound=limit_bound) is True


def test_exact_match_still_accepted():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.62) is True


@pytest.mark.parametrize('limit_bound', [False, True])
def test_published_stake_must_equal_clamped_amount(limit_bound):
    stored = _receipt(2.5)
    reproduced = _receipt(2.62)
    assert _receipt_reproduces(stored, reproduced, 2.62, limit_bound=limit_bound) is False
    assert _receipt_reproduces(stored, reproduced, 2.4, limit_bound=limit_bound) is False


@pytest.mark.parametrize('limit_bound', [False, True])
def test_upward_drift_fails_closed(limit_bound):
    stored = _receipt(2.62)
    reproduced = _receipt(2.5)
    assert _receipt_reproduces(stored, reproduced, 2.62, limit_bound=limit_bound) is False


def test_clamp_below_minimum_stake_rejected():
    assert _receipt_reproduces(_receipt(0.4), _receipt(2.62), 0.4) is False


def test_other_field_drift_rejected_even_with_amount_clamp():
    stored = _receipt(2.5)
    reproduced = _receipt(2.62)
    stored['kelly_fraction'] = 0.3
    assert _receipt_reproduces(stored, reproduced, 2.5) is False
    nested = _receipt(2.5)
    nested['outcome_adjustment'] = {'caps': {'remaining': 5.0}}
    assert _receipt_reproduces(nested, _receipt(2.62), 2.5) is False


def test_key_set_mismatch_rejected():
    stored = _receipt(2.5)
    reproduced = _receipt(2.62)
    stored['extra'] = 1
    assert _receipt_reproduces(stored, reproduced, 2.5) is False


@pytest.mark.parametrize('bad', [math.nan, math.inf, True, '2.5', None])
def test_non_real_amounts_rejected(bad):
    stored = _receipt(bad)
    reproduced = _receipt(2.62)
    assert _receipt_reproduces(stored, reproduced, 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), reproduced, bad) is False


def test_inputs_not_mutated():
    stored = _receipt(2.5)
    reproduced = _receipt(2.62)
    before = (copy.deepcopy(stored), copy.deepcopy(reproduced))
    _receipt_reproduces(stored, reproduced, 2.5, limit_bound=True)
    assert (stored, reproduced) == before


def test_non_dict_receipts_rejected():
    assert _receipt_reproduces(None, _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), None, 2.5) is False
