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
