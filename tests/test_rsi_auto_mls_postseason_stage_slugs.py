import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import pytest

from betting_engine.stake_api import soccer_league


MLS_ROWS = [
    ('major-league-soccer', 'Major League Soccer'),
    ('mls', 'MLS'),
    ('mls-cup', 'MLS Cup'),
    ('mls-cup-playoffs', 'MLS Cup Playoffs'),
    ('major-league-soccer-playoffs', 'Major League Soccer - Playoffs'),
    ('mls-cup-final', 'MLS Cup Final'),
    ('major-league-soccer-final', 'Major League Soccer, Final'),
    ('major-league-soccer-playoffs-2026', 'Major League Soccer Playoffs 2026'),
    ('mls-cup-playoffs-conference-finals', 'MLS Cup Playoffs, Conference Finals'),
    ('mls-cup-playoffs-round-one', 'MLS Cup Playoffs, Round One'),
]


@pytest.mark.parametrize('category', ['usa', ''])
@pytest.mark.parametrize('slug,name', MLS_ROWS)
def test_mls_postseason_stage_containers_map_to_mls(slug, name, category):
    row = {'slug': slug, 'name': name, 'category': category}
    assert soccer_league('soccer', row) == 'MLS'


@pytest.mark.parametrize('slug,name,category', [
    ('leagues-cup', 'Leagues Cup', 'usa'),
    ('us-open-cup', 'US Open Cup', 'usa'),
    ('mls-next-pro', 'MLS Next Pro', 'usa'),
    ('mls-next-pro-cup-final', 'MLS Next Pro Cup Final', 'usa'),
    ('mls-all-star-game', 'MLS All-Star Game', 'usa'),
    ('mls-cup-final', 'MLS Cup Final', 'england'),
    ('mls-cup-final', 'MLS Cup Final Women', 'usa'),
    ('mls-cup-final-reserves', 'MLS Cup Final Reserves', 'usa'),
    ('mls-cup-final-u21', 'MLS Cup Final U21', 'usa'),
])
def test_non_mls_competitions_stay_excluded(slug, name, category):
    row = {'slug': slug, 'name': name, 'category': category}
    assert soccer_league('soccer', row) is None


def test_other_sports_and_leagues_unaffected():
    assert soccer_league('basketball', {'slug': 'mls-cup-final', 'name': 'MLS Cup Final'}) is None
    assert soccer_league('soccer', {'slug': 'premier-league', 'name': 'Premier League', 'category': 'england'}) == 'EPL'
    assert soccer_league('soccer', {'slug': 'fa-cup', 'name': 'FA Cup', 'category': 'england'}) is None
