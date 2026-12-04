from pathlib import Path

from betting_engine.unified_market_universe import _dormancy_synonym_open_keys


OPEN_KEYS = [
    'EPL|full_game|both_score',
    'EPL|full_game|full_game:both_score',
    'EPL|full_game|bivariate_derivatives:both_teams_to_score',
    'EPL|full_game|totals',
    'EPL|full_game|three_way',
    'MLS|full_game|both_score',
    'EPL|half_1|both_score',
]


def test_btts_active_siblings_count_as_activity_for_wrapper_alias():
    got = _dormancy_synonym_open_keys('EPL', 'full_game', 'both_teams_score', OPEN_KEYS)
    assert set(got) == {
        'EPL|full_game|both_score',
        'EPL|full_game|full_game:both_score',
        'EPL|full_game|bivariate_derivatives:both_teams_to_score',
    }


def test_league_is_case_normalised_and_family_prefix_stripped():
    got = _dormancy_synonym_open_keys('epl', 'full_game', 'bivariate_derivatives:both_teams_score', OPEN_KEYS)
    assert 'EPL|full_game|both_score' in got
    assert 'MLS|full_game|both_score' not in got


def test_no_cross_league_scope_or_family_leakage():
    got = _dormancy_synonym_open_keys('EPL', 'full_game', 'both_score', OPEN_KEYS)
    assert 'MLS|full_game|both_score' not in got
    assert 'EPL|half_1|both_score' not in got
    assert 'EPL|full_game|totals' not in got
    assert 'EPL|full_game|three_way' not in got


def test_non_synonym_family_and_silent_market_yield_nothing():
    assert _dormancy_synonym_open_keys('EPL', 'full_game', 'totals', OPEN_KEYS) == []
    assert _dormancy_synonym_open_keys('EPL', 'full_game', 'both_teams_score', ['EPL|full_game|totals']) == []
    assert _dormancy_synonym_open_keys('EPL', 'full_game', '', OPEN_KEYS) == []


def test_dormancy_guard_is_wired_to_synonym_helper():
    src = Path(__file__).resolve().parents[1] / 'src' / 'betting_engine' / 'unified_market_universe.py'
    text = src.read_text(encoding='utf-8')
    wire_idx = text.find('_dormancy_synonym_open_keys(prof.league, prof.scope, base_fam_chk')
    evict_idx = text.find('Dormant Market Eviction (0 bets across')
    assert wire_idx != -1 and evict_idx != -1
    assert wire_idx < evict_idx
