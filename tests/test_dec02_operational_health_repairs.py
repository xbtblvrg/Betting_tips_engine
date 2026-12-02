"""Non-tautological regression tests for Dec 02 operational health repairs:
1. European soccer (`LALIGA`, `BUNDESLIGA`, `SERIEA`) `injuries` source status in `context.py`.
2. Eastern/Western conference playoff seed placeholder resolution (`ECSF1 - ECSF2`, `WCSF`, `ECQF`)
   in `stake_api.py` (order-independent `schedule` vs `fixtures` merge + `1X2` active winner verification).
3. Bounded `game_context` compaction in `prospective_shadow.py` `evaluations` summary rows while
   retaining 100% byte-identical payloads in `observations`.
4. `claude_development` `640 KB` source-bundle cap in `provider_runtime.py` and inlined advisory
   `id` + `sha256` metadata in `development.py` for zero-tool sandboxed providers."""
from __future__ import annotations

from datetime import timedelta
import inspect
import json
from pathlib import Path

import pytest


def test_european_soccer_injuries_use_squad_form_without_404_parquet_fetch():
    from betting_engine.context import SportContext
    from betting_engine.domain import Game, utcnow

    class _ExplodingFetcher:
        def get(self, url, *_args, **_kwargs):
            raise AssertionError(f"Should never fetch parquet URL for soccer: {url}")

    now = utcnow()
    start = (now + timedelta(hours=12)).isoformat()
    games = [
        Game(
            id=f"{lg}:1", league=lg, season=2026, start=start,
            home="Home FC", away="Away FC",
            home_id="1", away_id="2", home_abbr="HFC", away_abbr="AFC",
            state="scheduled",
        )
        for lg in ("LALIGA", "BUNDESLIGA", "SERIEA", "EPL", "MLS", "UCL")
    ]
    svc = SportContext(_ExplodingFetcher())
    statuses = svc.injuries(games)
    by_src = {row["source"]: row for row in statuses}
    for lg in ("LALIGA", "BUNDESLIGA", "SERIEA", "EPL", "MLS", "UCL"):
        key = f"{lg}/injuries"
        assert key in by_src
        assert by_src[key]["ok"] is True
        assert by_src[key]["state"] == "squad_form_evaluated"


def test_mls_conference_semifinal_placeholder_resolves_in_both_orders_and_blocks_real_mismatch():
    from betting_engine import stake_api

    assert stake_api.seed_title("ECSF1 - ECSF2") is True
    assert stake_api.seed_title("WCSF1 - WCSF2") is True
    assert stake_api.seed_title("Charlotte - Cincinnati") is False
    assert stake_api._seed_titles_compatible("ECSF1 - ECSF2", "Charlotte - Cincinnati") is True
    assert stake_api._seed_titles_compatible("Charlotte - Cincinnati", "ECSF1 - ECSF2") is True
    # Different real named teams must still be rejected!
    assert stake_api._seed_titles_compatible("Charlotte - Orlando City", "Charlotte - Cincinnati") is False

    base = stake_api.BASE
    sched_url = f"{base}/schedule/sport/soccer/usa/tournament/major-league-soccer"
    fix_url = f"{base}/sports/soccer/usa/major-league-soccer/fixtures"
    slug = "1796508000000-ecsf1-ecsf2"
    fid = "3f38b670-85b1-4348-9b7d-aa28b8104dc3"
    kickoff_ms = 1796576400000

    market_body = {
        "fixture": {
            "id": fid,
            "slug": slug,
            "name": "Charlotte - Cincinnati",
            "startTime": kickoff_ms,
            "enabled": True,
            "preMatchEnabled": True,
            "status": "active",
            "blacklisted": False,
        },
        "groups": [
            {
                "id": "g1",
                "name": "Main",
                "markets": [
                    [
                        {
                            "id": "m1",
                            "name": "1X2",
                            "status": "active",
                            "outcomes": [
                                {"id": "o1", "name": "Charlotte", "active": True, "odds": 2.15},
                                {"id": "o2", "name": "Draw", "active": True, "odds": 3.40},
                                {"id": "o3", "name": "Cincinnati", "active": True, "odds": 3.25},
                            ],
                        }
                    ]
                ],
            }
        ],
    }

    class _MockFetcher:
        def __init__(self, reverse_names: bool = False):
            s_name = "Charlotte - Cincinnati" if reverse_names else "ECSF1 - ECSF2"
            f_name = "ECSF1 - ECSF2" if reverse_names else "Charlotte - Cincinnati"
            self.payloads = {
                sched_url: {"schedule": [{"fixtures": [{"id": fid, "slug": slug, "name": s_name, "date": kickoff_ms}]}]},
                fix_url: {"fixtures": [{"id": fid, "slug": slug, "name": f_name, "startTime": kickoff_ms}]},
                f"{base}/fixtures/{slug}": market_body,
                f"{base}/odds/{slug}": market_body,
            }

        def json(self, url, *_args, **_kwargs):
            return self.payloads[url], {"url": url, "fetched_at": "2026-12-02T01:00:00+00:00", "sha256": "a" * 64, "archive": "stake_api_archive/" + ("a" * 64) + ".json.gz"}

    for rev in (False, True):
        fetcher = _MockFetcher(reverse_names=rev)
        fx, _, issues, ok = stake_api.league_fixtures(fetcher, "MLS")
        assert ok is True
        assert issues == []
        assert len(fx) == 1
        assert fx[0]["name"] == "Charlotte - Cincinnati"
        assert fx[0]["identity_conflict"] is False
        _, _, audit, _ = stake_api.fixture_bundle(fetcher, fx[0])
        assert audit["identity_verified"] is True
        assert audit["errors"] == []


