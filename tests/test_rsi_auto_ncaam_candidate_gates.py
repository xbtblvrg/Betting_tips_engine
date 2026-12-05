from betting_engine.markets import _market_is_graduated, _stake_contract_rejection


def _meta(league, scope='Overtime', family='spreads', sub_family='spreads'):
    return {'league': league, 'scope': scope, 'family': family,
            'sub_family': sub_family, 'stats': {}}


def _market(name):
    return {'id': '1', 'name': name, 'outcomes': [], 'specifiers': None}


def test_alias_league_codes_graduate_for_ncaam():
    assert _market_is_graduated(_meta('NCAAB'), 'NCAAM', 'Overtime', 'spreads', 'Handicap')
    assert _market_is_graduated(_meta('CBB'), 'NCAAM', 'Overtime', 'spreads', 'Handicap')
    assert _market_is_graduated(_meta('ncaam'), 'NCAAM', 'Overtime', 'spreads', 'Handicap')


def test_scope_label_variants_match():
    meta = _meta('NCAAM', scope='(incl. overtime)', family='totals', sub_family='totals')
    assert _market_is_graduated(meta, 'NCAAM', 'Overtime', 'totals', 'Total')


def test_distinct_leagues_and_scopes_still_rejected():
    assert not _market_is_graduated(_meta('NCAAW'), 'NCAAM', 'Overtime', 'spreads', 'Handicap')
    assert not _market_is_graduated(_meta('NBA'), 'NCAAM', 'Overtime', 'spreads', 'Handicap')
    assert not _market_is_graduated(_meta('NCAAM', scope='Regular Time'), 'NCAAM', 'Overtime', 'spreads', 'Handicap')


def test_team_names_containing_prop_tokens_are_not_props():
    assert _stake_contract_rejection(_market('Louisville Cardinals total (incl. overtime)')) is None
    assert _stake_contract_rejection(_market('Whitworth Pirates total')) is None
    assert _stake_contract_rejection(_market('Handicap (incl. overtime)')) is None


def test_genuine_props_still_rejected():
    for name in ('Total rebounds', 'Player assists (incl. overtime)', 'Total corners',
                 'Throw-in handicap', 'Home run 1x2', 'Player hits'):
        assert _stake_contract_rejection(_market(name)) == 'unsupported_statistical_prop', name
