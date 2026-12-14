"""Regression: a downward-only clamp of stake_sizing.amount must reproduce.

Observed block: ccec833af99d657e8af5 (NBA|spreads) diffs={'amount': (2.5, 2.62)}.
The published receipt was clamped below the independently reproduced
risk-sized amount while every other sizing field matched exactly. That is
strictly risk-reducing and must be accepted; any upward drift, field drift,
stake mismatch or out-of-bounds amount must still fail closed.
"""
import math
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from betting_engine.governance import _receipt_reproduces  # noqa: E402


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


def test_observed_downward_clamp_reproduces_without_limit_binding():
    recorded, reproduced = _receipt(2.5), _receipt(2.62)
    assert _receipt_reproduces(recorded, reproduced, 2.5) is True
    assert _receipt_reproduces(recorded, reproduced, 2.5, limit_bound=True) is True


def test_exact_match_still_reproduces():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.62), 2.62) is True


def test_upward_drift_fails_closed():
    assert _receipt_reproduces(_receipt(2.62), _receipt(2.5), 2.62) is False


def test_published_stake_must_equal_clamped_amount():
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.62) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(2.62), 2.4) is False


def test_non_amount_field_drift_fails_closed():
    recorded, reproduced = _receipt(2.5), _receipt(2.62)
    recorded['kelly_fraction'] = 0.3
    assert _receipt_reproduces(recorded, reproduced, 2.5) is False
    recorded, reproduced = _receipt(2.5), _receipt(2.62)
    reproduced['extra'] = 1
    assert _receipt_reproduces(recorded, reproduced, 2.5) is False


def test_clamp_below_minimum_stake_fails_closed():
    assert _receipt_reproduces(_receipt(0.4), _receipt(2.62), 0.4) is False


def test_non_real_amounts_fail_closed():
    for bad in (math.nan, math.inf, True):
        assert _receipt_reproduces(_receipt(bad), _receipt(2.62), bad) is False
    assert _receipt_reproduces(_receipt(2.5), _receipt(math.nan), 2.5) is False


def test_non_dict_inputs_fail_closed():
    assert _receipt_reproduces(None, _receipt(2.62), 2.5) is False
    assert _receipt_reproduces(_receipt(2.5), None, 2.5) is False
