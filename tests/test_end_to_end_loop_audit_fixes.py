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


def test_historical_trainer_games_json_fallback_leak_free(tmp_path):
    """Anti-tautological check: when incubated_wagers has 0 NHL rows, _fetch_settled_wagers
    must synthesize leak-free historical WagerRows from games.json evaluated against
    actual official final scores, with odds >= 1.40 and chronological zero-lookahead."""
    import json
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from betting_engine.historical_trainer import HistoricalCandidateTrainer

    inc_db = tmp_path / "shadow_incubator.sqlite3"
    with sqlite3.connect(inc_db) as ic:
        ic.execute(
            """
            CREATE TABLE incubated_wagers (
                id TEXT PRIMARY KEY, game_id TEXT, league TEXT, scope TEXT,
                family TEXT, sub_family TEXT, selection TEXT, line REAL, odds REAL,
                model_prob REAL, market_prob REAL, side TEXT, status TEXT,
                result TEXT, pnl REAL, captured_at TEXT, settled_at TEXT
            )
            """
        )
        # Seed 1 settled row for a different league so db_path stays isolated from global INCUBATOR_DB
        ic.execute(
            """
            INSERT INTO incubated_wagers VALUES (
                'seed_1', 'atp_seed', 'ATP', 'full_game', 'moneyline', 'moneyline',
                'Player A', NULL, 1.85, 0.55, 0.52, 'home', 'settled', 'won', 0.85,
                '2026-01-01T10:00:00+00:00', '2026-01-01T12:00:00+00:00'
            )
            """
        )

    teams = ["TOR", "BOS", "EDM", "COL", "NYR", "FLA", "DAL", "CAR"]
    t0 = datetime(2026, 1, 1, 19, 0, tzinfo=timezone.utc)
    games = []
    for i in range(60):
        h = teams[i % len(teams)]
        a = teams[(i + 3) % len(teams)]
        hs = 4 if (i % 3 == 0) else 2
        as_ = 2 if (i % 3 == 0) else 3
        games.append({
            "id": f"nhl_g_{i}",
            "league": "NHL",
            "state": "final",
            "start": (t0 + timedelta(days=i)).isoformat(),
            "home_id": h,
            "away_id": a,
            "home": h,
            "away": a,
            "home_score": hs,
            "away_score": as_,
        })
    (tmp_path / "games.json").write_text(json.dumps(games), encoding="utf-8")

    trainer = HistoricalCandidateTrainer(db_path=inc_db)
    ml_rows = trainer._fetch_settled_wagers("NHL", "full_game", "moneyline")
    ht_rows = trainer._fetch_settled_wagers("NHL", "full_game", "home_total")

    assert len(ml_rows) >= 30
    assert len(ht_rows) >= 30
    assert len({r.game_id for r in ml_rows}) >= 20
    # WagerRow tuple layout: (sel, line_val, odds_val, mod_p, mkt_p, side_val, res_str, pnl_val, start_ts)
    assert all(r[2] >= 1.40 for r in ml_rows + ht_rows)
    assert all(0.02 <= r[3] <= 0.98 for r in ml_rows + ht_rows)

    # Verify outcome grading strictly matches real final scores
    score_by_id = {g["id"]: (g["home_score"], g["away_score"]) for g in games}
    for r in ml_rows:
        hs, as_ = score_by_id[r.game_id]
        expected_win = (hs > as_) if r[5] == "home" else (as_ > hs)
        assert r[6] == ("won" if expected_win else "lost")

    # Zero-lookahead invariant: flipping the final 10 games' scores must NOT change
    # the pre-game model_prob of the earliest synthesized wager.
    first_id, first_side, first_p = ml_rows[0].game_id, ml_rows[0][5], ml_rows[0][3]
    games_mut = json.loads((tmp_path / "games.json").read_text(encoding="utf-8"))
    for g in games_mut[-10:]:
        g["home_score"], g["away_score"] = g["away_score"] + 5, g["home_score"]
    (tmp_path / "games.json").write_text(json.dumps(games_mut), encoding="utf-8")
    ml_rows_mut = trainer._fetch_settled_wagers("NHL", "full_game", "moneyline")
    match = [r for r in ml_rows_mut if r.game_id == first_id and r[5] == first_side]
    assert match and abs(match[0][3] - first_p) < 1e-12


