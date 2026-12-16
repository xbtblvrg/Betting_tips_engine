from betting_engine.unified_market_universe import (
    dormancy_activity_families,
    dormancy_open_key_matches,
)


def test_wrapper_family_counts_member_activity():
    fams = dormancy_activity_families('american_derivatives')
    assert {'american_derivatives', 'spreads', 'moneyline', 'totals'} <= fams


def test_wrapper_matches_member_keys_in_varied_formats():
    fams = dormancy_activity_families('american_derivatives')
    assert dormancy_open_key_matches('NFL|quarter_3|spreads', 'NFL', 'quarter_3', fams)
    assert dormancy_open_key_matches('nfl|quarter_3|american_derivatives:spreads', 'NFL', 'quarter_3', fams)
    assert dormancy_open_key_matches('NFL|Quarter_3|quarter_3:totals', 'NFL', 'quarter_3', fams)
    norm = lambda s: {'q3': 'quarter_3'}.get(str(s).lower().strip(), str(s).lower().strip())
    assert dormancy_open_key_matches('NFL|q3|spreads', 'NFL', 'quarter_3', fams, norm)


def test_no_cross_league_scope_or_family_leakage():
    fams = dormancy_activity_families('american_derivatives')
    assert not dormancy_open_key_matches('NBA|quarter_3|spreads', 'NFL', 'quarter_3', fams)
    assert not dormancy_open_key_matches('NFL|quarter_2|spreads', 'NFL', 'quarter_3', fams)
    assert not dormancy_open_key_matches('NFL|quarter_3|home_total', 'NFL', 'quarter_3', fams)
    assert not dormancy_open_key_matches('NFL|spreads', 'NFL', 'quarter_3', fams)


def test_concrete_family_not_broadened():
    fams = dormancy_activity_families('spreads')
    assert fams == {'spreads'}
    assert not dormancy_open_key_matches('NFL|quarter_3|moneyline', 'NFL', 'quarter_3', fams)


def test_synonyms_preserved():
    fams = dormancy_activity_families('bivariate_derivatives:both_teams_score')
    assert {'both_score', 'both_teams_score', 'both_teams_to_score', 'btts'} <= fams
    assert 'draw_no_bet' not in fams


def test_normalizer_failure_falls_back():
    def boom(_s):
        raise ValueError('bad scope')
    fams = dormancy_activity_families('american_derivatives')
    assert dormancy_open_key_matches('NFL|QUARTER_3|moneyline', 'NFL', 'quarter_3', fams, boom)
    assert dormancy_activity_families('') == set()
