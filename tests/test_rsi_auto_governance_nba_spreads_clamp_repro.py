"""Regression: receipt ccec833af99d657e8af5 (NBA|spreads) recorded amount=2.5
while independent reproduction yields 2.62. A downward-only clamp of the
risk-sized amount, with every other field reproducing and the published stake
equal to the clamped amount, must reproduce; all other drift must fail closed.
"""
import copy
import math

import pytest

from betting_engine.governance import _receipt_reproduces


def _reproduced():
    return {
        'amount': 2.62,
        'bankroll': 400.0,
        'base_unit': 1.0,
        'maximum_stake': 8.0,
        'kelly_fraction': 0.25,
        'max_bankroll_fraction': 0.02,
        'related_contracts': [],
        'outcome_adjustment': {'caps': {'remaining': 8.0}},
    }


def _recorded(amount=2.5):
    sizing = copy.deepcopy(_reproduced())
    sizing['amount'] = amount
    return sizing


@pytest.mark.parametrize('limit_bound', [False, True])
def test_observed_downward_clamp_reproduces(limit_bound):
    assert _receipt_reproduces(_recorded(), _reproduced(), 2.5, limit_bound=limit_bound) is True


def test_exact_match_still_reproduces():
    assert _receipt_reproduces(_reproduced(), _reproduced(), 2.62) is True


def test_published_stake_must_equal_clamped_amount():
    assert _receipt_reproduces(_recorded(), _reproduced(), 2.62) is False
    assert _receipt_reproduces(_recorded(), _reproduced(), 2.4) is False


def test_upward_drift_fails_closed():
    assert _receipt_reproduces(_recorded(2.75), _reproduced(), 2.75, limit_bound=True) is False


def test_clamp_below_minimum_stake_fails_closed():
    assert _receipt_reproduces(_recorded(0.4), _reproduced(), 0.4, limit_bound=True) is False


@pytest.mark.parametrize('key,value', [
    ('kelly_fraction', 0.5),
    ('maximum_stake', 7.0),
    ('bankroll', 500.0),
    ('related_contracts', ['other']),
    ('outcome_adjustment', {'caps': {'remaining': 4.0}}),
])
def test_non_amount_field_drift_fails_closed(key, value):
    sizing = _recorded()
    sizing[key] = value
    assert _receipt_reproduces(sizing, _reproduced(), 2.5, limit_bound=True) is False


def test_key_set_mismatch_fails_closed():
    sizing = _recorded()
    sizing['extra'] = 1
    assert _receipt_reproduces(sizing, _reproduced(), 2.5) is False
    sizing = _recorded()
    del sizing['bankroll']
    assert _receipt_reproduces(sizing, _reproduced(), 2.5) is False


@pytest.mark.parametrize('bad', [math.nan, math.inf, True, None, '2.5'])
def test_non_real_amounts_fail_closed(bad):
    assert _receipt_reproduces(_recorded(bad), _reproduced(), 2.5) is False
    assert _receipt_reproduces(_recorded(), _reproduced(), bad) is False


def test_non_dict_inputs_fail_closed():
    assert _receipt_reproduces(None, _reproduced(), 2.5) is False
    assert _receipt_reproduces(_recorded(), None, 2.5) is False
