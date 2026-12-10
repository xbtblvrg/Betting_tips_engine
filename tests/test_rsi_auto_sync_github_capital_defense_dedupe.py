import importlib.util
import sqlite3
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync_github_issues.py"


def _load():
    spec = importlib.util.spec_from_file_location("sync_github_issues_rsi_auto_dedupe", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_incubator(root: Path, league: str, n: int) -> None:
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(data / "shadow_incubator.sqlite3")
    conn.execute(
        "CREATE TABLE demoted_markets (league TEXT, scope TEXT, segment_key TEXT, "
        "rolling_roi REAL, rolling_pnl REAL, games INTEGER, reason TEXT)"
    )
    conn.executemany(
        "INSERT INTO demoted_markets VALUES (?,?,?,?,?,?,?)",
        [(league, "full_game", f"seg{i}", -0.05, -1.0 - i, 30, "drawdown") for i in range(n)],
    )
    conn.commit()
    conn.close()


def _patch(mod, monkeypatch, tmp_path):
    created, closed = [], []
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "create_issue", lambda title, body, labels: created.append(title) or True)
    monkeypatch.setattr(mod, "comment_and_close_issue", lambda num, comment: closed.append(num))
    return created, closed


def test_open_issue_with_stale_segment_count_is_not_recreated(tmp_path, monkeypatch):
    mod = _load()
    _make_incubator(tmp_path, "MLS", 36)
    created, closed = _patch(mod, monkeypatch, tmp_path)
    existing = {
        "[CAPITAL DEFENSE] Multi-AI Turnaround: MLS Quarantine (35 segments)": {"number": 7, "state": "OPEN"},
    }
    mod.sync_demoted_turnarounds(existing)
    assert created == []
    assert closed == []


def test_new_league_creates_single_issue(tmp_path, monkeypatch):
    mod = _load()
    _make_incubator(tmp_path, "MLS", 3)
    created, closed = _patch(mod, monkeypatch, tmp_path)
    mod.sync_demoted_turnarounds({})
    assert created == ["[CAPITAL DEFENSE] Multi-AI Turnaround: MLS Quarantine (3 segments)"]
    assert closed == []


def test_closed_issue_for_requarantined_league_creates_new_issue(tmp_path, monkeypatch):
    mod = _load()
    _make_incubator(tmp_path, "MLS", 4)
    created, _ = _patch(mod, monkeypatch, tmp_path)
    existing = {
        "[CAPITAL DEFENSE] Multi-AI Turnaround: MLS Quarantine (9 segments)": {"number": 3, "state": "CLOSED"},
    }
    mod.sync_demoted_turnarounds(existing)
    assert created == ["[CAPITAL DEFENSE] Multi-AI Turnaround: MLS Quarantine (4 segments)"]


def test_other_league_open_issue_does_not_block_creation(tmp_path, monkeypatch):
    mod = _load()
    _make_incubator(tmp_path, "MLS", 2)
    created, closed = _patch(mod, monkeypatch, tmp_path)
    existing = {
        "[CAPITAL DEFENSE] Multi-AI Turnaround: EPL Quarantine (5 segments)": {"number": 11, "state": "OPEN"},
    }
    mod.sync_demoted_turnarounds(existing)
    assert created == ["[CAPITAL DEFENSE] Multi-AI Turnaround: MLS Quarantine (2 segments)"]
    assert closed == [11]


def test_league_parser_rejects_unrelated_titles():
    mod = _load()
    assert mod._capital_defense_league("[RESEARCH GAP] MLS: Independent Domain Model") is None
    assert mod._capital_defense_league("[CAPITAL DEFENSE] something else") is None
    assert mod._capital_defense_league("[CAPITAL DEFENSE] Multi-AI Turnaround: NHL Quarantine (1 segments)") == "NHL"


def test_existing_issue_listing_window_exceeds_100(monkeypatch):
    mod = _load()
    seen = []

    def fake_run(args):
        seen.append(list(args))
        return "[]"

    monkeypatch.setattr(mod, "run_cmd", fake_run)
    assert mod.get_existing_issues() == {}
    limit = int(seen[0][seen[0].index("--limit") + 1])
    assert limit > 100


def test_create_issue_failure_is_contained(monkeypatch):
    mod = _load()

    def failing(args):
        raise RuntimeError("Command failed (gh ...): HTTP 403 secondary rate limit")

    monkeypatch.setattr(mod, "run_cmd", failing)
    assert mod.create_issue("t", "b", ["capital-defense"]) is False
