"""Regression: MLS postseason containers must map to MLS, not vanish."""
import pathlib
import sys

try:
    from betting_engine.stake_api import soccer_league
except ImportError:  # pragma: no cover - src layout fallback
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'src'))
    from betting_engine.stake_api import soccer_league

import pytest


@pytest.mark.parametrize('row', [
    {'slug': 'major-league-soccer', 'name': 'Major League Soccer', 'category': 'usa'},
    {'slug': 'mls', 'name': 'MLS', 'category': 'usa'},
    {'slug': 'mls-cup', 'name': 'MLS Cup', 'category': 'usa'},
    {'slug': 'mls-cup-playoffs', 'name': 'MLS Cup Playoffs', 'category': 'usa'},
    {'slug': 'major-league-soccer-playoffs', 'name': 'Major League Soccer - Playoffs', 'category': 'usa'},
    {'slug': 'mls-cup-play-offs', 'name': 'MLS Cup, Play-offs', 'category': {'slug': 'usa'}},
    {'slug': 'mls-cup', 'name': 'MLS Cup'},
])
def test_mls_regular_and_postseason_containers_map_to_mls(row):
    assert soccer_league('soccer', row) == 'MLS'


@pytest.mark.parametrize('row', [
    {'slug': 'us-open-cup', 'name': 'US Open Cup', 'category': 'usa'},
    {'slug': 'leagues-cup', 'name': 'Leagues Cup', 'category': 'usa'},
    {'slug': 'mls-next-pro', 'name': 'MLS Next Pro', 'category': 'usa'},
    {'slug': 'mls-cup', 'name': 'MLS Cup', 'category': 'england'},
    {'slug': 'mls-cup', 'name': 'MLS Cup Women', 'category': 'usa'},
    {'slug': 'mls-cup-u21', 'name': 'MLS Cup U21', 'category': 'usa'},
    {'slug': 'nwsl', 'name': 'NWSL', 'category': 'usa'},
])
def test_non_mls_or_quarantined_containers_stay_unmapped(row):
    assert soccer_league('soccer', row) is None


def test_non_soccer_sport_is_never_mls():
    assert soccer_league('basketball', {'slug': 'mls-cup', 'name': 'MLS Cup', 'category': 'usa'}) is None


def test_other_soccer_leagues_unchanged():
    assert soccer_league('soccer', {'slug': 'premier-league', 'name': 'Premier League', 'category': 'england'}) == 'EPL'
    assert soccer_league('soccer', {'slug': 'fa-cup', 'name': 'FA Cup', 'category': 'england'}) is None
    assert soccer_league('soccer', {'slug': 'serie-a', 'name': 'Serie A', 'category': 'italy'}) == 'SERIEA'
