"""Regression guard: NCAAW identity must survive every discovery/graduation alias path.

If any of these break, NCAAW markets are silently dropped before graduation and
zero-candidate findings become genuine defects rather than governance gating.
"""
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / 'src'
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from betting_engine import stake_api, markets


def test_stake_college_league_classifies_women_slugs_as_ncaaw():
    cases = [
        {'name': 'NCAA Women', 'slug': 'ncaa-women-regular-season'},
        {'name': "NCAA Women's", 'slug': 'ncaa-women'},
        {'name': 'NCAAW', 'slug': 'ncaaw'},
    ]
    for row in cases:
        assert stake_api.college_league('basketball', row) == 'NCAAW', row


def test_stake_college_league_keeps_men_separate():
    assert stake_api.college_league('basketball', {'name': 'NCAA', 'slug': 'ncaa-regular-season'}) == 'NCAAM'
    assert stake_api.college_league('basketball', {'name': 'Something Else', 'slug': 'euroleague'}) is None


def test_stake_ncaaw_tournament_routing_is_consistent():
    assert stake_api.SPORTS['NCAAW'] == 'basketball'
    slug = stake_api.TOURNAMENTS['NCAAW']
    assert stake_api.TOURNAMENT_ALIASES[('basketball', slug)] == 'NCAAW'
    assert 'NCAAW' in stake_api.COLLEGE


def test_graduation_league_aliases_normalize_to_ncaaw():
    for raw in ('CWBB', 'wcbb', ' NCAAWB ', 'ncaaw', 'NCAAW'):
        assert markets._graduation_league(raw) == 'NCAAW', raw
    assert markets._graduation_league('CBB') == 'NCAAM'


def test_polymarket_women_suffix_stripped_only_for_ncaaw():
    assert markets._clean_pm_team('UConn Huskies (W)', 'NCAAW') == 'UConn Huskies'
    assert markets._clean_pm_team('UConn Huskies (W)', 'NCAAM') == 'UConn Huskies (W)'
    assert markets.team_matches(markets._clean_pm_team('UConn Huskies (W)', 'NCAAW'), 'UConn Huskies')


def test_ncaaw_in_supported_model_universe():
    assert 'NCAAW' in markets.SUPPORTED_MODEL_LEAGUES
