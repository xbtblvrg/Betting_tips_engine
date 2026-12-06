"""Regression: a Tier 3 re-graduation must supersede an older demotion booked under an equivalent contract spelling."""
from betting_engine import shadow_market_incubator as smi
from betting_engine.contracts import canonical_segment_aliases


GRAD_AT = '2026-12-01T00:00:00+00:00'


def _grads():
    return {
        'EPL|full_game|spreads': {
            'segment_key': 'EPL|full_game|spreads',
            'league': 'EPL',
            'scope': 'full_game',
            'family': 'spreads',
            'sub_family': 'spreads',
            'graduated_at': GRAD_AT,
        }
    }


def _demoted_row(sub_family, demoted_at):
    key = f'EPL|full_game|asian_lines:{sub_family}'
    return {
        key: {
            'segment_key': key,
            'league': 'EPL',
            'scope': 'full_game',
            'family': 'asian_lines',
            'sub_family': sub_family,
            'demoted_at': demoted_at,
            'games': 14,
            'reason': 'sustained breakdown',
        }
    }


def test_stale_equivalent_family_demotion_is_superseded_by_regraduation(monkeypatch, tmp_path):
    monkeypatch.setattr(smi, 'load_graduated_markets', lambda *a, **k: _grads())
    demoted = _demoted_row('asian_handicap', '2026-11-01T00:00:00+00:00')
    result = smi._get_demoted_segments_impl(demoted, tmp_path)
    assert result == set()
    spreads_keys = canonical_segment_aliases('EPL', 'full_game', 'spreads')
    assert not (set(spreads_keys) & result)


def test_demotion_newer_than_graduation_still_quarantines(monkeypatch, tmp_path):
    monkeypatch.setattr(smi, 'load_graduated_markets', lambda *a, **k: _grads())
    demoted = _demoted_row('asian_handicap', '2026-12-03T00:00:00+00:00')
    result = smi._get_demoted_segments_impl(demoted, tmp_path)
    assert 'EPL|full_game|asian_lines:asian_handicap' in result
    assert 'EPL|full_game|asian_handicap' in result


def test_non_equivalent_family_demotion_is_not_lifted(monkeypatch, tmp_path):
    monkeypatch.setattr(smi, 'load_graduated_markets', lambda *a, **k: _grads())
    demoted = _demoted_row('asian_total', '2026-11-01T00:00:00+00:00')
    result = smi._get_demoted_segments_impl(demoted, tmp_path)
    assert 'EPL|full_game|asian_lines:asian_total' in result
    assert 'EPL|full_game|asian_total' in result


def test_equivalence_helper_does_not_map_container_families():
    assert smi._demotion_equiv_family('asian_lines:asian_handicap') == 'spreads'
    assert smi._demotion_equiv_family('asian_total') == 'totals'
    assert smi._demotion_equiv_family('asian_lines') == 'asian_lines'
    assert smi._demotion_equiv_family('moneyline') == 'moneyline'
