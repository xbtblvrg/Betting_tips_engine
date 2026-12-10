"""Regression: regraduated_tier3_zero_stake_block:EPL:spreads.

A synthetic 0-bet dormancy row booked under a canonical alias spelling of a contract that was
re-graduated strictly later must not re-enter get_demoted_segments (which feeds the $0.00
demoted-market clamp in outcome_sizing). A dormancy row dated after the graduation must still apply.
"""
import importlib

import pytest

try:
    from betting_engine import shadow_market_incubator as smi
except ImportError:  # pragma: no cover - alternate layout
    from src.betting_engine import shadow_market_incubator as smi

contracts = importlib.import_module(smi.__name__.rsplit('.', 1)[0] + '.contracts')

GRAD_KEY = 'EPL|full_game|spreads'
EARLY = '2026-11-01T00:00:00+00:00'
LATE = '2026-12-05T00:00:00+00:00'


def _eligible_alias():
    """An alias of EPL spreads that literal-key and equivalent-family triple matching cannot resolve."""
    for a in sorted(contracts.canonical_segment_aliases('EPL', 'full_game', 'spreads')):
        if a == GRAD_KEY:
            continue
        parts = str(a).split('|')
        if len(parts) != 3 or smi._demotion_equiv_family(parts[2]) != 'spreads':
            return a
    return None


def _patch(monkeypatch, alias, demoted_at, graduated_at):
    demoted = {
        alias: {
            'id': 'dorm_1', 'segment_key': alias, 'league': 'EPL', 'scope': 'full_game',
            'family': 'asian_lines', 'sub_family': '', 'demoted_at': demoted_at,
            'rolling_roi': 0.0, 'rolling_pnl': 0.0, 'games': 0,
            'reason': 'Dormant Market Eviction: no live activity', 'stats': {},
        }
    }
    graduated = {
        GRAD_KEY: {
            'segment_key': GRAD_KEY, 'league': 'EPL', 'scope': 'full_game',
            'family': 'spreads', 'sub_family': 'spreads', 'graduated_at': graduated_at,
        }
    }
    monkeypatch.setattr(smi, 'load_demoted_markets', lambda *a, **k: dict(demoted))
    monkeypatch.setattr(smi, 'load_graduated_markets', lambda *a, **k: dict(graduated))


def test_later_regraduation_supersedes_alias_dormancy_row(monkeypatch, tmp_path):
    alias = _eligible_alias()
    if alias is None:
        pytest.skip('no alias spelling outside literal/triple precedence for EPL spreads')
    _patch(monkeypatch, alias, demoted_at=EARLY, graduated_at=LATE)
    demoted = smi.get_demoted_segments(tmp_path)
    assert alias not in demoted
    assert not (contracts.canonical_segment_aliases('EPL', 'full_game', 'spreads') & demoted)


def test_dormancy_after_graduation_still_applies(monkeypatch, tmp_path):
    alias = _eligible_alias()
    if alias is None:
        pytest.skip('no alias spelling outside literal/triple precedence for EPL spreads')
    _patch(monkeypatch, alias, demoted_at=LATE, graduated_at=EARLY)
    assert alias in smi.get_demoted_segments(tmp_path)
