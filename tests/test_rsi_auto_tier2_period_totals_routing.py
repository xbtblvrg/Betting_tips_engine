"""Regression: Tier 2 challengers admitted under canonical scoped totals keys
(e.g. NHL|period_2|totals) must be resolved for every decomposed leaf form."""
import inspect
from types import SimpleNamespace

import pytest

from betting_engine import shadow_market_incubator as smi

TARGET_KEY = 'NHL|period_2|totals'
MODEL_ID = 'nhl_period_2_totals_gumbel_test'


def _incubator_cls():
    for _, obj in inspect.getmembers(smi, inspect.isclass):
        if obj.__module__ == smi.__name__ and hasattr(obj, '_resolve_tournament_candidates'):
            return obj
    pytest.skip('no class exposing _resolve_tournament_candidates')


class _FakeTournament:
    def __init__(self, registry):
        self.registry = registry
        self.queried = []

    def get_active_candidates(self, key):
        self.queried.append(key)
        return list(self.registry.get(key, []))


def _make(registry):
    cls = _incubator_cls()
    inst = object.__new__(cls)
    eng = _FakeTournament(registry)
    inst._get_tournament_engine = lambda: eng
    return inst, eng


@pytest.mark.parametrize('family,sub_family', [
    ('totals', None),
    ('american_derivatives', 'totals'),
    ('asian_lines', 'asian_total'),
    ('american_derivatives', 'period_2:totals'),
    ('period_2:totals', None),
    ('totals', 'total_goals'),
    ('asian_lines', 'alternative_totals'),
    ('american_derivatives', 'over_under'),
])
def test_scoped_totals_leaf_forms_reach_canonical_challenger(family, sub_family):
    registry = {TARGET_KEY: [SimpleNamespace(model_id=MODEL_ID)]}
    inst, eng = _make(registry)
    found = inst._resolve_tournament_candidates(
        league='NHL', scope='period_2', family=family, sub_family=sub_family,
        raw_market_name='2nd Period Total', side='over', selection='over 1.5',
    )
    assert [c.model_id for c in found] == [MODEL_ID]
    assert TARGET_KEY in eng.queried


def test_team_totals_are_not_routed_to_game_totals_challenger():
    registry = {TARGET_KEY: [SimpleNamespace(model_id=MODEL_ID)]}
    inst, eng = _make(registry)
    found = inst._resolve_tournament_candidates(
        league='NHL', scope='period_2', family='american_derivatives', sub_family='home_total',
        raw_market_name='2nd Period Home Team Total', side='over', selection='over 0.5',
    )
    assert found == []
    assert TARGET_KEY not in eng.queried


def test_candidates_deduplicated_and_queries_unique():
    registry = {
        TARGET_KEY: [SimpleNamespace(model_id=MODEL_ID)],
        'NHL|period_2|american_derivatives:totals': [SimpleNamespace(model_id=MODEL_ID)],
    }
    inst, eng = _make(registry)
    found = inst._resolve_tournament_candidates(
        league='NHL', scope='period_2', family='american_derivatives', sub_family='totals',
    )
    assert [c.model_id for c in found] == [MODEL_ID]
    assert len(eng.queried) == len(set(eng.queried))


def test_engine_failure_returns_empty():
    cls = _incubator_cls()
    inst = object.__new__(cls)

    def _boom():
        raise RuntimeError('down')

    inst._get_tournament_engine = _boom
    assert inst._resolve_tournament_candidates(league='NHL', scope='period_2', family='totals') == []