def test_codex_synthesizer_pre_llm_oos_gate_skips_impossible_sample(tmp_path, monkeypatch):
    """When OOS slice cannot possibly satisfy Crucible min sample/distinct-game gates,
    synthesize_and_screen_candidate must defer immediately via pre_llm_oos_gate without
    calling any LLM provider."""
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from betting_engine.codex_model_synthesizer import CodexModelSynthesizer

    inc_db = tmp_path / "shadow_incubator.sqlite3"
    t0 = datetime(2026, 2, 1, 18, 0, tzinfo=timezone.utc)
    with sqlite3.connect(inc_db) as ic:
        ic.execute(
            """
            CREATE TABLE incubated_wagers (
                id TEXT PRIMARY KEY, game_id TEXT, league TEXT, scope TEXT,
                family TEXT, sub_family TEXT, selection TEXT, line REAL, odds REAL,
                model_prob REAL, market_prob REAL, side TEXT, status TEXT,
                result TEXT, pnl REAL, captured_at TEXT, settled_at TEXT
            )
            """
        )
        # 12 settled wagers across 12 games -> 60/40 split yields only ~5 OOS wagers (< 10 required)
        for i in range(12):
            ts = (t0 + timedelta(hours=i)).isoformat()
            ic.execute(
                """
                INSERT INTO incubated_wagers VALUES (
                    ?, ?, 'NBA', 'period_1', 'team_totals', 'team_totals', 'Over 28.5', 28.5, 1.91,
                    0.55, 0.50, 'over', 'settled', 'won', 0.91, ?, ?
                )
                """,
                (f"w_{i}", f"nba_g_{i}", ts, ts),
            )

    synth = CodexModelSynthesizer(data_dir=tmp_path, db_path=inc_db)

    def _forbidden_llm(*args, **kwargs):
        raise AssertionError("LLM provider must never be invoked when OOS gate fails!")

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(synth, "_invoke_llm_for_model", _forbidden_llm, raising=False)

    rec = synth.synthesize_and_screen_candidate("NBA|period_1|team_totals")
    assert rec.generator_provider == "pre_llm_oos_gate"
    assert rec.validation_passed is False
    assert "Pre-LLM OOS gate deferred" in (rec.failure_reason or "")


