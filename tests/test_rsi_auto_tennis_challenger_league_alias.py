"""Regression: Challenger tennis fixtures must not be silently dropped by ATP-only context validators."""
import sqlite3
from types import SimpleNamespace

try:
    from betting_engine import shadow_market_incubator as smi
except ImportError:  # pragma: no cover - alternate layout
    from src.betting_engine import shadow_market_incubator as smi


SCHEMA = (
    "CREATE TABLE incubated_wagers (id TEXT PRIMARY KEY, fixture_id TEXT, game_id TEXT, league TEXT, "
    "scope TEXT, family TEXT, sub_family TEXT, raw_market_name TEXT, selection TEXT, side TEXT, line REAL, "
    "odds REAL, model_prob REAL, push_prob REAL, market_prob REAL, ev REAL, dynamic_sample_power_req INTEGER, "
    "captured_at TEXT, status TEXT, metadata TEXT, cohort TEXT, model_id TEXT, model_version TEXT)"
)

ATP_ERROR = "Context league must be 'ATP'."


class _AtpOnlyCandidate:
    model_id = 'tennis_atp_only_v1'
    version = '1'

    def __init__(self, error_message=ATP_ERROR):
        self.calls = []
        self.error_message = error_message

    def evaluate_market(self, mkt, selection, line, odds, ctx, side=None):
        self.calls.append(dict(ctx))
        if str(ctx.get('league', '')).upper() != 'ATP':
            raise ValueError(self.error_message)
        p = 0.6
        return p, p * odds - 1.0


def _incubator_cls():
    for obj in vars(smi).values():
        if isinstance(obj, type) and obj.__module__ == smi.__name__ and hasattr(obj, 'incubate_fixture_gap_markets'):
            return obj
    raise AssertionError('incubator class not found')


def _run(tmp_path, monkeypatch, league, cand):
    db = tmp_path / 'shadow_incubator_test.sqlite3'
    conn = sqlite3.connect(str(db))
    conn.execute(SCHEMA)
    conn.commit()
    conn.close()

    contract = SimpleNamespace(
        odds=2.0, scope='full_game', family='moneyline', sub_family='moneyline', selection='home',
        line=None, raw_market_name='Winner', specifiers={}, metadata={}, fixture_id='fx1', side='home',
    )
    monkeypatch.setattr(smi, 'decompose_market', lambda m, lg, gid: [contract])

    inc = object.__new__(_incubator_cls())
    inc._get_connection = lambda: sqlite3.connect(str(db))
    inc._resolve_tournament_candidates = lambda **kw: [cand]
    inc.price_contract = lambda *a, **k: None

    game = SimpleNamespace(id='g1', context={'league': league}, home='Player A', away='Player B',
                           home_abbr=None, away_abbr=None)
    wagers = inc.incubate_fixture_gap_markets([{'name': 'Winner'}], game, league, None,
                                              as_of='2026-12-15T00:00:00+00:00')
    with sqlite3.connect(str(db)) as c:
        rows = c.execute("SELECT league, model_id, cohort FROM incubated_wagers").fetchall()
    return wagers, rows


def test_challenger_fixture_produces_candidate_market(tmp_path, monkeypatch):
    cand = _AtpOnlyCandidate()
    wagers, rows = _run(tmp_path, monkeypatch, 'CHALLENGER', cand)
    assert rows == [('CHALLENGER', 'tennis_atp_only_v1', 'tournament_challenger')]
    assert any(w.get('model_id') == 'tennis_atp_only_v1' for w in wagers)
    assert cand.calls[-1]['tour'] == 'CHALLENGER'


def test_atp_fixture_evaluated_once_without_retry(tmp_path, monkeypatch):
    cand = _AtpOnlyCandidate()
    _, rows = _run(tmp_path, monkeypatch, 'ATP', cand)
    assert len(rows) == 1
    assert len(cand.calls) == 1


def test_wta_not_aliased_to_atp_baseline(tmp_path, monkeypatch):
    cand = _AtpOnlyCandidate()
    _, rows = _run(tmp_path, monkeypatch, 'WTA', cand)
    assert rows == []
    assert len(cand.calls) == 1


def test_unrelated_value_error_is_not_retried(tmp_path, monkeypatch):
    cand = _AtpOnlyCandidate(error_message='boom')
    _, rows = _run(tmp_path, monkeypatch, 'CHALLENGER', cand)
    assert rows == []
    assert len(cand.calls) == 1
