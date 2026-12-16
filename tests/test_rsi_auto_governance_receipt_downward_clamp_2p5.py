"""Regression: a stake_sizing receipt whose only difference from the
reproduced sizing is a downward clamp of ``amount`` (e.g. 2.5 recorded vs
2.62 reproduced, NBA|spreads) must be accepted, while any risk-increasing
or structural drift must still fail closed.
"""
from betting_engine.governance import _receipt_reproduces


def _sizing(amount):
    return {
        'amount': amount,
        'bankroll': 100.0,
        'base_unit': 1.0,
        'maximum_stake': 8.0,
        'kelly_fraction': 0.25,
        'max_bankroll_fraction': 0.03,
        'related_contracts': [],
        'outcome_adjustment': {'caps': {'remaining': 8.0}},
    }


def test_downward_clamp_of_amount_is_accepted():
    sizing = _sizing(2.5)
    reproduced = _sizing(2.62)
    assert _receipt_reproduces(sizing, reproduced, 2.5)
    assert _receipt_reproduces(sizing, reproduced, 2.5, limit_bound=True)


def test_stake_reduced_below_clamped_amount_is_accepted():
    assert _receipt_reproduces(_sizing(2.5), _sizing(2.62), 2.0)
    assert _receipt_reproduces(_sizing(2.5), _sizing(2.62), 0.5)


def test_exact_match_is_accepted():
    assert _receipt_reproduces(_sizing(2.62), _sizing(2.62), 2.62)


def test_published_stake_above_receipt_amount_fails_closed():
    assert not _receipt_reproduces(_sizing(2.5), _sizing(2.62), 2.62)


def test_upward_drift_fails_closed():
    assert not _receipt_reproduces(_sizing(2.62), _sizing(2.5), 2.62)
    assert not _receipt_reproduces(_sizing(2.62), _sizing(2.5), 2.5)


def test_amount_below_minimum_fails_closed():
    assert not _receipt_reproduces(_sizing(0.4), _sizing(2.62), 0.4)
    assert not _receipt_reproduces(_sizing(2.5), _sizing(2.62), 0.4)


def test_other_field_drift_fails_closed():
    sizing = _sizing(2.5)
    sizing['kelly_fraction'] = 0.5
    assert not _receipt_reproduces(sizing, _sizing(2.62), 2.5)
    nested = _sizing(2.5)
    nested['outcome_adjustment'] = {'caps': {'remaining': 9.0}}
    assert not _receipt_reproduces(nested, _sizing(2.62), 2.5)


def test_key_set_drift_fails_closed():
    sizing = _sizing(2.5)
    sizing['extra'] = 1
    assert not _receipt_reproduces(sizing, _sizing(2.62), 2.5)
    reproduced = _sizing(2.62)
    reproduced.pop('related_contracts')
    assert not _receipt_reproduces(_sizing(2.5), reproduced, 2.5)


def test_non_real_amounts_fail_closed():
    assert not _receipt_reproduces(_sizing(True), _sizing(2.62), 1)
    assert not _receipt_reproduces(_sizing(float('nan')), _sizing(2.62), 2.5)
    assert not _receipt_reproduces(_sizing(2.5), _sizing(float('inf')), 2.5)
    assert not _receipt_reproduces(_sizing(2.5), _sizing(2.62), float('nan'))


def test_non_dict_inputs_fail_closed():
    assert not _receipt_reproduces(None, _sizing(2.62), 2.5)
    assert not _receipt_reproduces(_sizing(2.5), None, 2.5)
