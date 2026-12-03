from betting_engine.unified_market_universe import dormancy_sibling_alias_keys


def test_asian_handicap_dormancy_covers_active_spread_siblings():
    keys = set(dormancy_sibling_alias_keys('EPL', 'half_1', 'asian_lines:asian_handicap'))
    for active_sibling in (
        'EPL|half_1|american_derivatives:spreads',
        'EPL|half_1|half_1:spreads',
        'EPL|half_1|spreads',
    ):
        assert active_sibling in keys


def test_leaf_family_input_matches_wrapped_input():
    assert set(dormancy_sibling_alias_keys('epl', 'half_1', 'asian_handicap')) == set(
        dormancy_sibling_alias_keys('EPL', 'half_1', 'asian_lines:asian_handicap')
    )


def test_sibling_groups_do_not_cross_contaminate():
    spread_keys = set(dormancy_sibling_alias_keys('EPL', 'half_1', 'spreads'))
    total_keys = set(dormancy_sibling_alias_keys('EPL', 'half_1', 'asian_total'))
    assert not any(k.endswith('totals') or k.endswith('asian_total') for k in spread_keys)
    assert not any(k.endswith('spreads') or k.endswith('handicap') for k in total_keys)
    assert 'EPL|half_1|half_1:totals' in total_keys


def test_scope_and_league_are_isolated():
    keys = dormancy_sibling_alias_keys('EPL', 'half_1', 'asian_handicap')
    assert all(k.startswith('EPL|half_1|') for k in keys)


def test_non_equivalent_families_have_no_siblings():
    assert dormancy_sibling_alias_keys('EPL', 'half_1', 'moneyline') == []
    assert dormancy_sibling_alias_keys('NBA', 'full_game', 'home_total') == []
    assert dormancy_sibling_alias_keys('EPL', 'half_1', '') == []
