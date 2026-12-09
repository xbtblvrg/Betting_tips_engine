"""Regression: a pure downward clamp of stake_sizing.amount must reproduce.

Observed: NBA|spreads tip ccec833af99d657e8af5 was blocked with
``diffs={'amount': (2.5, 2.62)}`` even though the published amount sat
below the independently reproduced risk-sized amount and no other sizing
field differed. The tip carried no event-limit evidence and no reviewed
publication limits (limit_bound=False).
"""
import math

import pytest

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


@pytest.mark.parametrize('limit_bound', [False, True])
def test_observed_spread_downward_clamp_is_accepted_without_limit_evidence(limit_bound):
    stored = _receipt(2.5)
    reproduced = _receipt(2.62)
    assert _receipt_reproduces(stored, reproduced, 2.5, limit_bound=limit_bound) is True


def test_exact_match_is_accepted():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.62) is True


@pytest.mark.parametrize('limit_bound', [False, True])
def test_upward_drift_fails_closed(limit_bound):
    assert _receipt_reproduces(_receipt(2.75), _receipt(2.62), 2.75, limit_bound=limit_bound) is False


def test_published_stake_must_equal_clamped_amount():
    # Publishing the full reproduced amount while the receipt records the
    # clamped amount is not a consistent receipt.
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.62) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.4) is False


def test_clamp_below_minimum_stake_is_rejected():
    assert _receipt_reproduces(_receipt(0.4), _receipt(2.62), 0.4) is False


def test_non_amount_field_difference_is_rejected():
    stored = _receipt(2.5)
    stored['kelly_fraction'] = 0.5
    assert _receipt_reproduces(stored, _receipt(2.62), 2.5) is False


def test_key_set_difference_is_rejected():
    stored = _receipt(2.5)
    stored['extra'] = 1
    assert _receipt_reproduces(stored, _receipt(2.62), 2.5) is False


@pytest.mark.parametrize('bad', [math.nan, math.inf, True, None, '2.5'])
def test_non_real_amounts_are_rejected(bad):
    assert _receipt_reproduces(_receipt(bad), _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), bad) is False


def test_non_dict_inputs_are_rejected():
    assert _receipt_reproduces(None, _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), None, 2.5) is False
