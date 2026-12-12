import json
import sqlite3
from pathlib import Path

from betting_engine.shadow_market_incubator import get_demoted_segments

DEMOTED_KEY = 'EPL|full_game|asian_lines:asian_handicap'
GRAD_KEY = 'EPL|full_game|spreads'
GRADUATED_AT = '2026-12-05T00:00:00+00:00'


def _seed(data_dir: Path, demoted_at: str) -> None:
    db = data_dir / 'shadow_incubator.sqlite3'
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            'CREATE TABLE demoted_markets (id TEXT, segment_key TEXT, league TEXT, scope TEXT, family TEXT, '
            'sub_family TEXT, demoted_at TEXT, rolling_roi REAL, rolling_pnl REAL, games INTEGER, reason TEXT, stats TEXT)'
        )
        conn.execute(
            'CREATE TABLE graduated_markets (id TEXT PRIMARY KEY, segment_key TEXT, league TEXT, scope TEXT, family TEXT, '
            'sub_family TEXT, graduated_at TEXT, sample_size INTEGER, roi REAL, delta_brier REAL, max_drawdown REAL, '
            'win_rate REAL, stats TEXT)'
        )
        # Genuine (non-synthetic) breakdown demotion booked under a sibling spelling with blank family metadata.
        conn.execute(
            'INSERT INTO demoted_markets VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
            ('dem_epl_ah', DEMOTED_KEY, 'EPL', 'full_game', '', '', demoted_at, -0.25, -6.0, 14,
             'Rolling breakdown circuit breaker', '{}'),
        )
        conn.execute(
            'INSERT INTO graduated_markets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
            ('grad_' + GRAD_KEY, GRAD_KEY, 'EPL', 'full_game', 'spreads', 'spreads', GRADUATED_AT,
             40, 0.18, 0.004, 0.08, 0.58, '{}'),
        )
        conn.commit()
    finally:
        conn.close()
    grad = {
        GRAD_KEY: {
            'id': 'grad_' + GRAD_KEY,
            'segment_key': GRAD_KEY,
            'league': 'EPL',
            'scope': 'full_game',
            'family': 'spreads',
            'sub_family': 'spreads',
            'graduated_at': GRADUATED_AT,
            'sample_size': 40,
            'roi': 0.18,
        }
    }
    (data_dir / 'graduated_markets.json').write_text(json.dumps(grad))


def test_stale_genuine_sibling_demotion_is_superseded_by_later_regraduation(tmp_path):
    _seed(tmp_path, demoted_at='2026-12-01T00:00:00+00:00')
    demoted = get_demoted_segments(tmp_path)
    assert DEMOTED_KEY not in demoted
    assert GRAD_KEY not in demoted


def test_genuine_demotion_after_graduation_still_wins(tmp_path):
    # Control: identical row dated after the graduation must remain demoted (proves the row is loaded).
    _seed(tmp_path, demoted_at='2026-12-08T00:00:00+00:00')
    demoted = get_demoted_segments(tmp_path)
    assert DEMOTED_KEY in demoted
