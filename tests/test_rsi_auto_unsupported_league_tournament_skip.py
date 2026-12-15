import inspect
import sqlite3

import pytest

try:
    from betting_engine import shadow_market_incubator as smi
    from betting_engine import historical_trainer as ht
except ImportError:  # pragma: no cover
    from src.betting_engine import shadow_market_incubator as smi
    from src.betting_engine import historical_trainer as ht


SCHEMA = """
CREATE TABLE incubated_wagers (
    id TEXT PRIMARY KEY, fixture_id TEXT, game_id TEXT, league TEXT, scope TEXT,
    family TEXT, sub_family TEXT, raw_market_name TEXT, selection TEXT, side TEXT,
    line REAL, odds REAL, model_prob REAL, push_prob REAL, market_prob REAL, ev REAL,
    dynamic_sample_power_req INTEGER, captured_at TEXT, status TEXT, metadata TEXT,
    cohort TEXT, model_id TEXT, model_version TEXT
);
CREATE TABLE demoted_markets (segment_key TEXT);
"""


def _incubator_cls():
    for _, obj in inspect.getmembers(smi, inspect.isclass):
        if obj.__module__ == smi.__name__ and 'incubate_high_probability_candidates' in vars(obj):
            return obj
    pytest.skip('incubator class not found')


class _UnsupportedModel:
    model_id = 'nfl_less_sim'
    version = 'v1'

    def __init__(self):
        self.calls = 0

    def evaluate_market(self, *args, **kwargs):
        self.calls += 1
        raise ValueError("Unsupported league: 'NFL'")


class _SupportedModel:
    model_id = 'generic_sim'
    version = 'v2'

    def __init__(self):
        self.calls = 0

    def evaluate_market(self, *args, **kwargs):
        self.calls += 1
        return 0.6, 0.05


class _BrokenModel:
    model_id = 'broken_sim'
    version = 'v0'

    def __init__(self):
        self.calls = 0

    def evaluate_market(self, *args, **kwargs):
        self.calls += 1
        raise ValueError('bad line')


def _candidate(game_id):
    return {
        'id': f'cand-{game_id}', 'game_id': game_id, 'league': 'NFL',
        'market': 'full_game:h2h', 'selection': 'home', 'side': 'home',
        'line': None, 'reference_odds': 1.8, 'probability': 0.6,
        'expected_roi': 0.0, 'stake': 0.0, 'description': 'NFL moneyline',
    }


def test_unsupported_league_model_skipped_without_blocking_others(tmp_path, monkeypatch):
    cls = _incubator_cls()
    db = tmp_path / 'shadow.sqlite3'
    with sqlite3.connect(str(db)) as conn:
        conn.executescript(SCHEMA)

    inst = cls.__new__(cls)
    inst.data_dir = tmp_path
    inst.db_path = db
    inst._get_connection = lambda: sqlite3.connect(str(db))

    unsupported, supported, broken = _UnsupportedModel(), _SupportedModel(), _BrokenModel()
    inst._resolve_tournament_candidates = lambda **kw: [unsupported, supported, broken]
    monkeypatch.setattr(ht, 'get_default_segment_context', lambda league, scope: {})

    traced = []
    monkeypatch.setattr(smi, 'trace_swallowed', lambda mod, site, exc: traced.append((site, str(exc))))

    out = inst.incubate_high_probability_candidates(
        [_candidate('nfl:1'), _candidate('nfl:2'), _candidate('nfl:3')],
        as_of='2026-12-15T00:00:00+00:00',
    )

    # Base high_probability cohort is recorded for every NFL candidate.
    assert len(out) == 3
    assert all(w['cohort'] == 'high_probability' for w in out)

    # The unsupported-league model is invoked once, then memoized and skipped.
    assert unsupported.calls == 1
    # Supported and generically-failing models are still evaluated per candidate.
    assert supported.calls == 3
    assert broken.calls == 3

    # Unsupported-league is not reported as a swallowed fault; other errors still are.
    assert not any('unsupported league' in msg.lower() for _, msg in traced)
    assert sum(1 for site, msg in traced if site.endswith('L1831') and msg == 'bad line') == 3

    with sqlite3.connect(str(db)) as conn:
        rows = conn.execute(
            "SELECT model_id, COUNT(*) FROM incubated_wagers WHERE cohort='tournament_challenger' GROUP BY model_id"
        ).fetchall()
    assert dict(rows) == {'generic_sim': 3}
