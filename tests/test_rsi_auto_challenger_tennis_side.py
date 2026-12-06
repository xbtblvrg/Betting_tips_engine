from types import SimpleNamespace

from betting_engine.markets import _stake_categorical_side


def _game(league, home, away):
    return SimpleNamespace(league=league, home=home, away=away, home_abbr='', away_abbr='')


def test_challenger_lastname_first_labels_resolve_to_sides():
    g = _game('CHALLENGER', 'Novak Djokovic', 'Carlos Alcaraz')
    assert _stake_categorical_side('three_way', 'Djokovic, Novak', g) == 'home'
    assert _stake_categorical_side('three_way', 'Alcaraz C.', g) == 'away'


def test_challenger_set_handicap_strips_line_and_matches_player():
    g = _game('CHALLENGER', 'Novak Djokovic', 'Carlos Alcaraz')
    assert _stake_categorical_side('set_handicap', 'Alcaraz, Carlos (+1.5)', g) == 'away'
    assert _stake_categorical_side('set_handicap', 'Djokovic, Novak (-1.5)', g) == 'home'


def test_tennis_ambiguous_shared_surname_is_rejected():
    g = _game('CHALLENGER', 'Alexander Zverev', 'Mischa Zverev')
    assert _stake_categorical_side('three_way', 'Zverev', g) is None


def test_tennis_unrelated_label_is_unmatched():
    g = _game('ATP', 'Novak Djokovic', 'Carlos Alcaraz')
    assert _stake_categorical_side('three_way', 'Sinner, Jannik', g) is None


def test_team_sports_do_not_use_loose_player_matching():
    g = _game('NBA', 'Los Angeles Lakers', 'Boston Celtics')
    assert _stake_categorical_side('three_way', 'Angeles Fans', g) is None
    assert _stake_categorical_side('three_way', 'Boston Celtics', g) == 'away'
