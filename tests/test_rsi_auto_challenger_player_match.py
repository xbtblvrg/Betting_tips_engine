from types import SimpleNamespace

from betting_engine.markets import _stake_participant_side, tennis_player_matches


def _game(home, away, league='CHALLENGER'):
    return SimpleNamespace(league=league, home=home, away=away, home_abbr='', away_abbr='')


def test_diacritic_labels_match_ascii_schedule_names():
    assert tennis_player_matches('Báez, Sebastián', 'Sebastian Baez')
    assert tennis_player_matches('Machač T.', 'Tomas Machac')


def test_apostrophe_surnames_match_across_quote_styles():
    assert tennis_player_matches('O’Connell, Christopher', "Christopher O'Connell")


def test_distinct_players_still_do_not_match():
    assert not tennis_player_matches('Báez, Sebastián', 'Tomas Machac')


def test_shared_country_code_does_not_make_side_ambiguous():
    game = _game('Sebastian Baez (ARG)', 'Thiago Tirante (ARG)')
    assert _stake_participant_side('Tirante T. (ARG)', game) == 'away'
    assert _stake_participant_side('Báez, Sebastián', game) == 'home'


def test_label_naming_both_players_stays_unresolved():
    game = _game('Sebastian Baez', 'Thiago Tirante')
    assert _stake_participant_side('Baez / Tirante', game) is None
