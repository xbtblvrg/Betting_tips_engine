import math

from betting_engine.governance import _receipt_reproduces


def _receipt(amount):
    return {'amount': amount, 'bankroll': 1000.0, 'base_unit': 2.5, 'maximum_stake': 8.0,
            'kelly_fraction': 0.25, 'max_bankroll_fraction': 0.02, 'related_contracts': []}


def test_exact_match_accepted_without_limit_evidence():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.62)


def test_downward_clamp_rejected_without_limit_evidence():
    assert not _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.5)


def test_downward_clamp_accepted_with_limit_evidence():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.5, limit_bound=True)


def test_upward_change_rejected_even_with_limit_evidence():
    assert not _receipt_reproduces(_receipt(2.75), _receipt(2.62), 2.75, limit_bound=True)


def test_stake_must_equal_recorded_amount():
    assert not _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.62, limit_bound=True)
    assert not _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.5)


def test_other_field_drift_rejected():
    recorded = _receipt(2.5)
    recorded['kelly_fraction'] = 0.5
    assert not _receipt_reproduces(recorded, _receipt(2.62), 2.5, limit_bound=True)
    extra = _receipt(2.5)
    extra['note'] = 'x'
    assert not _receipt_reproduces(extra, _receipt(2.62), 2.5, limit_bound=True)


def test_clamp_below_minimum_stake_rejected():
    assert not _receipt_reproduces(_receipt(0.4), _receipt(2.62), 0.4, limit_bound=True)


def test_non_finite_or_bool_amounts_rejected():
    assert not _receipt_reproduces(_receipt(math.nan), _receipt(2.62), math.nan, limit_bound=True)
    assert not _receipt_reproduces(_receipt(True), _receipt(2.62), True, limit_bound=True)


def test_non_dict_receipts_rejected():
    assert not _receipt_reproduces(None, _receipt(2.62), 2.62, limit_bound=True)
    assert not _receipt_reproduces(_receipt(2.5), None, 2.5, limit_bound=True)
