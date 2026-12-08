"""Regression: ValueError 'stake sizing does not reproduce ... diffs={'amount': (2.5, 2.62)}'.

A receipt whose only difference from the independently reproduced sizing is a
downward clamp of ``amount`` (risk-reducing) must be accepted, while every
risk-increasing or integrity-breaking variant must still fail closed.
"""
import copy
import math
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / 'src'
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from betting_engine.governance import _receipt_reproduces  # noqa: E402


def _reproduced():
    return {
        'amount': 2.62,
        'bankroll': 100.0,
        'base_unit': 1.0,
        'maximum_stake': 8.0,
        'kelly_fraction': 0.25,
        'max_bankroll_fraction': 0.05,
        'related_contracts': 0,
        'outcome_adjustment': {'caps': {'remaining': 8.0}, 'multiplier': 1.0},
    }


def _recorded(amount=2.5):
    receipt = copy.deepcopy(_reproduced())
    receipt['amount'] = amount
    return receipt


def test_telemetry_downward_clamp_is_accepted_with_and_without_limit_binding():
    for limit_bound in (False, True):
        assert _receipt_reproduces(_recorded(), _reproduced(), 2.5, limit_bound=limit_bound) is True


def test_exact_match_still_accepted():
    assert _receipt_reproduces(_reproduced(), _reproduced(), 2.62) is True


def test_published_stake_must_equal_clamped_amount():
    # Publishing the unclamped amount against a clamped receipt must fail.
    assert _receipt_reproduces(_recorded(), _reproduced(), 2.62, limit_bound=True) is False
    assert _receipt_reproduces(_recorded(), _reproduced(), 2.4, limit_bound=True) is False


def test_upward_drift_fails_closed():
    recorded = _recorded(2.62)
    reproduced = _reproduced()
    reproduced['amount'] = 2.5
    assert _receipt_reproduces(recorded, reproduced, 2.62, limit_bound=True) is False


def test_clamp_below_minimum_stake_fails_closed():
    assert _receipt_reproduces(_recorded(0.4), _reproduced(), 0.4, limit_bound=True) is False


def test_any_other_field_difference_fails_closed():
    recorded = _recorded()
    recorded['kelly_fraction'] = 0.5
    assert _receipt_reproduces(recorded, _reproduced(), 2.5, limit_bound=True) is False
    nested = _recorded()
    nested['outcome_adjustment']['caps']['remaining'] = 9.0
    assert _receipt_reproduces(nested, _reproduced(), 2.5, limit_bound=True) is False


def test_key_set_mismatch_fails_closed():
    recorded = _recorded()
    recorded['extra'] = 1
    assert _receipt_reproduces(recorded, _reproduced(), 2.5, limit_bound=True) is False
    missing = _recorded()
    del missing['related_contracts']
    assert _receipt_reproduces(missing, _reproduced(), 2.5, limit_bound=True) is False


def test_non_real_amounts_fail_closed():
    for bad in (math.nan, math.inf, True, '2.5', None):
        assert _receipt_reproduces(_recorded(bad), _reproduced(), 2.5, limit_bound=True) is False
    assert _receipt_reproduces(_recorded(), _reproduced(), math.nan, limit_bound=True) is False


def test_non_dict_inputs_fail_closed():
    assert _receipt_reproduces(None, _reproduced(), 2.5) is False
    assert _receipt_reproduces(_recorded(), None, 2.5) is False
