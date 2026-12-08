from betting_engine.scope_markets import named_scopes

HOME, AWAY = 'Duke Blue Devils', 'North Carolina Tar Heels'


def test_ncaa_plain_titles_are_explicit_regulation_scope():
    for league in ('NCAAM', 'NCAAW'):
        scopes = named_scopes(league, HOME, AWAY)
        assert scopes['Winner'] == ('regulation', 'moneyline')
        assert scopes['Handicap'] == ('regulation', 'spreads')
        assert scopes['Total'] == ('regulation', 'totals')
        assert scopes[f'{HOME} Total'] == ('regulation', 'home_total')
        assert scopes[f'{AWAY} total'] == ('regulation', 'away_total')


def test_ncaa_overtime_team_totals_are_full_game_in_all_casings():
    for league in ('NCAAM', 'NCAAW'):
        scopes = named_scopes(league, HOME, AWAY)
        for tot in ('Total', 'total'):
            for suffix in ('Incl. Overtime', 'incl. Overtime', 'incl. overtime'):
                assert scopes[f'{HOME} {tot} ({suffix})'] == ('full_game', 'home_total')
                assert scopes[f'{AWAY} {tot} ({suffix})'] == ('full_game', 'away_total')


def test_ncaa_period_scopes_unchanged():
    m = named_scopes('NCAAM', HOME, AWAY)
    assert m['1st Half - Winner'] == ('half_1', 'moneyline')
    assert m['2nd Half - Total (Incl. Overtime)'] == ('half_2_ot', 'totals')
    assert '1st Quarter - Winner' not in m
    w = named_scopes('NCAAW', HOME, AWAY)
    assert w['1st Quarter - Winner'] == ('quarter_1', 'moneyline')
    assert w['4th Quarter - Total (incl. overtime)'] == ('quarter_4_ot', 'totals')


def test_other_leagues_unaffected():
    nba = named_scopes('NBA', HOME, AWAY)
    assert nba['Winner'] == ('regulation', 'moneyline')
    assert nba[f'{HOME} Total'] == ('full_game', 'home_total')
    mlb = named_scopes('MLB', HOME, AWAY)
    assert 'Winner' not in mlb
    atp = named_scopes('ATP', 'Novak Djokovic', 'Carlos Alcaraz')
    assert atp['Winner'] == ('full_game', 'moneyline')
