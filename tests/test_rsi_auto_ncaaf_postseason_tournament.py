"""Regression: NCAAF postseason tournaments must map to NCAAF, not be dropped."""
try:
    from betting_engine.stake_api import college_league
except ImportError:  # pragma: no cover - layout fallback
    from src.betting_engine.stake_api import college_league


def _t(name, slug):
    return {'name': name, 'slug': slug, 'enabled': True}


def test_compact_ncaaf_postseason_slug_maps_to_ncaaf():
    assert college_league('american-football', _t('NCAAF Bowl Games', 'ncaaf-bowl-games')) == 'NCAAF'


def test_college_football_playoff_label_maps_to_ncaaf():
    assert college_league('american-football', _t('College Football Playoff', 'college-football-playoff')) == 'NCAAF'
    assert college_league('american-football', _t('CFB Bowls', 'cfb-bowls')) == 'NCAAF'


def test_existing_football_mappings_preserved():
    assert college_league('american-football', _t('NCAA Regular', 'ncaa-regular')) == 'NCAAF'
    assert college_league('american-football', _t('NCAA', 'ncaa')) == 'NCAAF'


def test_pro_football_rows_not_captured():
    assert college_league('american-football', _t('NFL', 'nfl')) is None
    assert college_league('american-football', _t('Pro Bowl', 'pro-bowl')) is None
    assert college_league('american-football', _t('NFL Preseason', 'nfl-preseason')) is None


def test_basketball_mapping_unchanged():
    assert college_league('basketball', _t('NCAA Regular Season', 'ncaa-regular-season')) == 'NCAAM'
    assert college_league('basketball', _t('NCAA Women Regular Season', 'ncaa-women-regular-season')) == 'NCAAW'
    assert college_league('basketball', _t('NCAAW', 'ncaaw')) == 'NCAAW'
    assert college_league('basketball', _t('College Football', 'college-football')) is None
