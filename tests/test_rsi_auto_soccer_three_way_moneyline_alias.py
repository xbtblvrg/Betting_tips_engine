"""Regression: soccer 1X2 home/away contracts must reach Tier 2 moneyline challengers."""
from types import SimpleNamespace

from betting_engine.shadow_market_incubator import ShadowMarketIncubator


class _FakeTournament:
    def __init__(self, registry):
        self.registry = registry
        self.queried = []

    def get_active_candidates(self, key):
        self.queried.append(key)
        return list(self.registry.get(key, []))


def _incubator(registry):
    inc = ShadowMarketIncubator.__new__(ShadowMarketIncubator)
    fake = _FakeTournament(registry)
    inc._get_tournament_engine = lambda: fake
    return inc, fake


def _ids(cands):
    return {c.model_id for c in cands}


MODEL = SimpleNamespace(model_id='codex_synth_mls_full_game_1124_063801')


def test_mls_1x2_home_and_away_reach_moneyline_challenger():
    for side in ('home', 'away'):
        inc, fake = _incubator({'MLS|full_game|moneyline': [MODEL]})
        found = inc._resolve_tournament_candidates(
            'MLS', 'full_game', 'three_way', sub_family='1x2', raw_market_name='1X2', side=side, selection=side)
        assert MODEL.model_id in _ids(found), side
        # three_way keys still queried before the moneyline alias
        assert fake.queried.index('MLS|full_game|three_way') < fake.queried.index('MLS|full_game|moneyline')


def test_mls_1x2_draw_never_routes_to_moneyline():
    inc, fake = _incubator({'MLS|full_game|moneyline': [MODEL]})
    found = inc._resolve_tournament_candidates(
        'MLS', 'full_game', 'three_way', sub_family='1x2', side='draw', selection='draw')
    assert found == []
    assert 'MLS|full_game|moneyline' not in fake.queried


def test_non_soccer_three_way_not_aliased_to_moneyline():
    nhl_model = SimpleNamespace(model_id='nhl_ml')
    inc, fake = _incubator({'NHL|full_game|moneyline': [nhl_model]})
    found = inc._resolve_tournament_candidates(
        'NHL', 'full_game', 'three_way', sub_family='1x2', side='home', selection='home')
    assert found == []
    assert 'NHL|full_game|moneyline' not in fake.queried


def test_three_way_challenger_still_resolved_and_deduplicated():
    tw = SimpleNamespace(model_id='mls_tw')
    inc, _ = _incubator({'MLS|full_game|three_way': [tw], 'MLS|full_game|moneyline': [MODEL, tw]})
    found = inc._resolve_tournament_candidates(
        'MLS', 'full_game', 'three_way', sub_family='1x2', side='home')
    ids = [c.model_id for c in found]
    assert ids[0] == 'mls_tw'
    assert ids.count('mls_tw') == 1
    assert MODEL.model_id in ids


def test_direct_moneyline_contract_unchanged():
    inc, _ = _incubator({'MLS|full_game|moneyline': [MODEL]})
    found = inc._resolve_tournament_candidates('MLS', 'full_game', 'moneyline', side='home')
    assert _ids(found) == {MODEL.model_id}
