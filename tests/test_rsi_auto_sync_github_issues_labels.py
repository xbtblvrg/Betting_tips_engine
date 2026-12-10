import importlib.util
import sqlite3
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "sync_github_issues.py"


def _load():
    spec = importlib.util.spec_from_file_location("sync_github_issues_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _install_fake(monkeypatch, mod, issue_create_behavior):
    calls = []

    def fake_run(args, capture_output=True, text=True, cwd=None):
        calls.append(list(args))
        if args[:3] == ["gh", "label", "create"]:
            return subprocess.CompletedProcess(args, 1, "", "label already exists")
        if args[:3] == ["gh", "issue", "create"]:
            return issue_create_behavior(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    return calls


def test_missing_label_falls_back_to_unlabeled_issue(monkeypatch):
    mod = _load()

    def behavior(args):
        if "--label" in args:
            return subprocess.CompletedProcess(args, 1, "", "could not add label: 'capital-defense' not found")
        return subprocess.CompletedProcess(args, 0, "https://github.com/x/y/issues/1", "")

    calls = _install_fake(monkeypatch, mod, behavior)
    assert mod.create_issue("T", "B", ["capital-defense", "quant-council"]) is True
    issue_calls = [c for c in calls if c[:3] == ["gh", "issue", "create"]]
    assert len(issue_calls) == 2
    assert "--label" in issue_calls[0]
    assert "--label" not in issue_calls[1]
    label_calls = [c for c in calls if c[:3] == ["gh", "label", "create"]]
    assert all("--force" not in c for c in label_calls)


def test_total_gh_failure_does_not_raise(monkeypatch):
    mod = _load()
    _install_fake(monkeypatch, mod, lambda args: subprocess.CompletedProcess(args, 1, "", "HTTP 500"))
    assert mod.create_issue("T", "B", ["research-gap"]) is False
    assert mod.create_issue("T", "B", []) is False


def test_sync_demoted_turnarounds_survives_gh_failure(monkeypatch, tmp_path):
    mod = _load()
    (tmp_path / "data").mkdir()
    conn = sqlite3.connect(tmp_path / "data" / "shadow_incubator.sqlite3")
    conn.execute("CREATE TABLE demoted_markets (league TEXT, scope TEXT, segment_key TEXT, rolling_roi REAL, rolling_pnl REAL, games INTEGER, reason TEXT)")
    rows = [("MLS", "full", f"seg{i}", -0.1, -5.0 - i, 30, "drawdown") for i in range(36)]
    rows.append(("NHL", "p2", "segA", -0.05, -1.0, 26, "drawdown"))
    conn.executemany("INSERT INTO demoted_markets VALUES (?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    calls = _install_fake(monkeypatch, mod, lambda args: subprocess.CompletedProcess(args, 1, "", "boom"))
    mod.sync_demoted_turnarounds({})
    titles = [c[c.index("--title") + 1] for c in calls if c[:3] == ["gh", "issue", "create"]]
    assert any("MLS Quarantine (36 segments)" in t for t in titles)
    assert any("NHL Quarantine (1 segments)" in t for t in titles)