def test_nhl_starting_goalie_forecast_adjustment_and_shrinkage(tmp_path):
    """Verify FreeNHLDataSource Empirical Bayes shrinkage + ESPN abbrev mapping and
    LeagueModel.forecast() bounded NHL goalie save-percentage adjustment."""
    import json
    from datetime import datetime, timedelta, timezone
    from betting_engine.domain import Game
    from betting_engine.models import LeagueModel
    from betting_engine.free_data_sources import FreeNHLDataSource

    # 1. Empirical Bayes shrinkage and ESPN->NHL abbrev normalization (TB -> TBL)
    ds = FreeNHLDataSource(cache_dir=tmp_path)
    now_ts = datetime.now(timezone.utc).timestamp()
    club_cache = ds._cache_path("club_stats_TBL")
    club_cache.write_text(
        json.dumps({
            "_fetched_at_ts": now_ts,
            "payload": {
                "goalies": [
                    {
                        "firstName": {"default": "Andrei"},
                        "lastName": {"default": "Vasilevskiy"},
                        "gamesPlayed": 30,
                        "gamesStarted": 30,
                        "savePercentage": 0.924,
                    }
                ]
            },
        }),
        encoding="utf-8",
    )
    info = ds.get_team_goalie_save_pct("TB")
    assert info is not None
    expected_shrunk = round((0.924 * 30 + 0.904 * 10.0) / 40.0, 4)
    assert info["shrunk_sv_pct"] == expected_shrunk
    assert info["name"] == "Andrei Vasilevskiy"

    # 2. LeagueModel.forecast() NHL goalie impact & strict mathematical bounds
    teams = ["TOR", "BOS", "EDM", "COL", "NYR", "FLA"]
    t0 = datetime(2025, 1, 1, 19, 0, tzinfo=timezone.utc)
    hist = []
    for i in range(300):
        h = teams[i % len(teams)]
        a = teams[(i + 2 + (i % 3)) % len(teams)]
        if a == h:
            a = teams[(i + 1) % len(teams)]
        hist.append(
            Game(
                id=f"nhl_hist_{i}",
                league="NHL",
                start=(t0 + timedelta(hours=12 * i)).isoformat(),
                home=h,
                away=a,
                home_id=h,
                away_id=a,
                home_abbr=h,
                away_abbr=a,
                state="final",
                season=2025,
                home_score=4 if (i % 2 == 0) else 2,
                away_score=2 if (i % 2 == 0) else 4,
            )
        )
    as_of = t0 + timedelta(hours=12 * 305)
    model = LeagueModel("NHL").fit(hist, as_of)

    future_ts = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    base_game = Game(
        id="nhl_future_1",
        league="NHL",
        start=future_ts,
        home="TOR",
        away="BOS",
        home_id="TOR",
        away_id="BOS",
        home_abbr="TOR",
        away_abbr="BOS",
        state="scheduled",
        season=2025,
        context={"nhl_goalies": {"home_sv_pct": 0.904, "away_sv_pct": 0.904}},
    )
    edge_game = Game(
        id="nhl_future_2",
        league="NHL",
        start=future_ts,
        home="TOR",
        away="BOS",
        home_id="TOR",
        away_id="BOS",
        home_abbr="TOR",
        away_abbr="BOS",
        state="scheduled",
        season=2025,
        context={"nhl_goalies": {"home_sv_pct": 0.930, "away_sv_pct": 0.880}},
    )
    fc_base = model.forecast(base_game)
    fc_edge = model.forecast(edge_game)

    assert fc_edge.home_probability > fc_base.home_probability
    assert fc_edge.margin > fc_base.margin
    assert (fc_edge.margin - fc_base.margin) <= 0.45 + 1e-9
    assert 0.02 <= fc_edge.home_probability <= 0.98
    assert any("NHL starting goalie adjustment applied" in w for w in fc_edge.warnings)


def test_market_decomposer_blocks_exotic_contamination():
    """Verify market_decomposer never routes 3-way Over-Exact-Under, Winner & Total combos,
    3-way European soccer handicaps (a:b), or Tennis Correct Score / To Win a Set into
    2-way totals, team_total, spreads, or set_handicap."""
    from betting_engine.market_decomposer import decompose_market

    # 1. Total (Over-Exact-Under) must NOT emit into 2-way totals
    m_exact = {
        "name": "Total (Over-Exact-Under)",
        "outcomes": [
            {"name": "Over 221", "odds": 1.95},
            {"name": "Exact 221", "odds": 35.0},
            {"name": "Under 221", "odds": 1.95},
        ],
    }
    assert decompose_market(m_exact, league="NBA", fixture_id="f1") == []

    # 2. Winner & Total must NOT emit into team_total
    m_wt = {
        "name": "Winner & Total (Incl. Overtime)",
        "outcomes": [
            {"name": "Lamar Cardinals & Under 167.5", "odds": 17.0},
            {"name": "Oregon State Beavers & Over 167.5", "odds": 2.4},
        ],
    }
    assert decompose_market(m_wt, league="NCAAM", fixture_id="f2") == []

    # 3. 3-way European soccer handicap (a:b) must NOT emit into 2-way spreads
    m_ehcp = {
        "name": "2nd Half - Handicap",
        "outcomes": [
            {"name": "Cagliari (0:2)", "odds": 1.05},
            {"name": "Draw (2:0)", "odds": 11.0},
            {"name": "Venezia (2:0)", "odds": 28.0},
        ],
    }
    assert decompose_market(m_ehcp, league="SERIEA", fixture_id="f3") == []

    # 4. Tennis Correct Score & To Win a Set must NOT emit into set_handicap
    m_cs = {
        "name": "1st Set - Correct Score",
        "outcomes": [{"name": "4:6", "odds": 11.0}, {"name": "6:4", "odds": 5.5}],
    }
    assert decompose_market(m_cs, league="ATP", fixture_id="f4") == []

    m_winset = {
        "name": "Zhukov, Maxim to Win a Set",
        "outcomes": [{"name": "Yes", "odds": 1.08}, {"name": "No", "odds": 11.0}],
    }
    assert decompose_market(m_winset, league="CHALLENGER", fixture_id="f5") == []

    # 5. Control: genuine 2-way markets STILL decompose cleanly
    m_tot = {
        "name": "Total (Incl. Overtime)",
        "specifiers": "total=221.5",
        "outcomes": [{"name": "Over 221.5", "odds": 1.91}, {"name": "Under 221.5", "odds": 1.91}],
    }
    c_tot = decompose_market(m_tot, league="NBA", fixture_id="f6")
    assert len(c_tot) == 2 and all(c.sub_family == "totals" for c in c_tot)

    m_sh = {
        "name": "1st Set - Games Handicap",
        "specifiers": "hcp=-1.5",
        "outcomes": [{"name": "Alcaraz (-1.5)", "odds": 1.85}, {"name": "Sinner (+1.5)", "odds": 1.95}],
    }
    c_sh = decompose_market(m_sh, league="ATP", fixture_id="f7")
    assert len(c_sh) == 2 and all(c.sub_family == "set_handicap" for c in c_sh)


