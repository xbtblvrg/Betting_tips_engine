"""Regression: Tier 2 team-total challengers admitted under '{lg}|{sc}|away_total:away_total'
must be reachable by shadow capture, and line digits in selections must not flip home/away."""
from types import SimpleNamespace

from betting_engine.shadow_market_incubator import ShadowMarketIncubator


class _FakeTournament:
    def __init__(self, registry):
        self.registry = registry
        self.queried = []

    def get_active_candidates(self, key):
        self.queried.append(key)
        return list(self.registry.get(key, []))


AWAY_KEY = 'NCAAF|full_game|away_total:away_total'
HOME_KEY = 'NCAAF|full_game|home_total:home_total'


def _incubator():
    registry = {
        AWAY_KEY: [SimpleNamespace(model_id='away_challenger')],
        HOME_KEY: [SimpleNamespace(model_id='home_challenger')],
        'NCAAF|full_game|home_total': [SimpleNamespace(model_id='home_plain')],
    }
    inc = object.__new__(ShadowMarketIncubator)
    fake = _FakeTournament(registry)
    inc._get_tournament_engine = lambda: fake
    return inc, fake


def _ids(cands):
    return {c.model_id for c in cands}


def test_container_away_total_with_digit_one_in_line_resolves_away_only():
    inc, _ = _incubator()
    found = _ids(inc._resolve_tournament_candidates(
        'NCAAF', 'full_game', 'american_derivatives', sub_family='away_total',
        side='over', selection='Over 31.5'))
    assert 'away_challenger' in found
    assert 'home_challenger' not in found
    assert 'home_plain' not in found


def test_base_away_total_family_not_misrouted_to_home_by_line_digits():
    inc, _ = _incubator()
    found = _ids(inc._resolve_tournament_candidates(
        'NCAAF', 'full_game', 'away_total', side='over', selection='Over 21.5'))
    assert 'away_challenger' in found
    assert 'home_plain' not in found
    assert 'home_challenger' not in found


def test_generic_team_total_uses_raw_market_side():
    inc, _ = _incubator()
    found = _ids(inc._resolve_tournament_candidates(
        'NCAAF', 'full_game', 'team_total', raw_market_name='Away Team Total',
        side='under', selection='Under 24.5'))
    assert 'away_challenger' in found
    assert 'home_challenger' not in found


def test_ambiguous_team_total_side_adds_no_team_leaf():
    inc, fake = _incubator()
    found = _ids(inc._resolve_tournament_candidates(
        'NCAAF', 'full_game', 'team_total', side='over', selection='Over 12.5'))
    assert found == set()
    assert AWAY_KEY not in fake.queried and HOME_KEY not in fake.queried


def test_home_total_leaf_resolves_home_challenger():
    inc, _ = _incubator()
    found = _ids(inc._resolve_tournament_candidates(
        'NCAAF', 'full_game', 'american_derivatives', sub_family='home_total',
        side='over', selection='Over 27.5'))
    assert 'home_challenger' in found
    assert 'away_challenger' not in found
