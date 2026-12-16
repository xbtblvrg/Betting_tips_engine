"""Regression: the observed NBA|spreads receipt (recorded 2.5 vs reproduced
2.62, only ``amount`` differing) is a downward-only clamp and must reproduce,
while any risk-increasing or structural drift must still fail closed.
"""
import math

from betting_engine.governance import _receipt_reproduces

BASE = {
    'bankroll': 100.0,
    'base_unit': 1.0,
    'maximum_stake': 8.0,
    'kelly_fraction': 0.25,
    'max_bankroll_fraction': 0.05,
    'related_contracts': [],
    'amount': 2.62,
}


def _pair(recorded, reproduced, **overrides):
    sizing = dict(BASE, amount=recorded, **overrides)
    return sizing, dict(BASE, amount=reproduced)


def test_observed_downward_clamp_reproduces():
    sizing, reproduced = _pair(2.5, 2.62)
    assert _receipt_reproduces(sizing, reproduced, 2.5)
    assert _receipt_reproduces(sizing, reproduced, 2.5, limit_bound=True)


def test_stake_reduced_below_receipt_amount_reproduces():
    sizing, reproduced = _pair(2.5, 2.62)
    assert _receipt_reproduces(sizing, reproduced, 2.0)


def test_exact_match_reproduces():
    sizing, reproduced = _pair(2.62, 2.62)
    assert _receipt_reproduces(sizing, reproduced, 2.62)


def test_upward_amount_drift_fails_closed():
    sizing, reproduced = _pair(2.75, 2.62)
    assert not _receipt_reproduces(sizing, reproduced, 2.75)
    assert not _receipt_reproduces(sizing, reproduced, 2.75, limit_bound=True)


def test_stake_above_clamped_receipt_fails_closed():
    sizing, reproduced = _pair(2.5, 2.62)
    assert not _receipt_reproduces(sizing, reproduced, 2.62)


def test_clamp_below_minimum_stake_fails_closed():
    sizing, reproduced = _pair(0.4, 2.62)
    assert not _receipt_reproduces(sizing, reproduced, 0.4)


def test_other_field_drift_fails_closed():
    sizing, reproduced = _pair(2.5, 2.62, kelly_fraction=0.5)
    assert not _receipt_reproduces(sizing, reproduced, 2.5)


def test_key_set_mismatch_fails_closed():
    sizing, reproduced = _pair(2.5, 2.62)
    sizing['extra'] = 1
    assert not _receipt_reproduces(sizing, reproduced, 2.5)


def test_non_finite_or_bool_amounts_fail_closed():
    sizing, reproduced = _pair(2.5, 2.62)
    assert not _receipt_reproduces(sizing, reproduced, math.nan)
    assert not _receipt_reproduces(sizing, reproduced, True)
    sizing_inf, reproduced_inf = _pair(2.5, math.inf)
    assert not _receipt_reproduces(sizing_inf, reproduced_inf, 2.5)


def test_non_dict_inputs_fail_closed():
    assert not _receipt_reproduces(None, dict(BASE), 2.5)
    assert not _receipt_reproduces(dict(BASE), None, 2.5)
