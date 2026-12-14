from betting_engine.stake_api import college_league


def _row(name, slug):
    return {'name': name, 'slug': slug, 'enabled': True}


def test_compact_mens_college_basketball_tokens_map_to_ncaam():
    for name, slug in (('NCAAB', 'ncaab'), ('NCAAMB', 'ncaamb'),
                       ('College Basketball', 'college-basketball'),
                       ('CBB', 'cbb'), ('NCAAB Regular Season', 'ncaab-regular-season')):
        assert college_league('basketball', _row(name, slug)) == 'NCAAM', slug


def test_compact_womens_college_basketball_tokens_map_to_ncaaw():
    for name, slug in (('NCAAWB', 'ncaawb'), ('CWBB', 'cwbb'), ('WCBB', 'wcbb'),
                       ('College Basketball Women', 'college-basketball-women')):
        assert college_league('basketball', _row(name, slug)) == 'NCAAW', slug


def test_existing_college_basketball_slugs_unchanged():
    assert college_league('basketball', _row('NCAA Regular Season', 'ncaa-regular-season')) == 'NCAAM'
    assert college_league('basketball', _row('NCAA', 'ncaa')) == 'NCAAM'
    assert college_league('basketball', _row('NCAAM', 'ncaam')) == 'NCAAM'
    assert college_league('basketball', _row('NCAA Women Regular Season', 'ncaa-women-regular-season')) == 'NCAAW'
    assert college_league('basketball', _row('NCAAW', 'ncaaw')) == 'NCAAW'


def test_professional_and_esport_basketball_rows_stay_unmapped():
    for name, slug in (('NBA', 'nba'), ('WNBA', 'wnba'), ('NBA G League', 'nba-g-league'),
                       ('NBA 2K', 'nba-2k'), ('Euroleague', 'euroleague')):
        assert college_league('basketball', _row(name, slug)) is None, slug


def test_football_branch_unchanged():
    assert college_league('american-football', _row('NCAA Regular', 'ncaa-regular')) == 'NCAAF'
    assert college_league('american-football', _row('NFL', 'nfl')) is None
    # Basketball-only tokens must not opt football rows into NCAAF.
    assert college_league('american-football', _row('NCAAB', 'ncaab')) is None
