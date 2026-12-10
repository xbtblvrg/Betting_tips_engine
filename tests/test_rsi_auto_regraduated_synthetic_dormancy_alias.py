"""Regression: a re-graduated Tier 3 market must not stay $0-quarantined by a stale synthetic
dormancy row booked under an equivalent sibling spelling (regraduated_tier3_zero_stake_block:EPL:spreads).
"""
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / 'src'
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import pytest

from betting_engine import shadow_market_incubator as smi

DORMANT_REASON = 'Dormant Market Eviction: 0 live decisions in observation window'
DEMOTED_AT = '2026-12-01T00:00:00+00:00'
REGRADUATED_AT = '2026-12-05T00:00:00+00:00'
OLD_GRADUATED_AT = '2026-11-20T00:00:00+00:00'


def _dormant(key, league, scope, family, sub_family, demoted_at=DEMOTED_AT):
    return {
        'id': f'dem_{key}', 'segment_key': key, 'league': league, 'scope': scope,
        'family': family, 'sub_family': sub_family, 'demoted_at': demoted_at,
        'rolling_roi': 0.0, 'rolling_pnl': 0.0, 'games': 0, 'reason': DORMANT_REASON, 'stats': {},
    }


def _grad(key, league, scope, family, sub_family, graduated_at):
    return {
        'id': f'grad_{key}', 'segment_key': key, 'league': league, 'scope': scope,
        'family': family, 'sub_family': sub_family, 'graduated_at': graduated_at,
        'initial_tier': 'EXPLORATION', 'stats': {},
    }


def _patch(monkeypatch, demoted, graduated):
    monkeypatch.setattr(smi, 'load_demoted_markets', lambda data_dir=None: dict(demoted))
    monkeypatch.setattr(smi, 'load_graduated_markets', lambda data_dir=None: dict(graduated))


SIBLINGS = [
    ('EPL|full_game|full_game:spreads', 'spreads', 'full_game:spreads'),
    ('EPL|full_game|handicap', 'handicap', 'handicap'),
    ('EPL|full_game|asian_lines:asian_handicap', 'asian_lines', 'asian_handicap'),
]


@pytest.mark.parametrize('dem_key,family,sub_family', SIBLINGS)
def test_later_regraduation_lifts_sibling_spelling_dormancy(monkeypatch, tmp_path, dem_key, family, sub_family):
    demoted = {dem_key: _dormant(dem_key, 'EPL', 'full_game', family, sub_family)}
    graduated = {'EPL|full_game|spreads': _grad('EPL|full_game|spreads', 'EPL', 'full_game', 'spreads', 'spreads', REGRADUATED_AT)}
    _patch(monkeypatch, demoted, graduated)
    assert dem_key not in smi.get_demoted_segments(tmp_path)


@pytest.mark.parametrize('dem_key,family,sub_family', SIBLINGS)
def test_dormancy_after_graduation_still_blocks(monkeypatch, tmp_path, dem_key, family, sub_family):
    demoted = {dem_key: _dormant(dem_key, 'EPL', 'full_game', family, sub_family)}
    graduated = {'EPL|full_game|spreads': _grad('EPL|full_game|spreads', 'EPL', 'full_game', 'spreads', 'spreads', OLD_GRADUATED_AT)}
    _patch(monkeypatch, demoted, graduated)
    assert dem_key in smi.get_demoted_segments(tmp_path)


def test_other_league_graduation_does_not_lift(monkeypatch, tmp_path):
    dem_key = 'EPL|full_game|full_game:spreads'
    demoted = {dem_key: _dormant(dem_key, 'EPL', 'full_game', 'spreads', 'full_game:spreads')}
    graduated = {'MLS|full_game|spreads': _grad('MLS|full_game|spreads', 'MLS', 'full_game', 'spreads', 'spreads', REGRADUATED_AT)}
    _patch(monkeypatch, demoted, graduated)
    assert dem_key in smi.get_demoted_segments(tmp_path)


def test_other_family_graduation_does_not_lift(monkeypatch, tmp_path):
    dem_key = 'EPL|full_game|handicap'
    demoted = {dem_key: _dormant(dem_key, 'EPL', 'full_game', 'handicap', 'handicap')}
    graduated = {'EPL|full_game|totals': _grad('EPL|full_game|totals', 'EPL', 'full_game', 'totals', 'totals', REGRADUATED_AT)}
    _patch(monkeypatch, demoted, graduated)
    assert dem_key in smi.get_demoted_segments(tmp_path)


def test_container_wide_dormancy_not_lifted_by_single_subfamily(monkeypatch, tmp_path):
    dem_key = 'EPL|full_game|asian_lines'
    demoted = {dem_key: _dormant(dem_key, 'EPL', 'full_game', 'asian_lines', '')}
    graduated = {'EPL|full_game|spreads': _grad('EPL|full_game|spreads', 'EPL', 'full_game', 'spreads', 'spreads', REGRADUATED_AT)}
    _patch(monkeypatch, demoted, graduated)
    assert dem_key in smi.get_demoted_segments(tmp_path)


def test_exact_key_regraduation_still_lifts(monkeypatch, tmp_path):
    dem_key = 'EPL|full_game|spreads'
    demoted = {dem_key: _dormant(dem_key, 'EPL', 'full_game', 'spreads', 'spreads')}
    graduated = {dem_key: _grad(dem_key, 'EPL', 'full_game', 'spreads', 'spreads', REGRADUATED_AT)}
    _patch(monkeypatch, demoted, graduated)
    assert dem_key not in smi.get_demoted_segments(tmp_path)
