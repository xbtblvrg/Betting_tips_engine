import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from betting_engine.shadow_market_incubator import get_demoted_segments


def _make_db(data_dir, rows):
    db = data_dir / 'shadow_incubator.sqlite3'
    with closing(sqlite3.connect(str(db))) as conn:
        conn.execute(
            "CREATE TABLE demoted_markets (id TEXT, segment_key TEXT, league TEXT, scope TEXT, family TEXT, "
            "sub_family TEXT, demoted_at TEXT, rolling_roi REAL, rolling_pnl REAL, games INTEGER, reason TEXT, stats TEXT)"
        )
        conn.executemany("INSERT INTO demoted_markets VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.commit()


def _now():
    return datetime.now(timezone.utc).isoformat()


def test_synthetic_dormant_wrapper_does_not_contaminate_active_siblings(tmp_path):
    _make_db(tmp_path, [(
        'dem_1', 'EPL|half_1|asian_lines', 'EPL', 'half_1', 'asian_lines', 'asian_lines', _now(),
        0.0, 0.0, 0,
        'Unified Universe Auto-Sync: Dormant Market Eviction (0 bets across 5 games post-grad) - Quarantined to R&D ($0.00)',
        json.dumps({}),
    )])
    segs = get_demoted_segments(tmp_path)
    assert 'EPL|half_1|asian_lines' in segs
    for sib in (
        'EPL|half_1|spreads',
        'EPL|half_1|asian_lines:asian_handicap',
        'EPL|half_1|american_derivatives:spreads',
        'EPL|half_1|half_1:spreads',
    ):
        assert sib not in segs, sib


def test_genuine_drawdown_demotion_still_reported(tmp_path):
    _make_db(tmp_path, [(
        'dem_2', 'EPL|half_1|spreads', 'EPL', 'half_1', 'spreads', 'spreads', _now(),
        -0.45, -6.0, 6,
        'Live Drawdown Demotion (-45.0% ROI, -3.6U over 6 games) - Quarantined ($0.00)',
        json.dumps({}),
    )])
    segs = get_demoted_segments(tmp_path)
    assert 'EPL|half_1|spreads' in segs


def test_empty_demoted_table_returns_empty_set(tmp_path):
    _make_db(tmp_path, [])
    assert get_demoted_segments(tmp_path) == set()
