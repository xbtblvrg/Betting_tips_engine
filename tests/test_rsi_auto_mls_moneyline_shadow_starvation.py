"""Regression: Tier 2 MLS full_game moneyline challengers must receive shadow captures.

Guard-rejected live candidates (the demoted segments Tier 2 challengers exist for) must still
flow into the zero-risk shadow cohort, and team-named 1X2 win selections must resolve to the
MLS|full_game|moneyline challenger while draw selections must not.
"""
import ast
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1] / 'src' / 'betting_engine' / 'engine.py'
CHALLENGER = 'codex_synth_mls_full_game_1124_063801'


def _tree():
    return ast.parse(ENGINE.read_text(encoding='utf-8'))


def test_guard_rejected_candidates_are_routed_to_shadow_pool():
    found = False
    for node in ast.walk(_tree()):
        if not isinstance(node, ast.If):
            continue
        t = node.test
        if not (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id == 'check'
                and isinstance(t.slice, ast.Constant) and t.slice.value == 'passed'):
            continue
        for stmt in node.orelse:
            for n in ast.walk(stmt):
                if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'append'
                        and isinstance(n.func.value, ast.Name) and n.func.value.id == 'shadow_pool'):
                    found = True
    assert found, 'guard-rejected candidates are discarded instead of feeding the shadow cohort'


def test_high_probability_incubation_not_restricted_to_guard_passed_list():
    calls = [n for n in ast.walk(_tree()) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == 'incubate_high_probability_candidates']
    assert calls, 'shadow cohort incubation call missing'
    for call in calls:
        kw = {k.arg: k.value for k in call.keywords}
        assert 'candidates' in kw
        arg = kw['candidates']
        assert not (isinstance(arg, ast.Name) and arg.id == 'candidates'), (
            'shadow cohort only receives guard-passed candidates; demoted Tier 2 segments starve')


class _Cand:
    def __init__(self, model_id):
        self.model_id = model_id


class _StubTournament:
    def __init__(self):
        self.queried = []

    def get_active_candidates(self, key):
        self.queried.append(key)
        return [_Cand(CHALLENGER)] if key == 'MLS|full_game|moneyline' else []


def _incubator(stub):
    from betting_engine.shadow_market_incubator import ShadowMarketIncubator
    inc = ShadowMarketIncubator.__new__(ShadowMarketIncubator)
    inc._get_tournament_engine = lambda: stub
    return inc


def test_team_named_three_way_win_side_reaches_moneyline_challenger():
    stub = _StubTournament()
    got = _incubator(stub)._resolve_tournament_candidates(
        'MLS', 'full_game', 'three_way', '1x2', '1x2', side='home', selection='Inter Miami CF')
    assert [c.model_id for c in got] == [CHALLENGER]


def test_draw_selection_does_not_reach_moneyline_challenger():
    stub = _StubTournament()
    got = _incubator(stub)._resolve_tournament_candidates(
        'MLS', 'full_game', 'three_way', '1x2', '1x2', side='draw', selection='Draw')
    assert got == []
    assert 'MLS|full_game|moneyline' not in stub.queried