def test_shadow_settlement_ground_truth_exact_and_exotics(tmp_path):
    """Anti-tautological settlement test against real historical score scenarios:
    - NBA 116-101 (sum=217): Exact 221 MUST be 'lost' (-1.0), Exact 217 MUST be 'won' (+34.0)
    - NCAAM 117-90: Winner & Total misrouted into team_total MUST fail closed (remain open, not 'won')
    - SERIEA 0-0: European 3-way Handicap 'Venezia (2:0)' MUST fail closed (not 'won')
    - ATP: '1st Set - Correct Score' '4:6' in set_handicap MUST fail closed (not 'won')"""
    import sqlite3
    from datetime import datetime, timezone
    from betting_engine.domain import Game
    from betting_engine.shadow_market_incubator import ShadowMarketIncubator

    inc_db = tmp_path / "shadow_incubator.sqlite3"
    inc = ShadowMarketIncubator(data_dir=tmp_path, db_path=inc_db)
    now_iso = datetime.now(timezone.utc).isoformat()

    with sqlite3.connect(inc_db) as c:
        rows = [
            # Exact 221 on 116-101 (217) -> MUST BE LOST
            ("w_ex_lose", "NBA:1", "NBA:1", "NBA", "full_game", "american_derivatives", "totals",
             "Total (Over-Exact-Under)", "Exact 221", "exact", 221.0, 35.0, 0.35, 0.0, 0.0286, 0.5, 25, now_iso, "open", "tournament_challenger"),
            # Exact 217 on 116-101 (217) -> MUST BE WON
            ("w_ex_win", "NBA:1", "NBA:1", "NBA", "full_game", "american_derivatives", "totals",
             "Total (Over-Exact-Under)", "Exact 217", "exact", 217.0, 35.0, 0.04, 0.0, 0.0286, 0.4, 25, now_iso, "open", "tournament_challenger"),
            # Winner & Total in team_total on 117-90 -> MUST FAIL CLOSED (NOT WON)
            ("w_combo", "NCAAM:1", "NCAAM:1", "NCAAM", "full_game", "american_derivatives", "team_total",
             "Winner & Total (Incl. Overtime)", "Lamar Cardinals & Under 167.5", "under", 167.5, 17.0, 0.55, 0.0, 0.058, 0.5, 25, now_iso, "open", "gap_market"),
            # European 3-way handicap Venezia (2:0) on 0-0 -> MUST FAIL CLOSED (NOT WON)
            ("w_ehcp", "SERIEA:1", "SERIEA:1", "SERIEA", "full_game", "american_derivatives", "spreads",
             "Handicap", "Venezia (2:0)", "away", 2.0, 28.0, 0.40, 0.0, 0.035, 0.5, 25, now_iso, "open", "gap_market"),
            # Tennis Correct Score 4:6 in set_handicap -> MUST FAIL CLOSED (NOT WON)
            ("w_tcs", "ATP:1", "ATP:1", "ATP", "full_game", "tennis_sets", "set_handicap",
             "1st Set - Correct Score", "4:6", "away", 4.0, 11.0, 0.30, 0.0, 0.09, 0.5, 25, now_iso, "open", "gap_market"),
        ]
        c.executemany(
            """
            INSERT INTO incubated_wagers (
                id, fixture_id, game_id, league, scope, family, sub_family, raw_market_name,
                selection, side, line, odds, model_prob, push_prob, market_prob, ev,
                dynamic_sample_power_req, captured_at, status, cohort
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        c.commit()

    games = [
        Game(id="NBA:1", league="NBA", start=now_iso, home="HomeA", away="AwayA", home_id="HA", away_id="AA",
             home_abbr="HA", away_abbr="AA", state="final", season=2026, home_score=116, away_score=101),
        Game(id="NCAAM:1", league="NCAAM", start=now_iso, home="Oregon State Beavers", away="Lamar Cardinals", home_id="OS", away_id="LC",
             home_abbr="OS", away_abbr="LC", state="final", season=2026, home_score=117, away_score=90),
        Game(id="SERIEA:1", league="SERIEA", start=now_iso, home="Cagliari", away="Venezia", home_id="CAG", away_id="VEN",
             home_abbr="CAG", away_abbr="VEN", state="final", season=2026, home_score=0, away_score=0),
        Game(id="ATP:1", league="ATP", start=now_iso, home="Player A", away="Player B", home_id="PA", away_id="PB",
             home_abbr="PA", away_abbr="PB", state="final", season=2026, home_score=10, away_score=10),
    ]
    inc.settle_incubated_wagers(games, as_of=now_iso)

    with sqlite3.connect(inc_db) as c:
        res = dict(c.execute("SELECT id, status || ':' || COALESCE(result, '') || ':' || COALESCE(CAST(pnl AS TEXT), '') FROM incubated_wagers").fetchall())
    assert res["w_ex_lose"].startswith("settled:lost:-1.0")
    assert res["w_ex_win"].startswith("settled:won:34.0")
    assert res["w_combo"].startswith("open:")
    assert res["w_ehcp"].startswith("open:")
    assert res["w_tcs"].startswith("open:")


def test_clean_wager_filter_and_recalibrated_at_protection(tmp_path):
    """Verify HistoricalCandidateTrainer excludes contaminated rows and diagnose_and_repair
    does not overwrite recalibrated_at for active incubating_with_new_model segments or within 72h cooldown."""
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from betting_engine.historical_trainer import HistoricalCandidateTrainer
    from betting_engine.shadow_market_incubator import ShadowMarketIncubator

    inc_db = tmp_path / "shadow_incubator.sqlite3"
    inc = ShadowMarketIncubator(data_dir=tmp_path, db_path=inc_db)
    t0 = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
    now_iso = (t0 + timedelta(days=5)).isoformat()

    with sqlite3.connect(inc_db) as c:
        # 25 legacy baseline losing wagers + 8 post-admission winning wagers on NHL|full_game|totals
        # (actively incubating_with_new_model -> NOT evicted by evaluate_tier2_lifecycle, MUST BE SKIPPED by diagnose_and_repair)
        # + 25 clean losing wagers on NBA|full_game|totals (NOT incubating_with_new_model -> repaired once, then 72h cooldown)
        # + 5 contaminated Exact rows on NBA|full_game|totals -> MUST BE EXCLUDED by HistoricalCandidateTrainer
        admit_iso = (t0 + timedelta(days=2)).isoformat()
        for i in range(25):
            ts = (t0 + timedelta(hours=i)).isoformat()
            c.execute(
                """
                INSERT INTO incubated_wagers (
                    id, fixture_id, game_id, league, scope, family, sub_family, raw_market_name,
                    selection, side, line, odds, model_prob, push_prob, market_prob, ev,
                    dynamic_sample_power_req, captured_at, status, settled_at, result, pnl, brier_model, brier_market, cohort, model_id
                ) VALUES (?, ?, ?, 'NHL', 'full_game', 'totals', 'totals', 'Total', 'Over 5.5', 'over', 5.5, 1.91,
                          0.60, 0.0, 0.50, 0.05, 25, ?, 'settled', ?, 'lost', -1.0, 0.36, 0.25, 'gap_market', 'baseline')
                """,
                (f"nhl_{i}", f"nhl_g_{i}", f"nhl_g_{i}", ts, ts),
            )
            c.execute(
                """
                INSERT INTO incubated_wagers (
                    id, fixture_id, game_id, league, scope, family, sub_family, raw_market_name,
                    selection, side, line, odds, model_prob, push_prob, market_prob, ev,
                    dynamic_sample_power_req, captured_at, status, settled_at, result, pnl, brier_model, brier_market, cohort
                ) VALUES (?, ?, ?, 'NBA', 'full_game', 'totals', 'totals', 'Total', 'Over 220.5', 'over', 220.5, 1.91,
                          0.60, 0.0, 0.50, 0.05, 25, ?, 'settled', ?, 'lost', -1.0, 0.36, 0.25, 'gap_market')
                """,
                (f"nba_{i}", f"nba_g_{i}", f"nba_g_{i}", ts, ts),
            )
        for k in range(8):
            ts = (t0 + timedelta(days=3, hours=k)).isoformat()
            c.execute(
                """
                INSERT INTO incubated_wagers (
                    id, fixture_id, game_id, league, scope, family, sub_family, raw_market_name,
                    selection, side, line, odds, model_prob, push_prob, market_prob, ev,
                    dynamic_sample_power_req, captured_at, status, settled_at, result, pnl, brier_model, brier_market, cohort, model_id
                ) VALUES (?, ?, ?, 'NHL', 'full_game', 'totals', 'totals', 'Total', 'Over 5.5', 'over', 5.5, 1.91,
                          0.58, 0.0, 0.50, 0.05, 25, ?, 'settled', ?, 'won', 0.91, 0.17, 0.25, 'tournament_challenger', 'nhl_new_cand_1')
                """,
                (f"nhl_new_{k}", f"nhl_ng_{k}", f"nhl_ng_{k}", ts, ts),
            )
        for j in range(5):
            ts = (t0 + timedelta(hours=30 + j)).isoformat()
            c.execute(
                """
                INSERT INTO incubated_wagers (
                    id, fixture_id, game_id, league, scope, family, sub_family, raw_market_name,
                    selection, side, line, odds, model_prob, push_prob, market_prob, ev,
                    dynamic_sample_power_req, captured_at, status, settled_at, result, pnl, brier_model, brier_market, cohort
                ) VALUES (?, ?, ?, 'NBA', 'full_game', 'totals', 'totals', 'Total (Over-Exact-Under)', 'Exact 221', 'exact', 221.0, 35.0,
                          0.40, 0.0, 0.03, 0.50, 25, ?, 'settled', ?, 'won', 34.0, 0.36, 0.94, 'gap_market')
                """,
                (f"nba_ex_{j}", f"nba_ex_g_{j}", f"nba_ex_g_{j}", ts, ts),
            )
        c.execute(
            """
            INSERT INTO demoted_markets (
                id, segment_key, league, scope, family, sub_family, demoted_at,
                rolling_roi, rolling_pnl, games, reason, stats, incubated_model_id,
                model_archetype, historical_roi, historical_brier_delta, historical_sample_size,
                incubation_phase, admitted_to_incubator_at
            ) VALUES ('d_nhl', 'NHL|full_game|totals', 'NHL', 'full_game', 'totals', 'totals', ?, -0.1, -2.0, 10, 'test', '{}', 'nhl_new_cand_1', 'copula_test', 0.08, 0.01, 50, 'incubating_with_new_model', ?)
            """,
            (t0.isoformat(), admit_iso),
        )
        c.commit()

    # 1. HistoricalCandidateTrainer must exclude the 5 Exact rows (only 25 clean rows returned)
    trainer = HistoricalCandidateTrainer(db_path=inc_db)
    nba_rows = trainer._fetch_settled_wagers("NBA", "full_game", "totals")
    assert len(nba_rows) == 25
    assert all(r[5] != "exact" for r in nba_rows)

    # 2. diagnose_and_repair must SKIP NHL (incubating_with_new_model), repair NBA once, then respect 72h cooldown
    rep1 = inc.diagnose_and_repair_stuck_incubator_markets(min_samples=20, as_of=now_iso)
    seg_keys_1 = {r["segment_key"] for r in rep1}
    assert "NHL|full_game|totals" not in seg_keys_1
    assert "NBA|full_game|totals" in seg_keys_1

    # Calling again 1 hour later must NOT overwrite recalibrated_at (72h cooldown)
    rep2 = inc.diagnose_and_repair_stuck_incubator_markets(
        min_samples=20, as_of=(t0 + timedelta(days=5, hours=1)).isoformat()
    )
    assert rep2 == []


def test_evaluate_demotions_not_shielded_by_umbrella_canon_k_collision(tmp_path):
    """Anti-tautological regression test for the NHL|period_3|american_derivatives:spreads bug:
    When an umbrella key ('NHL|period_3|american_derivatives' for three_way) is already in
    demoted_markets, an actively graduated sibling ('NHL|period_3|american_derivatives:spreads')
    suffering live drawdown MUST still be evaluated and demoted out of graduated_markets."""
    import json
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from betting_engine.shadow_market_incubator import (
        ShadowMarketIncubator,
        load_graduated_markets,
        save_graduated_markets,
    )

    inc_db = tmp_path / "shadow_incubator.sqlite3"
    eng_db = tmp_path / "engine.sqlite3"
    inc = ShadowMarketIncubator(data_dir=tmp_path, db_path=inc_db)
    t0 = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)

    save_graduated_markets(
        {
            "NHL|period_3|american_derivatives:spreads": {
                "id": "grad_nhl_p3_sp",
                "segment_key": "NHL|period_3|american_derivatives:spreads",
                "league": "NHL",
                "scope": "period_3",
                "family": "american_derivatives",
                "sub_family": "spreads",
                "graduated_at": t0.isoformat(),
                "stats": {"sample_size": 30, "total_pnl": 10.0, "roi": 0.33},
            }
        },
        tmp_path,
    )

    # Seed colliding umbrella key in demoted_markets (three_way)
    with sqlite3.connect(inc_db) as sc:
        sc.execute(
            """
            INSERT INTO demoted_markets (
                id, segment_key, league, scope, family, sub_family, demoted_at,
                rolling_roi, rolling_pnl, games, reason, stats, incubation_phase
            ) VALUES ('d_umb', 'NHL|period_3|american_derivatives', 'NHL', 'period_3', 'american_derivatives', 'three_way', ?, -0.2, -3.0, 10, 'three_way loss', '{}', 'research_training')
            """,
            (t0.isoformat(),),
        )
        sc.commit()

    # Seed 12 live losing decisions on NHL period_3:spreads (-$4.00 on $6.00 staked = -66.7% ROI)
    with sqlite3.connect(eng_db) as ec:
        ec.execute(
            """
            CREATE TABLE system_decisions (
                family TEXT, tip_id TEXT, issued_at TEXT, payload TEXT,
                status TEXT, pnl REAL, outcome_evidence TEXT
            )
            """
        )
        ec.execute(
            """
            CREATE TABLE learning_jobs (
                id TEXT PRIMARY KEY, kind TEXT, league TEXT, status TEXT,
                created_at TEXT, updated_at TEXT, next_attempt TEXT, attempts INTEGER, payload TEXT
            )
            """
        )
        # Seed 22 EARLY winning decisions (so all-time PnL is positive), followed by 15 RECENT losing decisions.
        # Previously ORDER BY issued_at DESC caused matching_decisions[-20:] to inspect the 20 OLDEST winners!
        for j in range(22):
            iss = (t0 + timedelta(hours=12 * (j + 1))).isoformat()
            payload = json.dumps(
                {
                    "league": "NHL",
                    "model_scope": "period_3",
                    "market": "period_3:spreads",
                    "stake": 0.50,
                }
            )
            ec.execute(
                "INSERT INTO system_decisions VALUES ('spreads', ?, ?, ?, 'won', 0.45, '{}')",
                (f"early_{j}", iss, payload),
            )
        for i in range(15):
            iss = (t0 + timedelta(days=15 + i)).isoformat()
            won = i in (0, 7)
            pnl = 0.40 if won else -0.50
            payload = json.dumps(
                {
                    "league": "NHL",
                    "model_scope": "period_3",
                    "market": "period_3:spreads",
                    "stake": 0.50,
                }
            )
            ec.execute(
                "INSERT INTO system_decisions VALUES ('spreads', ?, ?, ?, ?, ?, '{}')",
                (f"t_{i}", iss, payload, "won" if won else "lost", pnl),
            )
        ec.commit()

    res = inc.evaluate_demotions_and_substitutions(engine_db_path=eng_db, as_of=(t0 + timedelta(days=35)).isoformat())
    dem_keys = [d["segment_key"] for d in (res.get("demotions") or [])]
    assert "NHL|period_3|american_derivatives:spreads" in dem_keys
    assert "NHL|period_3|american_derivatives:spreads" not in load_graduated_markets(tmp_path)


def test_strict_runtime_policy_blocks_negative_stress_roi_bets():
    """Verify config/runtime_settings.json uses strict policy so negative stress_roi bets
    (like +0.01% EV EPL half_1:dc or -21% stress_roi NHL period_3:spreads) are unfunded ($0),
    while genuine stress_roi >= 3% opportunities remain funded."""
    import json
    from pathlib import Path
    from betting_engine.funding_policy import funding_basis

    cfg = json.loads(Path("config/runtime_settings.json").read_text(encoding="utf-8"))
    assert cfg["recommendation_policy"] == "strict"
    assert cfg["minimum_roi"] >= 0.03

    # 1. Yesterday's real losing EPL half_1:double_chance (+0.01% EV, -9.11% stress_roi) -> MUST BE UNFUNDED
    epl_noise = {
        "league": "EPL",
        "market": "half_1:double_chance",
        "model_scope": "half_1",
        "probability": 0.658,
        "stress_probability": 0.598,
        "push_probability": 0.0,
        "reference_odds": 1.52,
    }
    b_epl = funding_basis(epl_noise, cfg)
    assert b_epl["eligible"] is False
    assert b_epl["tier"] == "unfunded"
    assert b_epl["maximum_stake"] == 0.0

    # 2. Yesterday's real losing NHL period_3:spreads (+4.81% EV, -21.01% stress_roi) -> MUST BE UNFUNDED
    nhl_noise = {
        "league": "NHL",
        "market": "period_3:spreads",
        "model_scope": "period_3",
        "probability": 0.628,
        "stress_probability": 0.473,
        "push_probability": 0.0,
        "reference_odds": 1.67,
    }
    b_nhl = funding_basis(nhl_noise, cfg)
    assert b_nhl["eligible"] is False
    assert b_nhl["tier"] == "unfunded"
    assert b_nhl["maximum_stake"] == 0.0

    # 3. Genuine calibrated edge (stress_roi >= +3.0%) -> MUST BE FUNDED (stress_value)
    nfl_edge = {
        "league": "NFL",
        "market": "half_1:spreads",
        "model_scope": "half_1",
        "probability": 0.66,
        "stress_probability": 0.60,
        "push_probability": 0.0,
        "reference_odds": 1.91,
    }
    b_nfl = funding_basis(nfl_edge, cfg)
    assert b_nfl["eligible"] is True
    assert b_nfl["tier"] == "stress_value"
    assert b_nfl["maximum_stake"] == 8.0
