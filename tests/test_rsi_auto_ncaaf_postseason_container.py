try:
    from betting_engine.stake_api import college_league
except ImportError:  # pragma: no cover - layout fallback
    from src.betting_engine.stake_api import college_league

import pytest


@pytest.mark.parametrize('row', [
    {'name': 'Bowl Games', 'slug': 'bowl-games'},
    {'name': 'Bowls', 'slug': 'bowls'},
    {'name': 'CFP', 'slug': 'cfp'},
    {'name': 'FBS Playoffs', 'slug': 'fbs-playoffs'},
    {'name': 'FCS Playoffs', 'slug': 'fcs-playoffs'},
    {'name': 'Rose Bowl', 'slug': 'rose-bowl'},
])
def test_postseason_college_football_containers_map_to_ncaaf(row):
    assert college_league('american-football', row) == 'NCAAF'


@pytest.mark.parametrize('row', [
    {'name': 'NCAA Regular', 'slug': 'ncaa-regular'},
    {'name': 'NCAA', 'slug': 'ncaa'},
    {'name': 'College Football', 'slug': 'college-football'},
])
def test_existing_ncaaf_containers_still_map(row):
    assert college_league('american-football', row) == 'NCAAF'


@pytest.mark.parametrize('row', [
    {'name': 'Pro Bowl', 'slug': 'pro-bowl'},
    {'name': 'Probowl', 'slug': 'probowl'},
    {'name': 'Super Bowl', 'slug': 'super-bowl'},
    {'name': 'Superbowl Outright', 'slug': 'superbowl-outright'},
    {'name': 'NFL', 'slug': 'nfl'},
    {'name': 'NFL Bowl Specials', 'slug': 'nfl-bowl-specials'},
    {'name': 'Arena League', 'slug': 'arena-league'},
])
def test_professional_football_containers_stay_unmapped(row):
    assert college_league('american-football', row) is None


def test_bowl_vocabulary_does_not_leak_into_other_sports():
    assert college_league('basketball', {'name': 'Bowl Games', 'slug': 'bowl-games'}) is None
    assert college_league('basketball', {'name': 'NBA', 'slug': 'nba'}) is None
