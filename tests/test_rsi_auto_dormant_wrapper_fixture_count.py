import json
import sqlite3
from contextlib import closing

import pytest

from betting_engine.contracts import is_supported_stake_contract
from betting_engine.shadow_market_incubator import (
    _is_synthetic_zero_bet_dormancy,
    load_graduated_markets,
)

GRAD_AT = '2026-11-20T00:00:00+00:00'
DEM_AT = '2026-12-01T00:00:00+00:00'

GRAD_ROWS = [
    ('EPL|full_game|bivariate_derivatives:both_teams_score', 'EPL', 'full_game', 'bivariate_derivatives', 'both_teams_score'),
    ('EPL|full_game|both_score', 'EPL', 'full_game', 'both_score', 'both_score'),
    ('EPL|full_game|totals', 'EPL', 'full_game', 'totals', 'totals'),
]


def _build_db(tmp_path):
    db = tmp_path / 'shadow_incubator.sqlite3'
    with closing(sqlite3.connect(str(db))) as c:
        c.execute('CREATE TABLE graduated_markets (id TEXT, segment_key TEXT PRIMARY KEY, league TEXT, scope TEXT, family TEXT, sub_family TEXT, graduated_at TEXT, sample_size INTEGER, roi REAL, delta_brier REAL, max_drawdown REAL, win_rate REAL, stats TEXT)')
        c.execute('CREATE TABLE demoted_markets (id TEXT, segment_key TEXT, league TEXT, scope TEXT, family TEXT, sub_family TEXT, demoted_at TEXT, rolling_roi REAL, rolling_pnl REAL, games INTEGER, reason TEXT, stats TEXT)')
        for sk, lg, sc, fam, sf in GRAD_ROWS:
            c.execute('INSERT INTO graduated_markets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                      ('grad_' + sk, sk, lg, sc, fam, sf, GRAD_AT, 25, 0.05, 0.002, 0.1, 0.55, json.dumps({})))
        # Synthetic dormancy on the wrapper; games carries the fixture count (7), not the bet count.
        c.execute('INSERT INTO demoted_markets VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                  ('d1', 'EPL|full_game|bivariate_derivatives', 'EPL', 'full_game', 'bivariate_derivatives', 'both_teams_score', DEM_AT, 0.0, 0.0, 7,
                   'Unified Universe Auto-Sync: Dormant Market Eviction (0 bets across 7 games post-grad) - Quarantined to R&D ($0.00)', '{}'))
        # Genuine loss demotion must still purge its graduated segment (negative control).
        c.execute('INSERT INTO demoted_markets VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                  ('d2', 'EPL|full_game|asian_lines:totals', 'EPL', 'full_game', 'asian_lines', 'totals', DEM_AT, -0.12, -6.0, 12,
                   'Live Drawdown Demotion (-12.0% ROI, -3.0U over 12 games)', '{}'))
        c.commit()
    return db


def _supported(sk, lg, sc, fam, sf):
    try:
        return bool(is_supported_stake_contract(lg, sc, fam, sf))
    except Exception:
        return False


def test_dormant_wrapper_with_fixture_count_does_not_purge_active_btts_siblings(tmp_path):
    _build_db(tmp_path)
    grads = load_graduated_markets(tmp_path)
    btts = [r for r in GRAD_ROWS[:2] if _supported(*r)]
    if not btts:
        pytest.skip('BTTS contracts not supported in this build')
    for r in btts:
        assert r[0] in grads, f'{r[0]} wrongly purged by synthetic wrapper dormancy'
    with closing(sqlite3.connect(str(tmp_path / 'shadow_incubator.sqlite3'))) as c:
        db_keys = {row[0] for row in c.execute('SELECT segment_key FROM graduated_markets')}
    for r in btts:
        assert r[0] in db_keys


def test_genuine_loss_demotion_still_purges_sibling(tmp_path):
    _build_db(tmp_path)
    if not _supported(*GRAD_ROWS[2]):
        pytest.skip('totals contract not supported in this build')
    grads = load_graduated_markets(tmp_path)
    assert 'EPL|full_game|totals' not in grads


def test_synthetic_predicate_ignores_fixture_count():
    assert _is_synthetic_zero_bet_dormancy({'games': 7, 'reason': 'Dormant Market Eviction (0 bets across 7 games post-grad)'})
    assert not _is_synthetic_zero_bet_dormancy({'games': 12, 'reason': 'Live Drawdown Demotion'})