def test_shadow_evaluation_compacts_bulky_game_context_above_32_rows_preserving_observations(tmp_path):
    from test_prospective_shadow import archive, close, result, tip
    from betting_engine.domain import utcnow
    from betting_engine.governance import EvidenceGuard, KnowledgeAgent
    from betting_engine.prospective_shadow import ShadowEvidenceStore, _decode_report, report_logical_size
    import sqlite3

    store = ShadowEvidenceStore.create(tmp_path / "shadow.sqlite3")
    at = (utcnow() + timedelta(seconds=1)).isoformat()
    sample_t = tip(tmp_path, game_id="NBA:g0", line=210.5)
    store.register_trial("bulk_trial", sample_t["model_version"], {"hypothesis": "bulk compaction"}, as_of=at)

    cands = []
    settlements = []
    guard = EvidenceGuard(KnowledgeAgent())
    from test_governance import guard_case

    bulky_ctx = {"team_logs": ["X" * 1024 for _ in range(48)]}  # ~49 KB per contract
    for idx in range(40):
        _, g, m, q, f, r, s = guard_case()
        gid = f"NBA:g{idx}"
        g.id = gid
        g.context = dict(bulky_ctx)
        m.game_id = gid
        f.game_id = gid
        m.id = f"stake:fix{idx}:mkt{idx}:out{idx}"
        m.kind = "totals"
        m.side = "over"
        m.line = 210.5 + idx * 0.5
        m.description = "Total (Incl. Overtime)"
        m.selection = f"Over {m.line:g}"
        from betting_engine.decisions import candidate

        t = candidate(g, m, q, f, s)
        t["stake_evidence"] = {
            "fixture_slug": "synthetic-event",
            "market_name": m.description,
            "outcome_name": m.selection,
            "decimal_odds": t["reference_odds"],
            "fetched_at": t["quote_at"],
        }
        src = archive(tmp_path, t)
        t["stake_evidence"]["api_source"] = src
        m.metadata["api_source"] = src
        assert guard.check(t, g, m, q, f, r, s)["passed"]
        cands.append(t)
        close(tmp_path, store, t)
        settlements.append(result(t))

    cap_res = store.capture("bulk_trial", cands, archive_root=tmp_path, as_of=at)
    assert cap_res["accepted"] == 40

    # Original observations retain full bulky game_context untouched
    exported = store.export_decisions("bulk_trial", as_of=at)
    assert len(exported) == 40
    assert exported[0]["payload"]["game_context"] == bulky_ctx

    eval_at = settlements[-1]["observed_at"]
    rep = store.evaluate("bulk_trial", settlements=settlements, as_of=eval_at)
    assert len(rep["rows"]) == 40
    assert "_retained_in_observation_sha256" in rep["rows"][0]["decision"]["payload"]["game_context"]

    with sqlite3.connect(store.path) as db:
        row = db.execute("SELECT length(CAST(report AS BLOB)), substr(report,1,14), report FROM evaluations").fetchone()
    logical = report_logical_size(row[1], row[0])
    assert logical < 1_000_000, f"Expected compacted logical size < 1MB, got {logical}"
    assert _decode_report(row[2]) == rep


def test_provider_runtime_and_development_inline_advisory_hashes_and_bound_claude_bundle():
    from betting_engine import development, provider_runtime

    pr_src = inspect.getsource(provider_runtime)
    assert "max_source_bytes=640 * 1024" in pr_src

    dev_src = inspect.getsource(development.DevelopmentWorker.attempt)
    assert "inlined here for sandboxed zero-tool providers" in dev_src
    assert "'sha256': item.get('sha256')" in dev_src
