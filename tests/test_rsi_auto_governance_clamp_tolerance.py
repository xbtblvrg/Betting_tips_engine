from betting_engine.governance import _receipt_reproduces


def _receipt(amount):
    return {'amount': amount, 'bankroll': 100.0, 'base_unit': 2.0, 'maximum_stake': 8.0,
            'kelly_fraction': 0.25, 'max_bankroll_fraction': 0.05,
            'related_contracts': [], 'outcome_adjustment': {'caps': {'remaining': 8.0}}}


def test_downward_clamp_with_equal_stake_accepted():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.5)


def test_float_noise_on_amounts_accepted():
    assert _receipt_reproduces(_receipt(2.5000000000000004), _receipt(2.62), 2.5)
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.6199999999999997), 2.62)


def test_stake_reduced_below_receipt_amount_accepted():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.0)


def test_upward_amount_drift_rejected():
    assert not _receipt_reproduces(_receipt(2.7), _receipt(2.62), 2.7)


def test_stake_above_receipt_amount_rejected():
    assert not _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.6)


def test_stake_below_minimum_rejected():
    assert not _receipt_reproduces(_receipt(2.5), _receipt(2.62), 0.4)
    assert not _receipt_reproduces(_receipt(0.4), _receipt(2.62), 0.4)


def test_other_field_difference_rejected():
    other = _receipt(2.62)
    other['kelly_fraction'] = 0.5
    assert not _receipt_reproduces(_receipt(2.5), other, 2.5)


def test_key_set_mismatch_and_non_numeric_rejected():
    extra = _receipt(2.62)
    extra['new_field'] = 1
    assert not _receipt_reproduces(_receipt(2.5), extra, 2.5)
    assert not _receipt_reproduces(_receipt(True), _receipt(2.62), 1)
    assert not _receipt_reproduces(_receipt(float('nan')), _receipt(2.62), 2.5)
