"""Regression: a stake_sizing receipt whose only difference from the
independently reproduced receipt is a downward clamp of ``amount`` (e.g.
stored 2.5 vs reproduced 2.62 for an NBA spreads tip) must reproduce even
without sealed event-limit or reviewed publication-limit evidence, while any
upward or non-amount drift still fails closed.
"""
import math

import pytest

from betting_engine.governance import _receipt_reproduces


def _receipt(amount):
    return {
        'amount': amount,
        'bankroll': 250.0,
        'base_unit': 2.5,
        'maximum_stake': 8.0,
        'kelly_fraction': 0.25,
        'max_bankroll_fraction': 0.03,
        'related_contracts': [],
        'outcome_adjustment': {'caps': {'remaining': 8.0}},
    }


@pytest.mark.parametrize('limit_bound', [False, True])
def test_downward_amount_clamp_reproduces_without_limit_evidence(limit_bound):
    stored = _receipt(2.5)
    reproduced = _receipt(2.62)
    assert _receipt_reproduces(stored, reproduced, 2.5, limit_bound=limit_bound) is True


def test_exact_match_reproduces():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.62) is True


@pytest.mark.parametrize('limit_bound', [False, True])
def test_upward_amount_drift_fails_closed(limit_bound):
    assert _receipt_reproduces(_receipt(2.75), _receipt(2.62), 2.75, limit_bound=limit_bound) is False


def test_published_stake_must_equal_clamped_amount():
    # Stake above the recorded receipt amount.
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.62) is False
    # Stake below the recorded receipt amount.
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.0) is False


def test_clamp_below_minimum_stake_fails_closed():
    assert _receipt_reproduces(_receipt(0.4), _receipt(2.62), 0.4) is False


def test_non_amount_field_drift_fails_closed():
    stored = _receipt(2.5)
    stored['kelly_fraction'] = 0.5
    assert _receipt_reproduces(stored, _receipt(2.62), 2.5, limit_bound=True) is False
    nested = _receipt(2.5)
    nested['outcome_adjustment'] = {'caps': {'remaining': 9.0}}
    assert _receipt_reproduces(nested, _receipt(2.62), 2.5) is False


def test_key_set_mismatch_fails_closed():
    stored = _receipt(2.5)
    stored['extra'] = 1
    assert _receipt_reproduces(stored, _receipt(2.62), 2.5) is False
    missing = _receipt(2.5)
    del missing['related_contracts']
    assert _receipt_reproduces(missing, _receipt(2.62), 2.5) is False


@pytest.mark.parametrize('bad', [math.nan, math.inf, True, None, '2.5'])
def test_non_real_amounts_fail_closed(bad):
    assert _receipt_reproduces(_receipt(bad), _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(bad), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), bad) is False


def test_non_dict_receipts_fail_closed():
    assert _receipt_reproduces(None, _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), None, 2.5) is False
