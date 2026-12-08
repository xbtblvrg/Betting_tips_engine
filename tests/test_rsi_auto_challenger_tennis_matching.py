"""Guards the visible CHALLENGER tennis path so the zero-candidate drop can be
localized: if these pass, the defect lies in Stake fixture/market emission."""
from types import SimpleNamespace

from betting_engine.markets import (
    _stake_contract_rejection,
    _stake_participant_side,
    tennis_player_matches,
)
from betting_engine.stake_api import tennis_league


def _game(home, away, league='CHALLENGER'):
    return SimpleNamespace(home=home, away=away, home_abbr='', away_abbr='', league=league)


def test_challenger_category_routes_to_challenger_league():
    row = {'name': 'Challenger Ottawa', 'slug': 'challenger-ottawa', 'category': 'challenger'}
    assert tennis_league('tennis', row) == 'CHALLENGER'
    assert tennis_league('soccer', row) is None


def test_challenger_stake_label_formats_resolve_to_one_side():
    g = _game('Novak Djokovic', 'Carlos Alcaraz')
    assert _stake_participant_side('Djokovic, Novak', g) == 'home'
    assert _stake_participant_side('Alcaraz C.', g) == 'away'
    assert _stake_participant_side('B\u00e1ez, Sebasti\u00e1n (ARG)', _game('Sebastian Baez', 'Tomas Machac')) == 'home'


def test_lowercase_league_still_uses_tennis_matcher():
    g = _game('Novak Djokovic', 'Carlos Alcaraz', league='challenger')
    assert _stake_participant_side('Djokovic, Novak', g) == 'home'


def test_shared_token_is_ambiguous_not_guessed():
    g = _game('Daniel Altmaier', 'Daniel Galan')
    assert _stake_participant_side('Daniel', g) is None
    assert tennis_player_matches('Altmaier D.', 'Daniel Altmaier')
    assert not tennis_player_matches('Altmaier D.', 'Tomas Machac')


def test_core_tennis_markets_are_not_props():
    for name in ('Winner', 'Total games', 'Set handicap', '1st set - winner', 'Game handicap'):
        assert _stake_contract_rejection({'id': 1, 'name': name, 'specifiers': None, 'outcomes': []}) is None
    assert _stake_contract_rejection({'id': 1, 'name': 'Total aces', 'specifiers': None, 'outcomes': []}) is None
    assert _stake_contract_rejection({'id': 1, 'name': 'Total shots', 'specifiers': None, 'outcomes': []}) == 'unsupported_statistical_prop'
