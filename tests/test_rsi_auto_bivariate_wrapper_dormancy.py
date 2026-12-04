"""Regression: wrapper container families (incl. bivariate_derivatives) must judge dormancy
across their concrete member keys so active BTTS siblings prevent false Dormant Market Eviction."""
import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / 'src' / 'betting_engine' / 'unified_market_universe.py'


def _tree():
    return ast.parse(SRC.read_text(encoding='utf-8'))


def _const_keys(d):
    return [k.value for k in d.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]


def _wrapper_dicts(tree):
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys = _const_keys(node)
            if 'asian_lines' in keys and 'american_derivatives' in keys:
                out.append(node)
    return out


def test_bivariate_derivatives_registered_as_wrapper_with_btts_members():
    dicts = _wrapper_dicts(_tree())
    assert dicts, 'wrapper_members table not found'
    found = False
    for d in dicts:
        for k, v in zip(d.keys, d.values):
            if isinstance(k, ast.Constant) and k.value == 'bivariate_derivatives':
                assert isinstance(v, (ast.Tuple, ast.List))
                members = {e.value for e in v.elts if isinstance(e, ast.Constant)}
                assert {'both_score', 'both_teams_score'} <= members
                found = True
    assert found, 'bivariate_derivatives missing from wrapper_members'


def test_wrapper_prefix_scan_not_gated_by_wrapper_table():
    tree = _tree()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == 'wrapper_members':
            for stmt in node.body:
                for sub in ast.walk(stmt):
                    if isinstance(sub, ast.Name) and sub.id == 'wrap_prefix' and isinstance(sub.ctx, ast.Store):
                        raise AssertionError('wrap_prefix scan must run for every family, not only enumerated wrappers')
    assigned = any(
        isinstance(n, ast.Name) and n.id == 'wrap_prefix' and isinstance(n.ctx, ast.Store)
        for n in ast.walk(tree)
    )
    assert assigned, 'wrap_prefix scan removed'
