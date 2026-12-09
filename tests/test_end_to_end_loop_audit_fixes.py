"""Anti-tautological regression tests for the 2026-12-06 6-Loop End-to-End Audit fixes."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

from betting_engine.domain import Game
from betting_engine.shadow_market_incubator import (
    ShadowMarketIncubator,
    _settle_halftime_fulltime,
)


def test_halftime_fulltime_never_false_wins_on_empty_team_names_or_missing_h1():
    # Bug reproduction: empty team names previously produced '/' in valid_cells,
    # making 'Draw/Draw' win on Cleveland 107 - 124 Indiana!
    assert _settle_halftime_fulltime(
        "Draw/Draw", "Draw/Draw", 107.0, 124.0, {"home": 52.0, "away": 61.0}, "", ""
    ) == "lost"
    assert _settle_halftime_fulltime(
        "Draw/Cleveland Cavaliers", "Draw/Cleveland Cavaliers", 107.0, 124.0,
        {"home": 52.0, "away": 61.0}, "Cleveland Cavaliers", "Indiana Pacers",
    ) == "lost"
    assert _settle_halftime_fulltime(
        "Indiana Pacers/Indiana Pacers", "Indiana Pacers/Indiana Pacers", 107.0, 124.0,
        {"home": 52.0, "away": 61.0}, "Cleveland Cavaliers", "Indiana Pacers",
    ) == "won"
    assert _settle_halftime_fulltime(
        "2/2", "2/2", 107.0, 124.0, {"home": 52.0, "away": 61.0}, "", ""
    ) == "won"
    # Missing half_1 score must fail closed (None), never fabricate 0.48 * final_score!
    assert _settle_halftime_fulltime(
        "Draw/Draw", "Draw/Draw", 107.0, 124.0, {}, "Cleveland Cavaliers", "Indiana Pacers"
    ) is None


def test_resolve_tournament_candidates_isolates_container_subfamilies(tmp_path):
    inc = ShadowMarketIncubator(data_dir=tmp_path, db_path=tmp_path / "inc.sqlite3")
    queried_keys = []

    class FakeTournamentEngine:
        def get_active_candidates(self, seg_key):
            queried_keys.append(seg_key)
            return []

    inc._tournament_engine = FakeTournamentEngine()
    inc._resolve_tournament_candidates(
        league="NBA",
        scope="full_game",
        family="american_derivatives",
        sub_family="halftime_fulltime",
        raw_market_name="Halftime/Fulltime",
        side="home",
        selection="Home/Home",
    )
    # Must NEVER query bare container 'NBA|full_game|american_derivatives' or 'home_total' for halftime_fulltime!
    assert "NBA|full_game|american_derivatives" not in queried_keys
    assert "NBA|regulation|american_derivatives" not in queried_keys
    assert "NBA|full_game|home_total" not in queried_keys
    assert "NBA|full_game|american_derivatives:halftime_fulltime" in queried_keys
    assert "NBA|full_game|halftime_fulltime" in queried_keys


def test_settle_correct_score_exact_goals_and_tennis_win_a_set(tmp_path):
    db_path = tmp_path / "inc.sqlite3"
    inc = ShadowMarketIncubator(data_dir=tmp_path, db_path=db_path)

    with sqlite3.connect(str(db_path)) as conn:
        rows = [
            ("w_cs_win", "f1", "EPL:1", "EPL", "full_game", "bivariate_derivatives", "correct_score",
             "Correct Score", "0:0", "0:0", None, 9.0, 0.15, 0.0, 0.11, 0.35, 25, "2026-12-05T12:00:00+00:00", "open"),
            ("w_cs_lose", "f1", "EPL:1", "EPL", "full_game", "bivariate_derivatives", "correct_score",
             "Correct Score", "1:0", "1:0", None, 6.5, 0.20, 0.0, 0.15, 0.30, 25, "2026-12-05T12:00:00+00:00", "open"),
            ("w_eg_win", "f1", "EPL:1", "EPL", "full_game", "bivariate_derivatives", "exact_goals",
             "Exact Goals", "0", "0", None, 9.0, 0.15, 0.0, 0.11, 0.35, 25, "2026-12-05T12:00:00+00:00", "open"),
            ("w_eg_lose", "f1", "EPL:1", "EPL", "full_game", "bivariate_derivatives", "exact_goals",
             "Exact Goals", "4+", "4+", None, 3.2, 0.35, 0.0, 0.31, 0.12, 25, "2026-12-05T12:00:00+00:00", "open"),
            ("w_tws_lose", "f2", "CHALLENGER:1", "CHALLENGER", "full_game", "tennis_sets", "set_handicap",
             "Simundza, Josip to Win a Set", "No", "away", None, 2.4, 0.48, 0.0, 0.41, 0.15, 25, "2026-12-05T12:00:00+00:00", "open"),
            ("w_tws_win", "f2", "CHALLENGER:1", "CHALLENGER", "full_game", "tennis_sets", "set_handicap",
             "Simundza, Josip to Win a Set", "Yes", "home", None, 1.5, 0.72, 0.0, 0.66, 0.08, 25, "2026-12-05T12:00:00+00:00", "open"),
        ]
        conn.executemany(
            """
            INSERT INTO incubated_wagers (
                id, fixture_id, game_id, league, scope, family, sub_family,
                raw_market_name, selection, side, line, odds, model_prob, push_prob,
                market_prob, ev, dynamic_sample_power_req, captured_at, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.commit()

    epl_game = Game(
        "EPL:1", "EPL", "2026-12-05T15:00:00+00:00", "Arsenal", "Chelsea",
        "ARS", "CHE", "ARS", "CHE", "final", 2026, home_score=0.0, away_score=0.0,
    )
    ch_game = Game(
        "CHALLENGER:1", "CHALLENGER", "2026-12-05T15:00:00+00:00", "Simundza J.", "Pantaratorn K.",
        "SIM", "PAN", "SIM", "PAN", "final", 2026, home_score=12.0, away_score=3.0,
        context={"sets_home": 2, "sets_away": 0, "games_home": 12, "games_away": 3},
    )

    inc.settle_incubated_wagers([epl_game, ch_game])

    with sqlite3.connect(str(db_path)) as conn:
        res = dict(conn.execute("SELECT id, result FROM incubated_wagers").fetchall())
    assert res["w_cs_win"] == "won"
    assert res["w_cs_lose"] == "lost"
    assert res["w_eg_win"] == "won"
    assert res["w_eg_lose"] == "lost"
    assert res["w_tws_lose"] == "lost"
    assert res["w_tws_win"] == "won"



def test_shadow_capture_contract_validation_and_strict_scope_boundaries():
    import pytest
    from betting_engine.closing_prices import _contract

    # 1. Soccer full_game Asian Total & NCAAM 1st Half - Asian Total are accepted
    epl_total = {
        "league": "EPL",
        "home": "Newcastle United",
        "away": "Sunderland",
        "model_scope": "full_game",
        "market": "totals",
        "side": "over",
        "line": 2.75,
        "stake_evidence": {"market_name": "Asian Total", "outcome_name": "Over 2.75"},
    }
    assert _contract(epl_total) == ("Asian Total", "Over 2.75", "full_game", "totals")

    ncaam_h1 = {
        "league": "NCAAM",
        "home": "Duke Blue Devils",
        "away": "North Carolina Tar Heels",
        "model_scope": "half_1",
        "market": "half_1:totals",
        "side": "under",
        "line": 66.5,
        "stake_evidence": {"market_name": "1st Half - Asian Total", "outcome_name": "Under 66.5"},
    }
    assert _contract(ncaam_h1) == ("1st Half - Asian Total", "Under 66.5", "half_1", "totals")

    # 2. Canonical team-name aliases work on team_total, moneyline, and double_chance,
    #    while misclassified totals or opponent-side names MUST still fail closed.
    mls_team_total_ok = {
        "league": "MLS",
        "home": "Charlotte FC",
        "away": "FC Cincinnati",
        "model_scope": "full_game",
        "market": "home_total",
        "side": "over",
        "line": 1.5,
        "stake_evidence": {"market_name": "Charlotte Total", "outcome_name": "Over 1.5"},
    }
    assert _contract(mls_team_total_ok) == ("Charlotte Total", "Over 1.5", "full_game", "home_total")

    mls_team_total_misclassified = {**mls_team_total_ok, "market": "totals"}
    with pytest.raises(ValueError, match="scope_or_market_mismatch"):
        _contract(mls_team_total_misclassified)

    epl_dc_alias = {
        "league": "EPL",
        "home": "Newcastle United",
        "away": "Sunderland",
        "model_scope": "half_1",
        "market": "half_1:double_chance",
        "side": "home_draw",
        "line": None,
        "stake_evidence": {"market_name": "1st Half - Double Chance", "outcome_name": "Newcastle or Draw"},
    }
    assert _contract(epl_dc_alias) == ("1st Half - Double Chance", "Newcastle or Draw", "half_1", "double_chance")

    ncaam_ml_alias = {
        "league": "NCAAM",
        "home": "Charleston Cougars",
        "away": "Davidson Wildcats",
        "model_scope": "full_game",
        "market": "moneyline",
        "side": "home",
        "line": None,
        "stake_evidence": {"market_name": "Winner (Incl. Overtime)", "outcome_name": "College of Charleston Cougars"},
    }
    assert _contract(ncaam_ml_alias) == ("Winner (Incl. Overtime)", "College of Charleston Cougars", "full_game", "moneyline")

    ncaam_ml_wrong_side = {**ncaam_ml_alias, "side": "away"}
    with pytest.raises(ValueError, match="side_or_line_mismatch"):
        _contract(ncaam_ml_wrong_side)

    # 3. NHL bare "Double Chance" is strictly regulation (60m), never full_game
    nhl_dc_reg = {
        "league": "NHL",
        "home": "Pittsburgh Penguins",
        "away": "San Jose Sharks",
        "model_scope": "regulation",
        "market": "regulation:double_chance",
        "side": "home_away",
        "line": None,
        "stake_evidence": {"market_name": "Double Chance", "outcome_name": "Pittsburgh Penguins or San Jose Sharks"},
    }
    assert _contract(nhl_dc_reg) == ("Double Chance", "Pittsburgh Penguins or San Jose Sharks", "regulation", "double_chance")

    nhl_dc_wrong_scope = {**nhl_dc_reg, "model_scope": "full_game", "market": "double_chance"}
    with pytest.raises(ValueError, match="scope_or_market_mismatch"):
        _contract(nhl_dc_wrong_scope)



def test_funnel_supervisor_prevents_nba_head_of_line_starvation(tmp_path):
    import json
    import sqlite3
    from betting_engine.funnel_proportionality_supervisor import FunnelProportionalitySupervisor

    eng_db = tmp_path / "engine.sqlite3"
    inc_db = tmp_path / "shadow_incubator.sqlite3"

    with sqlite3.connect(eng_db) as ec:
        ec.execute(
            """
            CREATE TABLE learning_jobs (
                id TEXT PRIMARY KEY, kind TEXT, league TEXT, status TEXT,
                created_at TEXT, updated_at TEXT, next_attempt TEXT, attempts INTEGER, payload TEXT
            )
            """
        )

    with sqlite3.connect(inc_db) as ic:
        ic.execute(
            """
            CREATE TABLE demoted_markets (
                id TEXT PRIMARY KEY, segment_key TEXT, league TEXT, scope TEXT,
                family TEXT, sub_family TEXT, incubation_phase TEXT, last_screened_at TEXT
            )
            """
        )
        # 20 NBA quarter/derivative markets that used to monopolize pool[:15]
        for i in range(20):
            ic.execute(
                "INSERT INTO demoted_markets VALUES (?, ?, 'NBA', 'quarter_4', 'three_way', 'three_way', 'research_training', '2026-12-08T08:00:00+00:00')",
                (f"nba_q_{i}", f"NBA|quarter_4|three_way_{i}"),
            )
        # High-value full_game core markets in other priority leagues
        starved = [
            ("nfl_ml", "NFL|full_game|moneyline", "NFL", "full_game", "moneyline", "moneyline", None),
            ("nhl_ml", "NHL|full_game|moneyline", "NHL", "full_game", "moneyline", "moneyline", "2026-12-07T06:00:00+00:00"),
            ("epl_ht", "EPL|full_game|home_total", "EPL", "full_game", "team_total", "home_total", None),
            ("ncaam_ml", "NCAAM|full_game|moneyline", "NCAAM", "full_game", "moneyline", "moneyline", None),
            ("ucl_ml", "UCL|full_game|moneyline", "UCL", "full_game", "moneyline", "moneyline", None),
        ]
        for r in starved:
            ic.execute(
                "INSERT INTO demoted_markets VALUES (?, ?, ?, ?, ?, ?, 'research_training', ?)",
                r,
            )

    sup = FunnelProportionalitySupervisor(data_dir=tmp_path)
    sup._enqueue_priority_league_synthesis()

    with sqlite3.connect(eng_db) as ec:
        rows = ec.execute("SELECT league, payload FROM learning_jobs WHERE kind='priority_model_synthesis'").fetchall()

    enqueued_keys = {json.loads(p)["segment_key"] for _, p in rows}
    enqueued_leagues = {lg for lg, _ in rows}
    # All 5 non-NBA full_game core markets MUST be enqueued (zero Head-of-Line starvation!)
    for expected in (
        "NFL|full_game|moneyline",
        "NHL|full_game|moneyline",
        "EPL|full_game|home_total",
        "NCAAM|full_game|moneyline",
        "UCL|full_game|moneyline",
    ):
        assert expected in enqueued_keys, f"{expected} was starved! Got: {sorted(enqueued_keys)}"
    assert len(enqueued_leagues) >= 5


def test_watchdog_league_synthesis_targets_actual_tier1_market_with_cooldown(tmp_path):
    import json
    import sqlite3
    from betting_engine.bottleneck_watchdog import BottleneckWatchdog

    eng_db = tmp_path / "engine.sqlite3"
    inc_db = tmp_path / "shadow_incubator.sqlite3"

    with sqlite3.connect(eng_db) as ec:
        ec.execute(
            """
            CREATE TABLE learning_jobs (
                id TEXT PRIMARY KEY, kind TEXT, league TEXT, status TEXT,
                created_at TEXT, updated_at TEXT, next_attempt TEXT, attempts INTEGER, payload TEXT
            )
            """
        )

    with sqlite3.connect(inc_db) as ic:
        ic.execute(
            """
            CREATE TABLE demoted_markets (
                id TEXT PRIMARY KEY, segment_key TEXT, league TEXT, scope TEXT,
                family TEXT, sub_family TEXT, incubation_phase TEXT, last_screened_at TEXT
            )
            """
        )
        # spreads is ALREADY incubating in Tier 2; moneyline is in Tier 1 research_training
        ic.execute(
            "INSERT INTO demoted_markets VALUES ('d1', 'NCAAM|full_game|spreads', 'NCAAM', 'full_game', 'spreads', 'spreads', 'incubating_with_new_model', '2026-12-08T01:00:00+00:00')"
        )
        ic.execute(
            "INSERT INTO demoted_markets VALUES ('d2', 'NCAAM|full_game|moneyline', 'NCAAM', 'full_game', 'moneyline', 'moneyline', 'research_training', NULL)"
        )

    wd = BottleneckWatchdog(data_dir=tmp_path)
    wd._enqueue_league_synthesis("NCAAM")
    # Second call immediately must be skipped by 6h cooldown (no job churn)
    wd._enqueue_league_synthesis("NCAAM")

    with sqlite3.connect(eng_db) as ec:
        rows = ec.execute("SELECT id, payload FROM learning_jobs WHERE kind='market_gap_model_synthesis'").fetchall()

    assert len(rows) == 1
    payload = json.loads(rows[0][1])
    assert payload["market"] == "moneyline"
    assert payload["model_scope"] == "full_game"



def test_funnel_supervisor_caps_active_priority_synthesis_queue(tmp_path):
    import sqlite3
    from betting_engine.funnel_proportionality_supervisor import FunnelProportionalitySupervisor

    eng_db = tmp_path / "engine.sqlite3"
    inc_db = tmp_path / "shadow_incubator.sqlite3"

    with sqlite3.connect(eng_db) as ec:
        ec.execute(
            """
            CREATE TABLE learning_jobs (
                id TEXT PRIMARY KEY, kind TEXT, league TEXT, status TEXT,
                created_at TEXT, updated_at TEXT, next_attempt TEXT, attempts INTEGER, payload TEXT
            )
            """
        )

    with sqlite3.connect(inc_db) as ic:
        ic.execute(
            """
            CREATE TABLE demoted_markets (
                id TEXT PRIMARY KEY, segment_key TEXT, league TEXT, scope TEXT,
                family TEXT, sub_family TEXT, incubation_phase TEXT, last_screened_at TEXT
            )
            """
        )
        for i in range(40):
            lg = ("NBA", "NHL", "NFL", "UCL", "NCAAM")[i % 5]
            ic.execute(
                "INSERT INTO demoted_markets VALUES (?, ?, ?, 'full_game', 'moneyline', 'moneyline', 'research_training', NULL)",
                (f"d_{i}", f"{lg}|full_game|moneyline_{i}", lg),
            )

    sup = FunnelProportionalitySupervisor(data_dir=tmp_path)
    sup._enqueue_priority_league_synthesis()
    sup._enqueue_priority_league_synthesis()
    sup._enqueue_priority_league_synthesis()

    with sqlite3.connect(eng_db) as ec:
        cnt = ec.execute(
            "SELECT COUNT(*) FROM learning_jobs WHERE kind='priority_model_synthesis' AND status='queued'"
        ).fetchone()[0]
    assert cnt == 15


def test_tennis_1st_set_scope_and_comma_name_matching():
    from betting_engine.market_catalog import classify
    from betting_engine.team_identity import exact_team_name_match

    assert classify({"league": "ATP", "market": "1st Set - Winner"})["scope"] == "period_1"
    assert classify({"league": "WTA", "market": "2nd Set - Total Games"})["scope"] == "period_2"
    assert exact_team_name_match("Basile, Pierluigi", "Pierluigi Basile") is True
    assert exact_team_name_match("Pierluigi Basile", "Basile, Pierluigi") is True
    assert exact_team_name_match("The Citadel Bulldogs", "Citadel Bulldogs") is True
    assert exact_team_name_match("Basile, Pierluigi", "Jan Kumstat") is False
