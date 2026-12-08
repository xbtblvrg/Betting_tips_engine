from types import SimpleNamespace

from betting_engine.markets import team_matches, normalize, _stake_participant_side
from betting_engine.team_identity import compact, strip_gender_marker


def test_stake_womens_label_matches_bare_schedule_name():
    assert team_matches('UConn Huskies (W)', 'UConn Huskies')
    assert team_matches('South Carolina Gamecocks (Women)', 'South Carolina Gamecocks')
    assert team_matches("Iowa Hawkeyes [Women's]", 'Iowa Hawkeyes')


def test_compact_and_normalize_ignore_trailing_gender_marker():
    assert compact('Iowa Hawkeyes (W)') == compact('Iowa Hawkeyes') == 'iowahawkeyes'
    assert normalize('Iowa Hawkeyes (W)') == normalize('Iowa Hawkeyes') == 'iowahawkeyes'


def test_ncaaw_participant_side_resolves_both_teams():
    game = SimpleNamespace(home='UConn Huskies', away='Notre Dame Fighting Irish',
                           home_abbr='CONN', away_abbr='ND', league='NCAAW')
    assert _stake_participant_side('UConn Huskies (W)', game) == 'home'
    assert _stake_participant_side('Notre Dame Fighting Irish (W)', game) == 'away'


def test_marker_strip_does_not_create_cross_team_identity():
    assert not team_matches('UConn Huskies (W)', 'Washington Huskies')
    assert not team_matches('Los Angeles Lakers', 'LA Clippers')


def test_only_bracketed_trailing_designation_is_removed():
    assert strip_gender_marker('William & Mary Tribe') == 'William & Mary Tribe'
    assert strip_gender_marker('Western Michigan W') == 'Western Michigan W'
    assert strip_gender_marker('Washington (W) Huskies') == 'Washington (W) Huskies'
    assert compact(None) == 'none'
