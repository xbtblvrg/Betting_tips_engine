"""Regression: a downward-only clamp of stake_sizing.amount must reproduce.

Telemetry: verify_publication blocked tip ccec833af99d657e8af5 (NBA|spreads)
with diffs={'amount': (2.5, 2.62)}. The recorded amount 2.5 is a
risk-reducing clamp of the reproduced risk-sized amount 2.62 with every other
sizing field identical, so it must be accepted, while any upward drift or other
field change must still fail closed.
"""
import math

import pytest

from betting_engine.governance import _receipt_reproduces


def _receipt(amount):
    return {
        'amount': amount,
        'bankroll': 1000.0,
        'base_unit': 2.0,
        'maximum_stake': 8.0,
        'kelly_fraction': 0.25,
        'max_bankroll_fraction': 0.02,
        'related_contracts': [],
    }


def test_observed_nba_spreads_downward_clamp_reproduces():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.5) is True


def test_downward_clamp_accepted_without_limit_evidence_and_with_it():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.5, limit_bound=False) is True
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.5, limit_bound=True) is True


def test_exact_match_still_reproduces():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.62) is True


def test_upward_drift_fails_closed():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.5), 2.62) is False
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.5), 2.62, limit_bound=True) is False


def test_published_stake_must_equal_clamped_amount():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.62) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.4) is False


def test_clamp_below_minimum_stake_fails_closed():
    assert _receipt_reproduces(_receipt(0.4), _receipt(2.62), 0.4) is False


@pytest.mark.parametrize('field,value', [
    ('bankroll', 1001.0),
    ('base_unit', 2.5),
    ('maximum_stake', 7.0),
    ('kelly_fraction', 0.3),
    ('max_bankroll_fraction', 0.03),
    ('related_contracts', ['other']),
])
def test_any_non_amount_difference_fails_closed(field, value):
    recorded = _receipt(2.5)
    recorded[field] = value
    assert _receipt_reproduces(recorded, _receipt(2.62), 2.5) is False


def test_key_set_mismatch_fails_closed():
    recorded = _receipt(2.5)
    recorded['extra'] = 1
    assert _receipt_reproduces(recorded, _receipt(2.62), 2.5) is False
    reproduced = _receipt(2.62)
    del reproduced['related_contracts']
    assert _receipt_reproduces(_receipt(2.5), reproduced, 2.5) is False


@pytest.mark.parametrize('bad', [math.nan, math.inf, True, None, '2.5'])
def test_non_real_amounts_fail_closed(bad):
    assert _receipt_reproduces(_receipt(bad), _receipt(2.62), bad) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(bad), 2.5) is False


def test_non_dict_inputs_fail_closed():
    assert _receipt_reproduces(None, _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), None, 2.5) is False
