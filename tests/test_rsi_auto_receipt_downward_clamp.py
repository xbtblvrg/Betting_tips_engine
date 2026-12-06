"""Pins the stake_sizing reproduction contract in governance._receipt_reproduces.

A receipt whose only difference from the reproduced sizing is a lower
``amount`` (e.g. recorded 2.5 vs reproduced 2.62) may publish only when the
clamp is limit-bound (sealed event-limit evidence or reviewed publication
limits). Without that evidence it must stay blocked.
"""
from betting_engine.governance import _receipt_reproduces

REPRODUCED = {
    'bankroll': 100.0,
    'base_unit': 1.0,
    'maximum_stake': 8.0,
    'kelly_fraction': 0.25,
    'max_bankroll_fraction': 0.05,
    'related_contracts': [],
    'amount': 2.62,
}


def _receipt(amount, **overrides):
    receipt = dict(REPRODUCED)
    receipt['amount'] = amount
    receipt.update(overrides)
    return receipt


def test_exact_receipt_reproduces_without_limit_evidence():
    assert _receipt_reproduces(_receipt(2.62), dict(REPRODUCED), 2.62)


def test_exact_receipt_requires_stake_equal_amount():
    assert not _receipt_reproduces(_receipt(2.62), dict(REPRODUCED), 2.5)


def test_downward_clamp_blocked_without_limit_evidence():
    assert not _receipt_reproduces(_receipt(2.5), dict(REPRODUCED), 2.5)


def test_downward_clamp_accepted_with_limit_evidence():
    assert _receipt_reproduces(_receipt(2.5), dict(REPRODUCED), 2.5, limit_bound=True)


def test_upward_deviation_never_accepted():
    assert not _receipt_reproduces(_receipt(2.75), dict(REPRODUCED), 2.75, limit_bound=True)


def test_clamp_requires_published_stake_to_match_clamped_amount():
    assert not _receipt_reproduces(_receipt(2.5), dict(REPRODUCED), 2.62, limit_bound=True)


def test_clamp_below_minimum_stake_rejected():
    assert not _receipt_reproduces(_receipt(0.4), dict(REPRODUCED), 0.4, limit_bound=True)


def test_clamp_with_other_field_drift_rejected():
    drifted = _receipt(2.5, kelly_fraction=0.5)
    assert not _receipt_reproduces(drifted, dict(REPRODUCED), 2.5, limit_bound=True)


def test_clamp_with_missing_field_rejected():
    partial = _receipt(2.5)
    partial.pop('related_contracts')
    assert not _receipt_reproduces(partial, dict(REPRODUCED), 2.5, limit_bound=True)


def test_non_numeric_amounts_rejected():
    assert not _receipt_reproduces(_receipt(True), dict(REPRODUCED), True, limit_bound=True)
    assert not _receipt_reproduces(_receipt(float('nan')), dict(REPRODUCED), float('nan'), limit_bound=True)


def test_non_dict_inputs_rejected():
    assert not _receipt_reproduces(None, dict(REPRODUCED), 2.62, limit_bound=True)
    assert not _receipt_reproduces(_receipt(2.5), None, 2.5, limit_bound=True)
