"""Regression: soccer 1X2 team-name outcomes must reach Tier 2 moneyline challengers.

Finding: tier2_shadow_capture_starvation:MLS:full_game:moneyline
"""
import pytest

try:
    from betting_engine.shadow_market_incubator import ShadowMarketIncubator
except ImportError:  # pragma: no cover - alternate src layout import
    from src.betting_engine.shadow_market_incubator import ShadowMarketIncubator


CHALLENGER_ID = 'codex_synth_mls_full_game_1124_063801'
MONEYLINE_KEY = 'MLS|full_game|moneyline'


class _Cand:
    def __init__(self, model_id):
        self.model_id = model_id


class _FakeTournamentEngine:
    def __init__(self, registry):
        self.registry = registry
        self.queried = []

    def get_active_candidates(self, key):
        self.queried.append(key)
        return list(self.registry.get(key, []))


def _resolver():
    inc = ShadowMarketIncubator.__new__(ShadowMarketIncubator)
    eng = _FakeTournamentEngine({MONEYLINE_KEY: [_Cand(CHALLENGER_ID)]})
    inc._get_tournament_engine = lambda: eng
    return inc, eng


def _ids(cands):
    return [c.model_id for c in cands]


@pytest.mark.parametrize('side,selection', [
    (None, 'Inter Miami CF'),
    (None, 'LA Galaxy'),
    ('Columbus Crew', 'Columbus Crew'),
    ('home', None),
    ('away', 'Seattle Sounders FC'),
    (None, '2'),
])
def test_three_way_win_outcomes_reach_moneyline_challenger(side, selection):
    inc, eng = _resolver()
    found = inc._resolve_tournament_candidates(
        'MLS', 'full_game', 'three_way', sub_family='1x2', side=side, selection=selection)
    assert CHALLENGER_ID in _ids(found)
    assert MONEYLINE_KEY in eng.queried


@pytest.mark.parametrize('side,selection', [
    (None, 'Draw'),
    ('draw', 'Draw'),
    ('x', None),
    (None, 'X'),
    ('home', 'Draw'),
    (None, 'Tie'),
])
def test_three_way_draw_outcomes_never_reach_moneyline_challenger(side, selection):
    inc, _ = _resolver()
    found = inc._resolve_tournament_candidates(
        'MLS', 'full_game', 'three_way', sub_family='1x2', side=side, selection=selection)
    assert CHALLENGER_ID not in _ids(found)


def test_unidentified_three_way_outcome_is_not_bridged():
    inc, _ = _resolver()
    found = inc._resolve_tournament_candidates('MLS', 'full_game', 'three_way', sub_family='1x2')
    assert CHALLENGER_ID not in _ids(found)


def test_challenger_returned_once_despite_multiple_alias_keys():
    inc, _ = _resolver()
    found = inc._resolve_tournament_candidates(
        'MLS', 'full_game', 'three_way', sub_family='1x2', side='home', selection='Inter Miami CF')
    assert _ids(found).count(CHALLENGER_ID) == 1
