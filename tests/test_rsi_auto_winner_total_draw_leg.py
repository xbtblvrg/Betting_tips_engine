"""Regression: draw legs of three-way '1x2 & Total' composites must survive
closing_prices._contract, matching what markets._stake_joint_side issues."""
from types import SimpleNamespace

import pytest

from betting_engine import closing_prices
from betting_engine.composite_contracts import TITLES

HOME, AWAY = 'Arsenal', 'Chelsea'


def _title_entry(predicate):
    for (league, kind), title in TITLES.items():
        if kind == 'winner_total' and predicate(title):
            return league, title
    return None


def _tip(league, title, side, outcome, line=2.5):
    return {'league': league, 'home': HOME, 'away': AWAY, 'market': 'winner_total',
            'side': side, 'line': line, 'model_scope': 'full_game',
            'stake_evidence': {'market_name': title, 'outcome_name': outcome}}


def test_producer_emits_draw_leg_for_three_way_composite():
    from betting_engine.markets import _stake_joint_side
    game = SimpleNamespace(league='EPL', home=HOME, away=AWAY, home_abbr='', away_abbr='')
    assert _stake_joint_side('winner_total', 'Draw & Over 2.5', game) == 'draw_over'
    assert _stake_joint_side('winner_total', 'Draw & Under 2.5', game) == 'draw_under'


@pytest.mark.parametrize('side,outcome', [('draw_over', 'Draw & Over 2.5'),
                                          ('draw_under', 'Draw & Under 2.5')])
def test_three_way_draw_leg_is_accepted(side, outcome):
    entry = _title_entry(lambda t: t.startswith('1x2'))
    if entry is None:
        pytest.skip('no three-way winner_total title registered')
    league, title = entry
    assert closing_prices._contract(_tip(league, title, side, outcome)) == (
        title, outcome, 'full_game', 'winner_total')


def test_three_way_draw_leg_line_still_enforced():
    entry = _title_entry(lambda t: t.startswith('1x2'))
    if entry is None:
        pytest.skip('no three-way winner_total title registered')
    league, title = entry
    with pytest.raises(ValueError, match='side_or_line_mismatch'):
        closing_prices._contract(_tip(league, title, 'draw_over', 'Draw & Over 3.5', line=2.5))


def test_home_leg_unchanged():
    entry = _title_entry(lambda t: t.startswith('1x2'))
    if entry is None:
        pytest.skip('no three-way winner_total title registered')
    league, title = entry
    outcome = f'{HOME} & Over 2.5'
    assert closing_prices._contract(_tip(league, title, 'home_over', outcome))[1] == outcome


def test_two_way_composite_rejects_draw_leg():
    entry = _title_entry(lambda t: not t.startswith('1x2'))
    if entry is None:
        pytest.skip('no two-way winner_total title registered')
    league, title = entry
    with pytest.raises(ValueError, match='side_or_line_mismatch'):
        closing_prices._contract(_tip(league, title, 'draw_over', 'Draw & Over 2.5'))
