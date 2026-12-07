from betting_engine.governance import _receipt_reproduces


def _receipt(amount, maximum_stake=2.5):
    return {'amount': amount, 'bankroll': 250.0, 'base_unit': 2.5, 'maximum_stake': maximum_stake,
            'kelly_fraction': 0.25, 'max_bankroll_fraction': 0.03, 'related_contracts': []}


def test_clamp_to_recorded_cap_is_accepted_without_limit_evidence():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.5) is True


def test_exact_match_still_accepted():
    assert _receipt_reproduces(_receipt(2.62, 8.0), _receipt(2.62, 8.0), 2.62) is True


def test_clamp_to_non_cap_value_rejected_without_limit_evidence():
    assert _receipt_reproduces(_receipt(2.4, 8.0), _receipt(2.62, 8.0), 2.4) is False


def test_clamp_to_non_cap_value_accepted_with_limit_evidence():
    assert _receipt_reproduces(_receipt(2.4, 8.0), _receipt(2.62, 8.0), 2.4, limit_bound=True) is True


def test_upward_deviation_rejected_even_at_cap():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.0), 2.5) is False


def test_published_stake_must_equal_clamped_amount():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.62) is False


def test_other_field_drift_still_rejected():
    reproduced = _receipt(2.62)
    reproduced['bankroll'] = 300.0
    assert _receipt_reproduces(_receipt(2.5), reproduced, 2.5) is False


def test_cap_below_minimum_stake_rejected():
    assert _receipt_reproduces(_receipt(0.4, 0.4), _receipt(1.0, 0.4), 0.4) is False


def test_non_numeric_amount_rejected():
    assert _receipt_reproduces(_receipt(True, True), _receipt(2.62, True), True) is False
