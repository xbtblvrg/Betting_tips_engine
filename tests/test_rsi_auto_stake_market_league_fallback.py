try:
    from betting_engine import presentation
except ImportError:  # pragma: no cover - alternate layout
    from src.betting_engine import presentation


def test_null_league_recovers_from_game_id_prefix():
    tip = {'game_id': 'NBA:401909452', 'league': None, 'market': 'moneyline'}
    out = presentation.stake_market(tip)
    assert out['league_url'] == 'https://stake.com/sports/basketball/usa/nba'
    assert out['name'] == 'Winner (Incl. Overtime)'


def test_null_league_accepts_valid_stake_event_url():
    url = 'https://stake.com/sports/basketball/usa/nba/12345-lakers-celtics'
    tip = {'game_id': 'NBA:401909452', 'league': None, 'market': 'moneyline',
           'reference_platform': 'Stake.com', 'reference_url': url}
    out = presentation.stake_market(tip)
    assert out['event_url'] == url
    assert out['bet_link_scope'] == 'event'


def test_explicit_league_is_never_overridden():
    tip = {'game_id': 'NBA:1', 'league': 'WNBA', 'market': 'moneyline'}
    out = presentation.stake_market(tip)
    assert out['league_url'] == 'https://stake.com/sports/basketball/usa/wnba'


def test_unknown_or_malformed_prefix_keeps_league_unresolved():
    for gid in ('XYZ:1', 'nba:1', '401909452', None, 12345):
        tip = {'game_id': gid, 'league': None, 'market': 'moneyline'}
        out = presentation.stake_market(tip)
        assert out['league_url'] == 'https://stake.com/sports/'
        assert out['name'] == 'Winner'
