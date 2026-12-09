"""Regression: a downward-only clamp of the stake_sizing amount must reproduce.

Observed block: ccec833af99d657e8af5 (NBA|spreads) diffs={'amount': (2.5, 2.62)}
with published stake 2.5. The clamp is risk-reducing and must be accepted,
while upward drift, stake mismatch, out-of-bound amounts and any other field
change must still fail closed.
"""
import sys
from pathlib import Path

try:
    from betting_engine.governance import _receipt_reproduces
except ImportError:  # pragma: no cover - src layout without install
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    from betting_engine.governance import _receipt_reproduces


def _receipt(amount, **overrides):
    receipt = {
        'amount': amount,
        'bankroll': 250.0,
        'base_unit': 2.0,
        'maximum_stake': 8.0,
        'kelly_fraction': 0.25,
        'max_bankroll_fraction': 0.03,
        'related_contracts': [],
        'outcome_adjustment': {'caps': {'remaining': 8.0}},
    }
    receipt.update(overrides)
    return receipt


def test_observed_downward_clamp_is_accepted_without_limit_evidence():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.5) is True


def test_observed_downward_clamp_is_accepted_with_limit_evidence():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.5, limit_bound=True) is True


def test_exact_match_still_accepted():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.62) is True


def test_upward_drift_fails_closed():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.5), 2.62) is False
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.5), 2.62, limit_bound=True) is False


def test_stake_must_equal_clamped_amount():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.62) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.4) is False


def test_clamp_below_minimum_stake_fails_closed():
    assert _receipt_reproduces(_receipt(0.4), _receipt(2.62), 0.4) is False


def test_any_other_field_difference_fails_closed():
    assert _receipt_reproduces(_receipt(2.5, kelly_fraction=0.3), _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(
        _receipt(2.5, outcome_adjustment={'caps': {'remaining': 2.5}}), _receipt(2.62), 2.5) is False


def test_key_set_mismatch_fails_closed():
    recorded = _receipt(2.5)
    recorded.pop('related_contracts')
    assert _receipt_reproduces(recorded, _receipt(2.62), 2.5) is False


def test_non_finite_or_bool_amounts_fail_closed():
    assert _receipt_reproduces(_receipt(float('nan')), _receipt(2.62), float('nan')) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(float('inf')), 2.5) is False
    assert _receipt_reproduces(_receipt(True), _receipt(2.62), True) is False


def test_non_dict_inputs_fail_closed():
    assert _receipt_reproduces(None, _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), None, 2.5) is False
