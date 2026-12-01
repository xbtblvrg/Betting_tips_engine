"""Rigorous non-tautological regression tests for the 2026-12-01 Full-System Audit repairs (Workstreams 1-7)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from betting_engine.ai_archetype_developer import AIArchetypeDeveloperAgent
from betting_engine.codex_model_synthesizer import (
    CodexModelSynthesizer,
    _is_archetype_compatible_with_target,
)
from betting_engine.contracts import EXTENDED_LEAGUE_SET, EXTENDED_SOCCER_LEAGUES
from betting_engine.domain import Game, utcnow
from betting_engine.funnel_proportionality_supervisor import FunnelProportionalitySupervisor
from betting_engine.markets import SUPPORTED_MODEL_LEAGUES, StakeSportsbook
from betting_engine.models import build_league_model
from betting_engine.native_test_protocol import PINNED
from betting_engine.polymarket_executor import PolymarketAutonomousExecutor
from betting_engine.polymarket_rd_prioritizer import PolymarketRDPrioritizer
from betting_engine.providers import SOCCER_ESPN_PATHS, SportsData, _preserve_verified_context
from betting_engine.shadow_market_incubator import ShadowMarketIncubator
from betting_engine.soccer_model import SoccerModel
from betting_engine.stake_api import SPORTS, TOURNAMENTS, soccer_league
from betting_engine.supreme_autonomous_governor import (
    SupremeAutonomousGovernor,
    get_supreme_governor_status,
)
from betting_engine.system_resource_governor import update_governor_status_file
from betting_engine.tennis_engine import TennisLeagueModel
from betting_engine.tournament_engine import TournamentEngine

ROOT = Path(__file__).resolve().parents[1]


def _make_game(
    game_id: str,
    league: str,
    start_dt: datetime,
    home: str,
    away: str,
    home_id: str = "H1",
    away_id: str = "A1",
    home_abbr: str = "HOM",
    away_abbr: str = "AWY",
    state: str = "scheduled",
    home_score: int | None = None,
    away_score: int | None = None,
    context: dict | None = None,
) -> Game:
    return Game(
        id=game_id,
        league=league,
        start=start_dt.isoformat().replace("+00:00", "Z"),
        home=home,
        away=away,
        home_id=home_id,
        away_id=away_id,
        home_abbr=home_abbr,
        away_abbr=away_abbr,
        state=state,
        season=start_dt.year,
        home_score=home_score,
        away_score=away_score,
        context=context or {},
    )


def _insert_incubated_wager(
    conn: sqlite3.Connection,
    *,
    wager_id: str,
    game_id: str,
    league: str,
    scope: str,
    family: str,
    sub_family: str,
    selection: str,
    side: str,
    line: float | None,
    odds: float,
    model_prob: float,
    market_prob: float,
    ev: float,
    captured_at: str,
    status: str = "open",
    settled_at: str | None = None,
    result: str | None = None,
    pnl: float | None = None,
    model_id: str | None = "baseline",
) -> None:
    conn.execute(
        """
        INSERT INTO incubated_wagers
        (id, fixture_id, game_id, league, scope, family, sub_family, raw_market_name,
         selection, side, line, odds, model_prob, push_prob, market_prob, ev,
         dynamic_sample_power_req, captured_at, status, settled_at, result, pnl,
         brier_model, brier_market, metadata, cohort, model_id, model_version)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, 25, ?, ?, ?, ?, ?, 0.20, 0.23, '{}', 'gap_market', ?, '1.0')
        """,
        (
            wager_id,
            f"fx_{game_id}",
            game_id,
            league,
            scope,
            family,
            sub_family,
            f"{scope}:{sub_family}",
            selection,
            side,
            line,
            odds,
            model_prob,
            market_prob,
            ev,
            captured_at,
            status,
            settled_at,
            result,
            pnl,
            model_id,
        ),
    )


# ==============================================================================
# WORKSTREAM 1: Protected-Pin SHA-256 Reconciliation
# ==============================================================================

def test_ws1_native_test_protocol_pinned_digests_match_workspace_sources():
    """Every pinned file in native_test_protocol.py must exist and match its exact SHA-256 digest."""
    assert "src/betting_engine/claude_development.py" in PINNED
    for rel_path, expected_sha256 in PINNED.items():
        full_path = ROOT / rel_path
        assert full_path.is_file(), f"Missing pinned file: {rel_path}"
        actual_sha256 = hashlib.sha256(full_path.read_bytes()).hexdigest()
        assert actual_sha256 == expected_sha256, (
            f"SHA-256 mismatch on {rel_path}: expected {expected_sha256}, got {actual_sha256}"
        )


# ==============================================================================
# WORKSTREAM 2: Multi-Sport Coverage Expansion (LALIGA, BUNDESLIGA, SERIEA, CHALLENGER)
# ==============================================================================

def test_ws2_stake_soccer_league_filtering_top_division_only():
    """Top-division men's La Liga, Bundesliga, and Serie A match cleanly; 2nd-div/women/youth/cups/homonyms reject."""
    for lg in ("LALIGA", "BUNDESLIGA", "SERIEA"):
        assert SPORTS[lg] == "soccer"
        assert lg in TOURNAMENTS
        assert lg in EXTENDED_SOCCER_LEAGUES
        assert lg in EXTENDED_LEAGUE_SET
        assert lg in SUPPORTED_MODEL_LEAGUES
    assert "CHALLENGER" in SUPPORTED_MODEL_LEAGUES

    # Valid top-division men's tournaments (both dict category and string category)
    assert soccer_league("soccer", {"slug": "la-liga", "name": "LaLiga", "category": {"slug": "spain"}}) == "LALIGA"
    assert soccer_league("soccer", {"slug": "la-liga", "name": "LaLiga", "category": "spain"}) == "LALIGA"
    assert soccer_league("soccer", {"slug": "primera-division", "name": "Primera Division", "category": {"slug": "spain"}}) == "LALIGA"
    assert soccer_league("soccer", {"slug": "bundesliga", "name": "Bundesliga", "category": {"slug": "germany"}}) == "BUNDESLIGA"
    assert soccer_league("soccer", {"slug": "serie-a", "name": "Serie A", "category": {"slug": "italy"}}) == "SERIEA"

    # Must strictly reject 2nd division, women's, youth/reserve, domestic cups, and non-target countries
    rejected_cases = [
        {"slug": "la-liga-2", "name": "LaLiga 2", "category": {"slug": "spain"}},
        {"slug": "segunda-division", "name": "Segunda Division", "category": {"slug": "spain"}},
        {"slug": "copa-del-rey", "name": "Copa del Rey", "category": {"slug": "spain"}},
        {"slug": "liga-f-women", "name": "Liga F Women", "category": {"slug": "spain"}},
        {"slug": "2-bundesliga", "name": "2. Bundesliga", "category": {"slug": "germany"}},
        {"slug": "2nd-bundesliga", "name": "2nd Bundesliga", "category": {"slug": "germany"}},
        {"slug": "frauen-bundesliga", "name": "Frauen-Bundesliga", "category": {"slug": "germany"}},
        {"slug": "dfb-pokal", "name": "DFB Pokal", "category": {"slug": "germany"}},
        {"slug": "bundesliga", "name": "Admiral Bundesliga", "category": {"slug": "austria"}},
        {"slug": "serie-b", "name": "Serie B", "category": {"slug": "italy"}},
        {"slug": "coppa-italia", "name": "Coppa Italia", "category": {"slug": "italy"}},
        {"slug": "campionato-primavera-1", "name": "Primavera 1", "category": {"slug": "italy"}},
        {"slug": "serie-a-women", "name": "Serie A Women", "category": {"slug": "italy"}},
        {"slug": "brasileiro-serie-a", "name": "Brasileirao Serie A", "category": {"slug": "brazil"}},
    ]
    for tour in rejected_cases:
        assert soccer_league("soccer", tour) is None, f"Should have rejected non-top-division tournament: {tour}"


def test_ws2_espn_soccer_providers_and_independent_domain_models():
    """SoccerModel (LALIGA/BUNDESLIGA/SERIEA) and TennisLeagueModel (CHALLENGER) satisfy probability axioms."""
    now = utcnow()
    assert SOCCER_ESPN_PATHS["LALIGA"] == "soccer/esp.1"
    assert SOCCER_ESPN_PATHS["BUNDESLIGA"] == "soccer/ger.1"
    assert SOCCER_ESPN_PATHS["SERIEA"] == "soccer/ita.1"

    kickoff = (now + timedelta(hours=18)).isoformat().replace("+00:00", "Z")
    sample_scoreboard = {
        "events": [
            {
                "id": "701001",
                "date": kickoff,
                "season": {"year": now.year, "name": "Regular Season"},
                "competitions": [
                    {
                        "date": kickoff,
                        "status": {"type": {"state": "pre", "completed": False}},
                        "competitors": [
                            {
                                "homeAway": "home",
                                "team": {"id": "86", "abbreviation": "RMA", "displayName": "Real Madrid"},
                            },
                            {
                                "homeAway": "away",
                                "team": {"id": "83", "abbreviation": "BAR", "displayName": "Barcelona"},
                            },
                        ],
                    }
                ],
            }
        ]
    }

    class _FakeFetcher:
        def json(self, url, ttl):
            return sample_scoreboard, {"url": url, "fetched_at": now.isoformat(), "sha256": "a" * 64}

    sd = SportsData(fetcher=_FakeFetcher())
    games_esp, _ = sd.soccer_current("LALIGA")
    assert len(games_esp) == 1
    assert games_esp[0].league == "LALIGA"
    assert games_esp[0].home == "Real Madrid"
    assert games_esp[0].away == "Barcelona"

    # Independent SoccerModel probability axioms across all 3 European leagues
    for lg, home_t, away_t in (
        ("LALIGA", "Real Madrid", "Barcelona"),
        ("BUNDESLIGA", "Bayern Munich", "Borussia Dortmund"),
        ("SERIEA", "Inter Milan", "AC Milan"),
    ):
        hist = [
            _make_game(f"{lg}:h1", lg, now - timedelta(days=10), home_t, away_t, state="final", home_score=2, away_score=1),
            _make_game(f"{lg}:h2", lg, now - timedelta(days=5), away_t, home_t, home_id="A1", away_id="H1", state="final", home_score=1, away_score=1),
        ]
        model = build_league_model(lg, hist, as_of=now)
        assert isinstance(model, SoccerModel)
        upcoming = _make_game(f"{lg}:u1", lg, now + timedelta(hours=24), home_t, away_t, state="scheduled")
        fc = model.forecast(upcoming)
        assert 0.02 < fc.home_probability < 0.95
        assert 0.05 < fc.draw_probability < 0.60, f"{lg} must preserve realistic 3-way soccer draw probability"
        assert 0.02 < fc.away_probability < 0.95
        assert abs((fc.home_probability + fc.draw_probability + fc.away_probability) - 1.0) < 1e-6
        assert fc.total > 1.5

    # Independent CHALLENGER TennisLeagueModel probability axioms (2-way, zero draw)
    tennis_hist = [
        _make_game(
            f"CHALLENGER:t{idx}",
            "CHALLENGER",
            now - timedelta(days=20 - idx * 3),
            "Player Alpha",
            "Player Beta",
            state="final",
            home_score=2,
            away_score=0,
            context={"surface": "hard"},
        )
        for idx in range(5)
    ]
    ch_model = build_league_model("CHALLENGER", tennis_hist, as_of=now)
    assert isinstance(ch_model, TennisLeagueModel)
    ch_game = _make_game(
        "CHALLENGER:u1",
        "CHALLENGER",
        now + timedelta(hours=12),
        "Player Alpha",
        "Player Beta",
        state="scheduled",
        context={"surface": "hard", "best_of": 3},
    )
    fc_t = ch_model.forecast(ch_game)
    p_h_t = getattr(fc_t, "home_probability", getattr(fc_t, "home_win", None))
    p_d_t = getattr(fc_t, "draw_probability", getattr(fc_t, "draw", 0.0))
    p_a_t = getattr(fc_t, "away_probability", getattr(fc_t, "away_win", None))
    assert p_d_t == 0.0
    assert 0.05 < p_h_t < 0.99
    assert 0.01 < p_a_t < 0.95
    assert abs((p_h_t + p_a_t) - 1.0) < 1e-6


def test_ws2_challenger_and_extended_soccer_enter_shadow_incubator_ungraduated():
    """Ungraduated CHALLENGER and LALIGA fixtures are marked is_graduated=False ($0.00) with zero missing_league_model drops."""
    now = utcnow()
    start_dt = now + timedelta(hours=8)
    start_ms = int(start_dt.timestamp() * 1000)

    ch_game = _make_game("CHALLENGER:m1", "CHALLENGER", start_dt, "Challenger One", "Challenger Two")
    la_game = _make_game("LALIGA:m1", "LALIGA", start_dt, "Real Madrid", "Sevilla", home_abbr="RMA", away_abbr="SEV")

    ch_fixture = {
        "id": "fx-ch-1",
        "slug": "challenger-one-vs-challenger-two",
        "name": "Challenger One - Challenger Two",
        "date": start_ms,
        "startTime": start_ms,
        "enabled": True,
        "preMatchEnabled": True,
        "status": "active",
        "tournament": {"slug": "challenger-maia", "category": {"slug": "challenger", "sport": {"slug": "tennis"}}},
        "schedule_sources": ["test"],
    }
    ch_mkt = {
        "id": "mkt-ch-1",
        "name": "Winner",
        "status": "active",
        "outcomes": [
            {"id": "o1", "name": "Challenger One", "odds": 1.85, "active": True},
            {"id": "o2", "name": "Challenger Two", "odds": 1.95, "active": True},
        ],
    }
    ch_payload = {
        "fixture": ch_fixture,
        "groups": [{"name": "Main", "markets": [[ch_mkt]], "templates": [{"markets": [ch_mkt]}]}],
    }
    la_fixture = {
        "id": "fx-la-1",
        "slug": "real-madrid-vs-sevilla",
        "name": "Real Madrid - Sevilla",
        "date": start_ms,
        "startTime": start_ms,
        "enabled": True,
        "preMatchEnabled": True,
        "status": "active",
        "tournament": {"slug": "la-liga", "category": {"slug": "spain", "sport": {"slug": "soccer"}}},
        "schedule_sources": ["test"],
    }
    la_mkt = {
        "id": "mkt-la-1",
        "name": "1x2",
        "status": "active",
        "outcomes": [
            {"id": "o3", "name": "Real Madrid", "odds": 1.55, "active": True},
            {"id": "o4", "name": "Draw", "odds": 4.10, "active": True},
            {"id": "o5", "name": "Sevilla", "odds": 5.80, "active": True},
        ],
    }
    la_payload = {
        "fixture": la_fixture,
        "groups": [{"name": "Main", "markets": [[la_mkt]], "templates": [{"markets": [la_mkt]}]}],
    }

    sb = StakeSportsbook(fetcher=object())
    fake_registry = {"CHALLENGER": [{"slug": "challenger-maia"}], "LALIGA": [{"slug": "la-liga"}]}
    fake_bundle_map = {
        "fx-ch-1": (ch_payload, {"fetched_at": now.isoformat()}, {"identity_verified": True, "errors": [], "selected_endpoint": "main", "responses": {"main": "ok"}}, []),
        "fx-la-1": (la_payload, {"fetched_at": now.isoformat()}, {"identity_verified": True, "errors": [], "selected_endpoint": "main", "responses": {"main": "ok"}}, []),
    }

    with patch("betting_engine.stake_api.tournaments", return_value=(fake_registry, {"CHALLENGER", "LALIGA"}, [], [])), patch(
        "betting_engine.stake_api.league_fixtures",
        side_effect=lambda fetcher, lg, *a: ([ch_fixture] if lg == "CHALLENGER" else [la_fixture], [{"fetched_at": now.isoformat()}], [], True),
    ), patch(
        "betting_engine.stake_api.fixture_bundle",
        side_effect=lambda fetcher, fx: fake_bundle_map[fx["id"]],
    ), patch("betting_engine.shadow_market_incubator.load_graduated_markets", return_value={}), patch(
        "betting_engine.shadow_market_incubator.get_demoted_segments", return_value=set()
    ):
        discovered_ungrad, _, _ = sb.discover([ch_game, la_game], horizon=48)

    # Zero inventory items rejected as missing_league_model
    reasons = [row["reason"] for row in sb.inventory]
    assert "missing_league_model" not in reasons
    # Raw fixture markets captured for $0.00 Shadow Incubator paper-trading
    assert "CHALLENGER:m1" in sb.raw_fixture_markets
    assert "LALIGA:m1" in sb.raw_fixture_markets
    # Ungraduated new leagues strictly withheld from funded Stake execution ($0.00 bankroll protection)
    assert discovered_ungrad == []

    # Once Crucible-graduated, the exact same fixtures unlock funded Stake market discovery
    fake_grads = {
        "CHALLENGER|full_game|moneyline": {"league": "CHALLENGER", "scope": "full_game", "family": "moneyline", "sub_family": "moneyline"},
        "LALIGA|full_game|three_way": {"league": "LALIGA", "scope": "full_game", "family": "three_way", "sub_family": "three_way"},
    }
    with patch("betting_engine.stake_api.tournaments", return_value=(fake_registry, {"CHALLENGER", "LALIGA"}, [], [])), patch(
        "betting_engine.stake_api.league_fixtures",
        side_effect=lambda fetcher, lg, *a: ([ch_fixture] if lg == "CHALLENGER" else [la_fixture], [{"fetched_at": now.isoformat()}], [], True),
    ), patch(
        "betting_engine.stake_api.fixture_bundle",
        side_effect=lambda fetcher, fx: fake_bundle_map[fx["id"]],
    ), patch("betting_engine.shadow_market_incubator.load_graduated_markets", return_value=fake_grads), patch(
        "betting_engine.shadow_market_incubator.get_demoted_segments", return_value=set()
    ):
        discovered_grad, _, _ = sb.discover([ch_game, la_game], horizon=48)
    assert len(discovered_grad) == 5  # 2 Challenger moneyline outcomes + 3 La Liga 1x2 outcomes


# ==============================================================================
# WORKSTREAM 3: Tier 1 -> Tier 2 -> Tier 3 Lifecycle, Tagging, Brier Gate & Eviction SQL
# ==============================================================================

def test_ws3_tier2_lifecycle_never_falls_back_to_baseline_or_evicted_wagers(tmp_path: Path):
    """Tier 2 evaluation must strictly isolate incubated_model_id (zero baseline fallback) and persist eviction cleanly."""
    inc = ShadowMarketIncubator(data_dir=tmp_path)
    db_path = inc.db_path
    CodexModelSynthesizer(data_dir=tmp_path, db_path=db_path)
    now = utcnow()
    admitted_iso = (now - timedelta(hours=24)).isoformat()
    after_admit_iso = (now - timedelta(hours=12)).isoformat()

    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            INSERT INTO demoted_markets
            (id, segment_key, league, scope, family, sub_family, demoted_at, rolling_roi, rolling_pnl,
             games, reason, stats, incubated_model_id, model_archetype, historical_roi, historical_brier_delta,
             historical_sample_size, incubation_phase, admitted_to_incubator_at)
            VALUES ('dm_nba_tot', 'NBA|full_game|totals', 'NBA', 'full_game', 'totals', 'totals', ?, -0.12, -4.0,
                    20, 'negative_roi', '{}', 'cand_fresh_01', 'CustomFreshTotalsModel', 0.09, 0.02,
                    30, 'incubating_with_new_model', ?)
            """,
            ((now - timedelta(hours=36)).isoformat(), admitted_iso),
        )

        # Insert 30 winning 'baseline' wagers and 30 winning 'old_evicted_99' wagers AFTER admitted_to_incubator_at
        for idx in range(30):
            for wrong_mid in ("baseline", "old_evicted_99"):
                _insert_incubated_wager(
                    conn,
                    wager_id=f"wk_{wrong_mid}_{idx}",
                    game_id=f"NBA:g_{wrong_mid}_{idx}",
                    league="NBA",
                    scope="full_game",
                    family="totals",
                    sub_family="totals",
                    selection="Over 225.5",
                    side="over",
                    line=225.5,
                    odds=2.10,
                    model_prob=0.56,
                    market_prob=0.48,
                    ev=0.176,
                    captured_at=after_admit_iso,
                    status="settled",
                    settled_at=after_admit_iso,
                    result="won",
                    pnl=1.10,
                    model_id=wrong_mid,
                )
        conn.commit()

    # Step A: cand_fresh_01 has 0 wagers of its own -> MUST NOT fall back to 'baseline' or promote!
    res_zero = inc.evaluate_tier2_lifecycle()
    assert res_zero.get("retained_count", 0) == 1
    assert res_zero.get("evicted_fast_fail_count", 0) == 0
    with sqlite3.connect(str(db_path)) as conn:
        grad_row = conn.execute("SELECT 1 FROM graduated_markets WHERE segment_key = 'NBA|full_game|totals'").fetchone()
        phase_row = conn.execute(
            "SELECT incubation_phase, incubated_model_id FROM demoted_markets WHERE segment_key = 'NBA|full_game|totals'"
        ).fetchone()
    assert grad_row is None
    assert phase_row == ("incubating_with_new_model", "cand_fresh_01")

    # Also verify evaluate_graduation() does NOT promote cand_fresh_01 on 'baseline' wagers!
    grad_res = inc.evaluate_graduation()
    assert len(grad_res) == 0

    # Step B: Insert 26 losing wagers specifically for cand_fresh_01 -> must evict AND insert feedback without SQLite error
    with sqlite3.connect(str(db_path)) as conn:
        for idx in range(26):
            _insert_incubated_wager(
                conn,
                wager_id=f"wk_fresh_{idx}",
                game_id=f"NBA:g_fresh_{idx}",
                league="NBA",
                scope="full_game",
                family="totals",
                sub_family="totals",
                selection="Over 225.5",
                side="over",
                line=225.5,
                odds=1.95,
                model_prob=0.58,
                market_prob=0.51,
                ev=0.131,
                captured_at=after_admit_iso,
                status="settled",
                settled_at=after_admit_iso,
                result="lost",
                pnl=-1.0,
                model_id="cand_fresh_01",
            )
        conn.commit()

    res_evict = inc.evaluate_tier2_lifecycle()
    assert res_evict.get("evicted_fast_fail_count", 0) == 1
    with sqlite3.connect(str(db_path)) as conn:
        fb = conn.execute(
            "SELECT model_id, graduation_status, oos_simulated_roi FROM ai_synthesis_feedback_loop WHERE model_id = 'cand_fresh_01'"
        ).fetchone()
    assert fb is not None, "Eviction feedback row must persist into ai_synthesis_feedback_loop without SQL column error"
    assert fb[0] == "cand_fresh_01"
    assert fb[1] == "evicted_tier2"
    assert fb[2] < -0.50


def test_ws3_shadow_incubator_stamps_bound_candidate_model_id_even_when_baseline_skips(tmp_path: Path):
    """Bound Tier 2 candidate models must evaluate upcoming fixtures and stamp model_id even when forecast is None / baseline skips."""
    from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution

    inc = ShadowMarketIncubator(data_dir=tmp_path)
    db_path = inc.db_path
    CodexModelSynthesizer(data_dir=tmp_path, db_path=db_path)
    te = inc._get_tournament_engine()

    class BoundSpreadCandidateModel(BaseCandidateModel):
        def __init__(self, model_id="cand_bound_01", version="1.0", league="NBA", scope="full_game", family="spreads", metadata=None):
            super().__init__(model_id=model_id, version=version, league=league, scope=scope, family=family, metadata=metadata)

        def predict_distribution(self, game_context):
            return DiscreteDistribution.from_scores({(118, 104): 0.72, (106, 110): 0.28})

    ok_reg, errs_reg = te.register_candidate("NBA|full_game|spreads", BoundSpreadCandidateModel())
    assert ok_reg, f"Failed to register candidate: {errs_reg}"

    now = utcnow()
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            INSERT INTO demoted_markets
            (id, segment_key, league, scope, family, sub_family, demoted_at, rolling_roi, rolling_pnl,
             games, reason, stats, incubated_model_id, model_archetype, incubation_phase, admitted_to_incubator_at)
            VALUES ('dm_bound_1', 'NBA|full_game|american_derivatives:spreads', 'NBA', 'full_game',
                    'american_derivatives', 'spreads', ?, -0.10, -3.0, 15, 'negative_roi', '{}',
                    'cand_bound_01', 'BoundSpreadCandidateModel', 'incubating_with_new_model', ?)
            """,
            (now.isoformat(), now.isoformat()),
        )
        conn.commit()

    game = _make_game("NBA:bound_test_1", "NBA", now + timedelta(hours=6), "Boston Celtics", "Miami Heat")
    raw_markets = [
        {
            "id": "m_hcp_1",
            "name": "Handicap",
            "specifiers": "hcp=-4.5",
            "status": "active",
            "outcomes": [
                {"id": "o_h", "name": "Boston Celtics (-4.5)", "odds": 1.95, "active": True},
                {"id": "o_a", "name": "Miami Heat (+4.5)", "odds": 1.87, "active": True},
            ],
        }
    ]
    # Pass forecast=None so baseline pricing returns None (proving candidate evaluation is decoupled from baseline!)
    wagers = inc.incubate_fixture_gap_markets(
        raw_markets=raw_markets,
        game=game,
        league="NBA",
        forecast=None,
    )
    assert len(wagers) >= 1
    with sqlite3.connect(str(db_path)) as conn:
        rows = conn.execute(
            "SELECT model_id, model_prob, odds, ev FROM incubated_wagers WHERE game_id = 'NBA:bound_test_1'"
        ).fetchall()
    bound_rows = [r for r in rows if r[0] == "cand_bound_01"]
    assert len(bound_rows) >= 1, f"Expected wager stamped with cand_bound_01, got {rows}"
    _, m_prob, m_odds, m_ev = bound_rows[0]
    assert abs(m_ev - round(m_prob * m_odds - 1.0, 4)) < 1e-4
    assert m_ev >= 0.035


def test_ws3_synthesizer_rejects_negative_brier_skill_and_cross_family_mismatch(tmp_path: Path):
    """Cross-family mismatch (AwayTotal on three_way) and negative delta_brier (<= 0.0) must be strictly rejected."""
    assert _is_archetype_compatible_with_target("DynamicAwayTotalPoisson", "team_scoring", "EPL", "three_way") is False
    assert _is_archetype_compatible_with_target("DynamicHomeTotalPoisson", "team_scoring", "NBA", "moneyline") is False
    assert _is_archetype_compatible_with_target("NegativeBinomialTotalsHurdle", "totals_only", "NHL", "three_way") is False
    assert _is_archetype_compatible_with_target("BivariateCopulaScoreLattice", "joint_lattice", "EPL", "three_way") is True

    db_file = tmp_path / "shadow_incubator.sqlite3"
    agent = AIArchetypeDeveloperAgent(db_path=db_file)
    neg_brier_code = """
from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution

class OverconfidentNegativeBrierModel(BaseCandidateModel):
    def __init__(self, model_id='neg_brier_01', version='1.0', league='NBA', scope='quarter_3', family='totals'):
        super().__init__(model_id=model_id, version=version, league=league, scope=scope, family=family)

    def predict_distribution(self, game_context):
        return DiscreteDistribution.from_scores({(30, 29): 0.90, (24, 24): 0.10})
"""
    agent.distill_from_candidate(
        model_id="neg_brier_01",
        source_code=neg_brier_code.strip(),
        class_name="OverconfidentNegativeBrierModel",
        league="NBA",
        scope="quarter_3",
        family="totals",
        oos_roi=0.30,
        delta_brier=-0.025,
    )
    synth = CodexModelSynthesizer(data_dir=tmp_path)
    _, cls_name, _ = synth._generate_algorithmic_archetype("NBA", "quarter_3", "totals", "cand_neg_test")
    assert "OverconfidentNegativeBrierModel" not in cls_name


# ==============================================================================
# WORKSTREAM 4: Polymarket Tier 4 Eligibility & Exploration Segments Enumeration
# ==============================================================================

def test_ws4_polymarket_gate0a_no_sibling_poisoning_and_regraduation_chronology(tmp_path: Path):
    """Demoted three_way must not poison graduated moneyline; re-graduation overrides older demoted_markets rows."""
    inc = ShadowMarketIncubator(data_dir=tmp_path)
    inc_db = inc.db_path
    with sqlite3.connect(str(inc_db)) as conn:
        # 1. EPL|full_game|three_way is demoted, while EPL|full_game|moneyline is graduated
        conn.execute(
            """
            INSERT INTO demoted_markets
            (id, segment_key, league, scope, family, sub_family, demoted_at, rolling_roi, rolling_pnl, games, reason, stats)
            VALUES ('dm1', 'EPL|full_game|three_way', 'EPL', 'full_game', 'three_way', 'three_way',
                    '2026-11-30T10:00:00+00:00', -0.10, -5.0, 20, 'leak', '{}')
            """
        )
        conn.execute(
            """
            INSERT INTO graduated_markets
            (id, segment_key, league, scope, family, sub_family, graduated_at, sample_size, roi, delta_brier, max_drawdown, win_rate, stats)
            VALUES ('gm1', 'EPL|full_game|moneyline', 'EPL', 'full_game', 'moneyline', 'moneyline',
                    '2026-11-29T10:00:00+00:00', 30, 0.11, 0.02, 0.10, 0.58, '{}')
            """
        )
        # 2. NHL|full_game|totals has a stale demoted_markets row BEFORE re-graduation -> MUST BE ELIGIBLE
        conn.execute(
            """
            INSERT INTO demoted_markets
            (id, segment_key, league, scope, family, sub_family, demoted_at, rolling_roi, rolling_pnl, games, reason, stats)
            VALUES ('dm2', 'NHL|full_game|totals', 'NHL', 'full_game', 'totals', 'totals',
                    '2026-11-20T00:00:00+00:00', -0.08, -3.0, 15, 'old_leak', '{}')
            """
        )
        conn.execute(
            """
            INSERT INTO graduated_markets
            (id, segment_key, league, scope, family, sub_family, graduated_at, sample_size, roi, delta_brier, max_drawdown, win_rate, stats)
            VALUES ('gm2', 'NHL|full_game|totals', 'NHL', 'full_game', 'totals', 'totals',
                    '2026-11-28T00:00:00+00:00', 32, 0.09, 0.02, 0.12, 0.56, '{}')
            """
        )
        # 3. NBA|full_game|spreads was demoted AFTER graduation -> MUST REMAIN BLOCKED
        conn.execute(
            """
            INSERT INTO graduated_markets
            (id, segment_key, league, scope, family, sub_family, graduated_at, sample_size, roi, delta_brier, max_drawdown, win_rate, stats)
            VALUES ('gm3', 'NBA|full_game|spreads', 'NBA', 'full_game', 'spreads', 'spreads',
                    '2026-11-22T00:00:00+00:00', 28, 0.06, 0.015, 0.14, 0.55, '{}')
            """
        )
        conn.execute(
            """
            INSERT INTO demoted_markets
            (id, segment_key, league, scope, family, sub_family, demoted_at, rolling_roi, rolling_pnl, games, reason, stats)
            VALUES ('dm3', 'NBA|full_game|spreads', 'NBA', 'full_game', 'spreads', 'spreads',
                    '2026-11-30T01:33:00+00:00', -0.15, -8.0, 22, 'post_grad_leak', '{}')
            """
        )
        # 4. EPL|half_1|totals in exploration_segments -> MUST BE INCLUDED IN TIER 4 STATUS
        conn.execute(
            """
            INSERT INTO graduated_markets
            (id, segment_key, league, scope, family, sub_family, graduated_at, sample_size, roi, delta_brier, max_drawdown, win_rate, stats)
            VALUES ('gm4', 'EPL|half_1|totals', 'EPL', 'half_1', 'totals', 'totals',
                    '2026-11-29T00:00:00+00:00', 27, 0.12, 0.03, 0.09, 0.60, '{}')
            """
        )
        conn.commit()

    scoreboard = {
        "alpha_segments": [
            {"segment": "EPL|full_game|moneyline", "games": 12, "roi_pct": 14.0, "pnl": 8.40, "wins": 8, "losses": 4},
            {"segment": "NHL|full_game|totals", "games": 15, "roi_pct": 8.0, "pnl": 5.20, "wins": 9, "losses": 6},
            {"segment": "NBA|full_game|spreads", "games": 10, "roi_pct": 5.0, "pnl": 2.10, "wins": 6, "losses": 4},
        ],
        "exploration_segments": [
            {"segment": "EPL|half_1|totals", "games": 6, "wins": 7, "losses": 3, "roi_pct": 18.0, "pnl": 3.10, "units_pnl": 3.10},
        ],
        "underperforming_segments": [],
    }

    executor = PolymarketAutonomousExecutor(db_path=tmp_path / "engine.sqlite3", dry_run=True)

    def _mock_refresh():
        PolymarketAutonomousExecutor._cached_scoreboard = scoreboard
        return scoreboard

    with patch.object(executor, "_get_or_refresh_scoreboard", side_effect=_mock_refresh), patch(
        "betting_engine.decisions._get_graduated_segments",
        return_value={"EPL|full_game|moneyline", "NHL|full_game|totals", "EPL|half_1|totals"},
    ), patch(
        "betting_engine.decisions._get_demoted_segments",
        return_value={"EPL|full_game|three_way", "NBA|full_game|spreads"},
    ):
        assert executor.is_market_eligible("EPL", "full_game", "moneyline", require_tier_4=True)[0] is True
        assert executor.is_market_eligible("EPL", "full_game", "three_way", require_tier_4=True)[0] is False
        assert executor.is_market_eligible("NHL", "full_game", "totals", require_tier_4=True)[0] is True
        assert executor.is_market_eligible("NBA", "full_game", "spreads", require_tier_4=True)[0] is False
        assert executor.is_market_eligible("EPL", "half_1", "totals", require_tier_4=True)[0] is True

        status = executor.get_trader_status()
        t4_gov = status["tier_4_governance"]
        assert "EPL|half_1|totals" in t4_gov["eligible_alpha_segments"]
        assert "EPL|full_game|moneyline" in t4_gov["eligible_alpha_segments"]
        assert "NHL|full_game|totals" in t4_gov["eligible_alpha_segments"]
        assert "NBA|full_game|spreads" not in t4_gov["eligible_alpha_segments"]
        assert t4_gov["proven_markets_count"] == 3


# ==============================================================================
# WORKSTREAM 5: NBA half_2_ot / quarter_4_ot Settlement & segment_scores Preservation
# ==============================================================================

def test_ws5_incubator_deterministic_half_2_ot_and_quarter_4_ot_settlement(tmp_path: Path):
    """Final games with half_1 (or Q1-Q3) scores deterministically derive half_2_ot = full - half_1 (including OT)."""
    inc = ShadowMarketIncubator(data_dir=tmp_path)
    db_path = inc.db_path
    now = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)

    with sqlite3.connect(str(db_path)) as conn:
        # Wager 1: NBA half_2_ot totals Over 118.5 (OT game: Final 124-119 = 243; H1 was 58-60 = 118 -> H2+OT = 66-59 = 125 > 118.5 -> WON!)
        _insert_incubated_wager(
            conn,
            wager_id="wk_h2ot_1",
            game_id="NBA:401910061",
            league="NBA",
            scope="half_2_ot",
            family="american_derivatives",
            sub_family="totals",
            selection="Over 118.5",
            side="over",
            line=118.5,
            odds=1.92,
            model_prob=0.56,
            market_prob=0.52,
            ev=0.0752,
            captured_at=(now - timedelta(hours=4)).isoformat(),
        )
        # Wager 2: NBA quarter_4_ot spread Home -4.5 (Final 124-119; Q1+Q2+Q3 = 88-89 -> Q4+OT = 36-30, margin +6 > 4.5 -> WON!)
        _insert_incubated_wager(
            conn,
            wager_id="wk_q4ot_1",
            game_id="NBA:401910061",
            league="NBA",
            scope="quarter_4_ot",
            family="american_derivatives",
            sub_family="spreads",
            selection="Lakers (-4.5)",
            side="home",
            line=-4.5,
            odds=1.95,
            model_prob=0.55,
            market_prob=0.51,
            ev=0.0725,
            captured_at=(now - timedelta(hours=4)).isoformat(),
        )
        conn.commit()

    final_ot_game = _make_game(
        "NBA:401910061",
        "NBA",
        now - timedelta(hours=3),
        "Lakers",
        "Suns",
        state="final",
        home_score=124,
        away_score=119,
        context={
            "segment_scores": {
                "half_1": {"home": 58, "away": 60},
                "quarter_1": {"home": 28, "away": 31},
                "quarter_2": {"home": 30, "away": 29},
                "quarter_3": {"home": 30, "away": 29},
            }
        },
    )

    res = inc.settle_incubated_wagers([final_ot_game])
    settled_n = res.get("settled", res.get("settled_count", 0)) if isinstance(res, dict) else res
    assert settled_n == 2
    with sqlite3.connect(str(db_path)) as conn:
        r1 = conn.execute("SELECT status, result, pnl FROM incubated_wagers WHERE id = 'wk_h2ot_1'").fetchone()
        r2 = conn.execute("SELECT status, result, pnl FROM incubated_wagers WHERE id = 'wk_q4ot_1'").fetchone()
    assert r1 == ("settled", "won", pytest.approx(0.92, abs=1e-4))
    assert r2 == ("settled", "won", pytest.approx(0.95, abs=1e-4))


def test_ws5_providers_preserve_verified_segment_scores_and_incubator_backfills_espn_summary(tmp_path: Path):
    """Schedule refreshes must never overwrite populated segment_scores with {}, and missing linescores backfill from ESPN."""
    now = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
    prev_game = _make_game(
        "NBA:401910062",
        "NBA",
        now - timedelta(hours=3),
        "Knicks",
        "Bulls",
        state="final",
        home_score=110,
        away_score=102,
        context={"segment_scores": {"half_1": {"home": 54, "away": 50}}, "result_source": "espn_scoreboard"},
    )
    refreshed_empty = _make_game(
        "NBA:401910062",
        "NBA",
        now - timedelta(hours=3),
        "Knicks",
        "Bulls",
        state="final",
        home_score=110,
        away_score=102,
        context={"segment_scores": {}},
    )
    merged = _preserve_verified_context(prev_game, refreshed_empty)
    assert merged.context["segment_scores"] == {"half_1": {"home": 54, "away": 50}}

    # Also verify ESPN summary backfill when segment_scores is completely missing on a final game
    inc = ShadowMarketIncubator(data_dir=tmp_path)
    db_path = inc.db_path
    with sqlite3.connect(str(db_path)) as conn:
        _insert_incubated_wager(
            conn,
            wager_id="wk_bf_1",
            game_id="NBA:401910064",
            league="NBA",
            scope="half_2_ot",
            family="american_derivatives",
            sub_family="moneyline",
            selection="Warriors",
            side="away",
            line=None,
            odds=2.05,
            model_prob=0.53,
            market_prob=0.49,
            ev=0.0865,
            captured_at=(now - timedelta(hours=6)).isoformat(),
        )
        conn.commit()

    bare_final_game = _make_game(
        "NBA:401910064",
        "NBA",
        now - timedelta(hours=5),
        "Nuggets",
        "Warriors",
        state="final",
        home_score=108,
        away_score=112,
        context={"official_result": {"archive": "espn_summary_401910064.json"}},
    )
    fake_espn_summary = {
        "header": {
            "competitions": [
                {
                    "status": {"type": {"completed": True, "state": "post"}},
                    "competitors": [
                        {
                            "homeAway": "home",
                            "score": "108",
                            "linescores": [
                                {"displayValue": "30"},
                                {"displayValue": "28"},
                                {"displayValue": "25"},
                                {"displayValue": "25"},
                            ],
                        },
                        {
                            "homeAway": "away",
                            "score": "112",
                            "linescores": [
                                {"displayValue": "24"},
                                {"displayValue": "26"},
                                {"displayValue": "31"},
                                {"displayValue": "31"},
                            ],
                        },
                    ],
                }
            ]
        }
    }
    (tmp_path / "espn_summary_401910064.json").write_text(json.dumps(fake_espn_summary), encoding="utf-8")
    res_bf = inc.settle_incubated_wagers([bare_final_game])
    settled_bf = res_bf.get("settled", res_bf.get("settled_count", 0)) if isinstance(res_bf, dict) else res_bf
    # H1: Home 58, Away 50 -> H2+OT: Home 50, Away 62 -> Away won!
    assert settled_bf == 1
    with sqlite3.connect(str(db_path)) as conn:
        row_bf = conn.execute("SELECT status, result, pnl FROM incubated_wagers WHERE id = 'wk_bf_1'").fetchone()
    assert row_bf == ("settled", "won", pytest.approx(1.05, abs=1e-4))


# ==============================================================================
# WORKSTREAM 6: Autonomous Supervisors (NameError, Distinct Model Count, 2h Cooldown)
# ==============================================================================

def test_ws6_supreme_governor_audit_runs_without_now_nameerror(tmp_path: Path):
    """SupremeAutonomousGovernor.audit_and_repair_alpha_leaks() must execute cleanly without NameError on 'now'."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    eng_db = data_dir / "engine.sqlite3"
    ShadowMarketIncubator(data_dir=data_dir)
    now_iso = utcnow().isoformat()
    with sqlite3.connect(str(eng_db)) as conn:
        conn.execute(
            """
            CREATE TABLE system_decisions (
                id TEXT PRIMARY KEY,
                payload TEXT,
                status TEXT,
                pnl REAL,
                issued_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE learning_jobs (
                job_id TEXT PRIMARY KEY,
                job_type TEXT,
                league TEXT,
                status TEXT,
                details_json TEXT,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )
        for i in range(6):
            payload = json.dumps({"league": "NHL", "market": "Total", "stake": 1.0})
            conn.execute(
                "INSERT INTO system_decisions VALUES (?, ?, 'lost', -1.0, ?)",
                (f"sd_{i}", payload, now_iso),
            )
        conn.commit()

    gov = SupremeAutonomousGovernor(root=tmp_path)
    leaks_audited, leaks_repaired = gov.audit_and_repair_alpha_leaks()
    assert isinstance(leaks_audited, int)
    assert isinstance(leaks_repaired, int)


def test_ws6_funnel_supervisor_counts_distinct_games_bound_strictly_to_incubated_model_id(tmp_path: Path):
    """FunnelProportionalitySupervisor must count DISTINCT game_id for dm.incubated_model_id only (no baseline inflation)."""
    inc = ShadowMarketIncubator(data_dir=tmp_path)
    inc_db = inc.db_path
    eng_db = tmp_path / "engine.sqlite3"
    with sqlite3.connect(str(eng_db)) as conn:
        conn.execute("CREATE TABLE learning_jobs (job_id TEXT PRIMARY KEY, status TEXT, job_type TEXT, league TEXT, details_json TEXT, created_at TEXT)")
        conn.commit()

    admitted_iso = "2026-11-28T00:00:00+00:00"
    settled_iso = "2026-11-29T00:00:00+00:00"
    with sqlite3.connect(str(inc_db)) as conn:
        conn.execute(
            """
            INSERT INTO demoted_markets
            (id, segment_key, league, scope, family, sub_family, demoted_at, rolling_roi, rolling_pnl,
             games, reason, stats, incubated_model_id, model_archetype, incubation_phase, admitted_to_incubator_at)
            VALUES ('dm_mlb_1', 'MLB|full_game|totals', 'MLB', 'full_game', 'totals', 'totals',
                    ?, -0.09, -4.0, 20, 'leak', '{}', 'cand_mlb_only', 'MLBTestModel', 'incubating_with_new_model', ?)
            """,
            (admitted_iso, admitted_iso),
        )
        # 35 'baseline' settled wagers on distinct games -> must NOT be counted toward cand_mlb_only!
        for idx in range(35):
            _insert_incubated_wager(
                conn,
                wager_id=f"wk_base_{idx}",
                game_id=f"MLB:base_{idx}",
                league="MLB",
                scope="full_game",
                family="totals",
                sub_family="totals",
                selection="Over 8.5",
                side="over",
                line=8.5,
                odds=1.95,
                model_prob=0.55,
                market_prob=0.51,
                ev=0.0725,
                captured_at=settled_iso,
                status="settled",
                settled_at=settled_iso,
                result="won",
                pnl=0.95,
                model_id="baseline",
            )
        # 3 settled wagers for cand_mlb_only across ONLY 2 distinct games (MLB:cand_g1 has 2 wagers, MLB:cand_g2 has 1)
        for wk, gid in (("wk_c1", "MLB:cand_g1"), ("wk_c2", "MLB:cand_g1"), ("wk_c3", "MLB:cand_g2")):
            _insert_incubated_wager(
                conn,
                wager_id=wk,
                game_id=gid,
                league="MLB",
                scope="full_game",
                family="totals",
                sub_family="totals",
                selection="Over 8.5",
                side="over",
                line=8.5,
                odds=1.95,
                model_prob=0.55,
                market_prob=0.51,
                ev=0.0725,
                captured_at=settled_iso,
                status="settled",
                settled_at=settled_iso,
                result="won",
                pnl=0.95,
                model_id="cand_mlb_only",
            )
        conn.commit()

    sup = FunnelProportionalitySupervisor(data_dir=tmp_path)
    report = sup.audit_and_heal(read_only=True).to_dict()
    t2_metrics = report["funnel_stages"]["tier2_incubator"]
    assert t2_metrics["mature_graduation_candidates"] == 0, f"Baseline wagers leaked into mature_graduation_candidates: {t2_metrics}"


def test_ws6_deterministic_synthesis_enforces_2h_cooldown_after_repeated_failures(tmp_path: Path):
    """2+ failed deterministic fallback syntheses within 2 hours trigger a 7200s segment cooldown."""
    inc_db = tmp_path / "shadow_incubator.sqlite3"
    synth = CodexModelSynthesizer(data_dir=tmp_path, db_path=inc_db)
    synth._enforce_deterministic_cooldown = True
    now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)

    with sqlite3.connect(str(inc_db)) as conn:
        for idx, mins_ago in enumerate((15, 45)):
            ts = (now - timedelta(minutes=mins_ago)).isoformat()
            conn.execute(
                """
                INSERT INTO ai_synthesis_feedback_loop
                (id, segment_key, league, scope, family, model_id, class_name, generator_provider,
                 source_file_path, crucible_passed, created_at, updated_at)
                VALUES (?, 'NHL|period_2|totals', 'NHL', 'period_2', 'totals', ?, 'FallbackCls',
                        'algorithmic_fallback', '', 0, ?, ?)
                """,
                (f"det_fail_{idx}", f"det_m_{idx}", ts, ts),
            )
        conn.commit()

    on_cd, count = synth._check_segment_deterministic_cooldown("NHL|period_2|totals", now=now)
    assert on_cd is True
    assert count == 2

    # 2h + 5m later -> cooldown expires automatically
    after_cd, count_after = synth._check_segment_deterministic_cooldown(
        "NHL|period_2|totals", now=now + timedelta(hours=2, minutes=5)
    )
    assert after_cd is False
    assert count_after == 0


# ==============================================================================
# WORKSTREAM 7: High-Odds Admission, R38 GET Read-Purity & Passive WAL Checkpoint
# ==============================================================================

def test_ws7_incubator_admits_high_odds_positive_ev_underdog_above_15(tmp_path: Path):
    """Commandment 3 (Anti-Constant Mandate): positive-EV contracts with odds >= 15.0 must NOT be dropped."""
    inc = ShadowMarketIncubator(data_dir=tmp_path)
    db_path = inc.db_path
    now = utcnow()
    game = _make_game("NBA:longshot_1", "NBA", now + timedelta(hours=12), "Celtics", "Wizards")

    forecast = SimpleNamespace(
        home_win=0.92,
        draw=0.0,
        away_win=0.08,
        home_probability=0.92,
        draw_probability=0.0,
        away_probability=0.08,
        home_points=120.0,
        away_points=104.0,
        margin=16.0,
        total=224.0,
        features={},
        market_probability=lambda kind, side, line=None: (0.92 if side == "home" else 0.08, 0.0),
    )
    raw_markets = [
        {
            "id": "m_win_long",
            "name": "Winner",
            "status": "active",
            "outcomes": [
                {"id": "o_h", "name": "Celtics", "odds": 1.04, "active": True},
                {"id": "o_a", "name": "Wizards", "odds": 19.50, "active": True},
            ],
        }
    ]
    wagers = inc.incubate_fixture_gap_markets(
        raw_markets=raw_markets,
        game=game,
        league="NBA",
        forecast=forecast,
    )
    assert len(wagers) >= 1
    with sqlite3.connect(str(db_path)) as conn:
        row = conn.execute(
            "SELECT odds, model_prob, ev FROM incubated_wagers WHERE game_id = 'NBA:longshot_1' AND odds > 15.0"
        ).fetchone()
    assert row is not None, "Odds 19.50 positive-EV underdog must be admitted into incubated_wagers"
    assert row[0] == pytest.approx(19.50)
    assert row[2] > 0.40


def test_ws7_r38_get_endpoints_do_not_enqueue_jobs_or_write_status_files(tmp_path: Path):
    """R38 GET read-purity: read-only status calls must insert 0 learning_jobs and create 0 status files."""
    eng_db = tmp_path / "engine.sqlite3"
    ShadowMarketIncubator(data_dir=tmp_path)
    with sqlite3.connect(str(eng_db)) as conn:
        conn.execute(
            """
            CREATE TABLE learning_jobs (
                job_id TEXT PRIMARY KEY,
                job_type TEXT,
                league TEXT,
                status TEXT,
                details_json TEXT,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE system_decisions (
                id TEXT PRIMARY KEY,
                payload TEXT,
                status TEXT,
                pnl REAL,
                issued_at TEXT
            )
            """
        )
        conn.commit()

    # 1. PolymarketRDPrioritizer read-only call
    prio = PolymarketRDPrioritizer(db_path=eng_db, cache_dir=tmp_path / "poly_cache")
    with patch.object(prio.service, "get_open_events", return_value=[]), patch(
        "betting_engine.polymarket_rd_prioritizer.DATA", tmp_path
    ):
        PolymarketRDPrioritizer._cached_report = None
        prio_res = prio.scan_and_prioritize_gaps(force_refresh=True, enqueue_jobs=False, persist_cache=False)
    assert prio_res.get("jobs_enqueued_count", prio_res.get("enqueued_r_and_d_jobs", 0)) == 0
    assert not (tmp_path / "cache" / "polymarket_rd_priorities.json").exists()

    # 2. SystemResourceGovernor read-only call
    with patch("betting_engine.system_resource_governor.RESOURCE_STATUS_PATH", tmp_path / "resource_governor_status.json"):
        rg_res = update_governor_status_file(persist=False)
    assert "safe_worker_limit" in rg_res
    assert not (tmp_path / "resource_governor_status.json").exists()

    # 3. FunnelProportionalitySupervisor & SupremeAutonomousGovernor read-only calls
    sup = FunnelProportionalitySupervisor(data_dir=tmp_path)
    sup.audit_and_heal(read_only=True)
    assert not (tmp_path / "funnel_proportionality_status.json").exists()

    fake_gov_status_path = tmp_path / "supreme_autonomous_status.json"
    with patch("betting_engine.supreme_autonomous_governor.STATUS_PATH", fake_gov_status_path):
        gov_res = get_supreme_governor_status(read_only=True)
    assert isinstance(gov_res, dict)
    assert not fake_gov_status_path.exists()

    with sqlite3.connect(str(eng_db)) as conn:
        job_count = conn.execute("SELECT COUNT(*) FROM learning_jobs").fetchone()[0]
    assert job_count == 0


def test_ws7_passive_wal_checkpoint_preserves_100_percent_of_ledger_rows(tmp_path: Path):
    """Non-destructive PRAGMA wal_checkpoint(PASSIVE) flushes WAL frames with zero row loss."""
    inc = ShadowMarketIncubator(data_dir=tmp_path)
    inc_db = inc.db_path
    now_iso = utcnow().isoformat()
    with sqlite3.connect(str(inc_db)) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        for idx in range(10):
            _insert_incubated_wager(
                conn,
                wager_id=f"wal_wk_{idx}",
                game_id=f"NBA:wal_{idx}",
                league="NBA",
                scope="full_game",
                family="moneyline",
                sub_family="moneyline",
                selection="Home",
                side="home",
                line=None,
                odds=1.90,
                model_prob=0.56,
                market_prob=0.52,
                ev=0.064,
                captured_at=now_iso,
            )
        conn.commit()

    inc._passive_wal_checkpoint()
    with sqlite3.connect(str(inc_db)) as conn:
        remaining = conn.execute("SELECT COUNT(*) FROM incubated_wagers").fetchone()[0]
    assert remaining == 10


def test_ws2_european_club_identity_aliases_and_stake_dict_category_normalization():
    """All live Stake-vs-ESPN La Liga, Bundesliga, and Serie A club names match without same-city rival collisions."""
    from betting_engine.stake_api import tournaments
    from betting_engine.team_identity import exact_team_name_match

    live_stake_to_espn_pairs = [
        # La Liga
        ("Athletic Bilbao", "Athletic Club"),
        ("Deportivo Alaves", "Alavés"),
        ("Deportivo La Coruna", "Deportivo"),
        ("Real Sociedad San Sebastian", "Real Sociedad"),
        ("Villareal", "Villarreal"),
        ("Atletico Madrid", "Atlético Madrid"),
        ("Malaga", "Málaga"),
        # Bundesliga
        ("Augsburg", "FC Augsburg"),
        ("Elversberg", "SV Elversberg"),
        ("Freiburg", "SC Freiburg"),
        ("Hamburger SV", "Hamburg SV"),
        ("Hoffenheim", "TSG Hoffenheim"),
        ("Koln", "FC Cologne"),
        ("1. FC Köln", "FC Cologne"),
        ("Paderborn", "SC Paderborn 07"),
        ("Union Berlin", "1. FC Union Berlin"),
        ("FC Bayern München", "Bayern Munich"),
        # Serie A
        ("Inter", "Internazionale"),
        ("Inter Milan", "Internazionale"),
        ("Venezia FC", "Venezia"),
        ("Roma", "AS Roma"),
        ("SSC Napoli", "Napoli"),
    ]
    for stake_name, espn_name in live_stake_to_espn_pairs:
        assert exact_team_name_match(stake_name, espn_name), f"Failed club identity match: {stake_name!r} vs {espn_name!r}"

    # Rival same-city clubs MUST NEVER collide
    rival_pairs = [
        ("Real Madrid", "Atlético Madrid"),
        ("AC Milan", "Inter"),
        ("AC Milan", "Internazionale"),
        ("AS Roma", "Lazio"),
        ("Barcelona", "Espanyol"),
        ("Real Betis", "Sevilla"),
        ("1. FC Union Berlin", "Hertha Berlin"),
        ("Hamburg SV", "St. Pauli"),
        ("Juventus", "Torino"),
    ]
    for left, right in rival_pairs:
        assert not exact_team_name_match(left, right), f"Rival clubs collided: {left!r} vs {right!r}"

    # Dict category normalization in stake_api.tournaments()
    class _DictCategoryFetcher:
        def json(self, url, ttl):
            if "/soccer/" in url and url.endswith("/tournaments"):
                return {
                    "tournaments": [
                        {"slug": "la-liga", "name": "LaLiga", "enabled": True, "category": {"slug": "spain", "name": "Spain"}}
                    ]
                }, {"url": url, "fetched_at": utcnow().isoformat(), "sha256": "b" * 64}
            if url.endswith("/categories"):
                return {"categories": [{"slug": "usa", "enabled": True}]}, {"url": url, "fetched_at": utcnow().isoformat(), "sha256": "c" * 64}
            return {"tournaments": []}, {"url": url, "fetched_at": utcnow().isoformat(), "sha256": "d" * 64}

    reg_map, _, _, _ = tournaments(_DictCategoryFetcher())
    assert len(reg_map["LALIGA"]) == 1
    assert reg_map["LALIGA"][0]["category"] == "spain"
    assert reg_map["LALIGA"][0]["league_path"] == "soccer/spain/la-liga"


def test_ws3_bridge_trainer_and_incubator_block_negative_brier_and_isolate_sibling_candidate_crash(tmp_path: Path):
    """DemotedMarketIncubationBridge & HistoricalCandidateTrainer reject delta_brier <= 0, and sibling crashes never block bound Tier 2 models."""
    from betting_engine.demoted_market_bridge import DemotedMarketIncubationBridge
    from betting_engine.historical_trainer import HistoricalCandidateTrainer
    from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution

    inc = ShadowMarketIncubator(data_dir=tmp_path)
    inc_db = inc.db_path
    synth = CodexModelSynthesizer(data_dir=tmp_path, db_path=inc_db)
    now_iso = utcnow().isoformat()

    # 1. Insert a demoted market in Tier 1 research_training + a negative-Brier row in ai_synthesis_feedback_loop
    fake_mod_id = "test_neg_brier_bridge_probe"
    gen_dir = ROOT / "src" / "betting_engine" / "sandbox_models" / "generated"
    gen_file = gen_dir / f"{fake_mod_id}.py"
    try:
        gen_file.write_text(
            "from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution\n"
            "class NegBrierProbeModel(BaseCandidateModel):\n"
            "    def predict_distribution(self, game_context):\n"
            "        return DiscreteDistribution.from_scores({(2, 1): 0.6, (1, 1): 0.4})\n",
            encoding="utf-8",
        )
        with sqlite3.connect(str(inc_db)) as conn:
            conn.execute(
                """
                INSERT INTO demoted_markets
                (id, segment_key, league, scope, family, sub_family, demoted_at, rolling_roi, rolling_pnl,
                 games, reason, stats, incubation_phase)
                VALUES ('dm_neg_br', 'NHL|full_game|totals', 'NHL', 'full_game', 'totals', 'totals',
                        ?, -0.12, -4.0, 20, 'leak', '{}', 'research_training')
                """,
                (now_iso,),
            )
            conn.execute(
                """
                INSERT INTO ai_synthesis_feedback_loop
                (id, segment_key, league, scope, family, model_id, class_name, generator_provider,
                 source_file_path, oos_sample_size, oos_win_rate, oos_simulated_roi, oos_delta_brier,
                 oos_max_drawdown, crucible_passed, graduation_status, created_at, updated_at)
                VALUES ('fb_neg_1', 'NHL|full_game|totals', 'NHL', 'full_game', 'totals', ?, 'NegBrierProbeModel',
                        'codex', ?, 18, 0.61, 0.14, -0.004, 0.08, 1, 'incubating', ?, ?)
                """,
                (fake_mod_id, str(gen_file), now_iso, now_iso),
            )
            conn.commit()

        bridge = DemotedMarketIncubationBridge(data_dir=tmp_path, db_path=inc_db)
        adm_res = bridge.admit_unadmitted_candidates()
        assert adm_res["admitted_count"] == 0, "Negative delta_brier (-0.004) must NEVER be admitted into Tier 2!"
    finally:
        if gen_file.exists():
            gen_file.unlink()

    # 2. Verify HistoricalCandidateTrainer default min_delta_brier rejects negative Brier skill
    trainer = HistoricalCandidateTrainer(db_path=inc_db)
    assert trainer.train_and_screen_demoted_market.__defaults__[2] >= 0.0

    # 3. Sibling candidate exception isolation in ShadowMarketIncubator.incubate_fixture_gap_markets
    class CrashingSiblingModel(BaseCandidateModel):
        def __init__(self, model_id="cand_crash_01", version="1.0", league="NBA", scope="full_game", family="totals", metadata=None):
            super().__init__(model_id=model_id, version=version, league=league, scope=scope, family=family, metadata=metadata)

        def predict_distribution(self, game_context):
            if game_context.get("home_team") == "Lakers":
                raise RuntimeError("Simulated sibling candidate evaluation failure on live fixture")
            return DiscreteDistribution.from_scores({(112, 108): 0.6, (108, 112): 0.4})

    class HealthyBoundTotalsModel(BaseCandidateModel):
        def __init__(self, model_id="cand_healthy_02", version="1.0", league="NBA", scope="full_game", family="totals", metadata=None):
            super().__init__(model_id=model_id, version=version, league=league, scope=scope, family=family, metadata=metadata)

        def predict_distribution(self, game_context):
            return DiscreteDistribution.from_scores({(122, 118): 0.75, (104, 102): 0.25})

    te = inc._get_tournament_engine()
    assert te.register_candidate("NBA|full_game|totals", CrashingSiblingModel())[0]
    assert te.register_candidate("NBA|full_game|totals", HealthyBoundTotalsModel())[0]

    game = _make_game("NBA:sib_crash_1", "NBA", utcnow() + timedelta(hours=5), "Lakers", "Clippers")
    raw_mkts = [
        {
            "id": "m_tot_sib",
            "name": "Total",
            "specifiers": "total=225.5",
            "status": "active",
            "outcomes": [
                {"id": "o_ov", "name": "Over 225.5", "odds": 1.95, "active": True},
                {"id": "o_un", "name": "Under 225.5", "odds": 1.87, "active": True},
            ],
        }
    ]
    inc.incubate_fixture_gap_markets(raw_markets=raw_mkts, game=game, league="NBA", forecast=None)
    with sqlite3.connect(str(inc_db)) as conn:
        mids = [
            r[0]
            for r in conn.execute(
                "SELECT model_id FROM incubated_wagers WHERE game_id = 'NBA:sib_crash_1'"
            ).fetchall()
        ]
    assert "cand_healthy_02" in mids, f"Crashing sibling candidate aborted healthy Tier 2 candidate evaluation: {mids}"


def test_ws4_draw_no_bet_demotion_does_not_poison_moneyline_and_universe_tier3_overrides_stale_demoted_row(tmp_path: Path):
    """Demoted EPL draw_no_bet must NOT poison EPL moneyline, and active Universe Tier 3/4 overrides stale demoted_markets rows."""
    from betting_engine.shadow_market_incubator import get_demoted_segments

    inc = ShadowMarketIncubator(data_dir=tmp_path)
    inc_db = inc.db_path
    with sqlite3.connect(str(inc_db)) as conn:
        # Real production pathology: EPL|full_game|draw_no_bet demoted AFTER EPL|full_game|moneyline graduated
        conn.execute(
            """
            INSERT INTO graduated_markets
            (id, segment_key, league, scope, family, sub_family, graduated_at, sample_size, roi, delta_brier, max_drawdown, win_rate, stats)
            VALUES ('gm_epl_ml', 'EPL|full_game|moneyline', 'EPL', 'full_game', 'american_derivatives', 'moneyline',
                    '2026-11-10T20:44:41+00:00', 30, 0.12, 0.02, 0.10, 0.58, '{}')
            """
        )
        conn.execute(
            """
            INSERT INTO demoted_markets
            (id, segment_key, league, scope, family, sub_family, demoted_at, rolling_roi, rolling_pnl, games, reason, stats)
            VALUES ('dm_epl_dnb', 'EPL|full_game|draw_no_bet', 'EPL', 'full_game', 'draw_no_bet', 'draw_no_bet',
                    '2026-11-15T00:17:23+00:00', -0.10, -4.0, 15, 'dnb_leak', '{}')
            """
        )
        # Stale demoted_markets row with no graduated_markets row, but active Tier 3 in UnifiedMarketUniverse
        conn.execute(
            """
            INSERT INTO demoted_markets
            (id, segment_key, league, scope, family, sub_family, demoted_at, rolling_roi, rolling_pnl, games, reason, stats)
            VALUES ('dm_mls_stale', 'MLS|full_game|totals', 'MLS', 'full_game', 'totals', 'totals',
                    '2026-10-25T00:00:00+00:00', -0.05, -2.0, 12, 'ancient_wobble', '{}')
            """
        )
        # Re-graduated market in get_demoted_segments() check
        conn.execute(
            """
            INSERT INTO demoted_markets
            (id, segment_key, league, scope, family, sub_family, demoted_at, rolling_roi, rolling_pnl, games, reason, stats)
            VALUES ('dm_nhl_regrad', 'NHL|full_game|spreads', 'NHL', 'full_game', 'american_derivatives', 'spreads',
                    '2026-11-10T00:00:00+00:00', -0.08, -3.0, 15, 'old', '{}')
            """
        )
        conn.execute(
            """
            INSERT INTO graduated_markets
            (id, segment_key, league, scope, family, sub_family, graduated_at, sample_size, roi, delta_brier, max_drawdown, win_rate, stats)
            VALUES ('gm_nhl_regrad', 'NHL|full_game|spreads', 'NHL', 'full_game', 'american_derivatives', 'spreads',
                    '2026-11-28T00:00:00+00:00', 28, 0.09, 0.02, 0.11, 0.57, '{}')
            """
        )
        conn.commit()

    dem_segs_local = get_demoted_segments(tmp_path)
    assert "NHL|full_game|spreads" not in dem_segs_local
    assert "EPL|full_game|moneyline" not in dem_segs_local
    assert "EPL|full_game|draw_no_bet" in dem_segs_local

    scoreboard = {
        "alpha_segments": [
            {"segment": "EPL|full_game|moneyline", "games": 13, "roi_pct": 20.62, "pnl": 5.61, "wins": 7, "losses": 2, "rolling_roi_pct": 20.62, "rolling_units": 2.68, "rolling_pnl": 5.61, "rolling_games": 13},
            {"segment": "MLS|full_game|totals", "games": 14, "roi_pct": 12.0, "pnl": 4.80, "wins": 9, "losses": 5, "rolling_roi_pct": 12.0, "rolling_units": 2.40, "rolling_pnl": 4.80, "rolling_games": 14},
        ],
        "exploration_segments": [],
        "underperforming_segments": [],
    }
    fake_roster = {
        "EPL|full_game|moneyline": SimpleNamespace(tier=3, tier_name="PRODUCTION_GRADUATED", stake_cap=3.5),
        "MLS|full_game|totals": SimpleNamespace(tier=4, tier_name="LIVE_PROVEN_ALPHA", stake_cap=5.0),
    }

    executor = PolymarketAutonomousExecutor(db_path=tmp_path / "engine.sqlite3", dry_run=True)

    def _mock_refresh():
        PolymarketAutonomousExecutor._cached_scoreboard = scoreboard
        return scoreboard

    with patch.object(executor, "_get_or_refresh_scoreboard", side_effect=_mock_refresh), patch(
        "betting_engine.decisions._get_demoted_segments",
        return_value={"EPL|full_game|draw_no_bet"},
    ), patch(
        "betting_engine.decisions._get_graduated_segments",
        return_value={"EPL|full_game|moneyline", "MLS|full_game|totals"},
    ), patch(
        "betting_engine.unified_market_universe.UnifiedMarketUniverse.get_roster",
        return_value=fake_roster,
    ):
        ok_epl, rsn_epl, _ = executor.is_market_eligible("EPL", "full_game", "moneyline", require_tier_4=True)
        assert ok_epl is True, f"EPL|full_game|moneyline poisoned by draw_no_bet: {rsn_epl}"
        ok_mls, rsn_mls, _ = executor.is_market_eligible("MLS", "full_game", "totals", require_tier_4=True)
        assert ok_mls is True, f"MLS|full_game|totals blocked by stale demoted_markets row despite active Tier 4 Universe: {rsn_mls}"


def test_ws7_server_get_route_handlers_enforce_r38_read_purity(tmp_path: Path):
    """FastAPI GET route handlers in server.py must execute with zero DB job inserts and zero status JSON file writes."""
    import betting_engine.server as srv

    eng_db = tmp_path / "engine.sqlite3"
    ShadowMarketIncubator(data_dir=tmp_path)
    with sqlite3.connect(str(eng_db)) as conn:
        conn.execute(
            "CREATE TABLE bets (id INTEGER PRIMARY KEY, status TEXT, pnl REAL, stake REAL, payload TEXT, created_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE system_decisions (id TEXT PRIMARY KEY, payload TEXT, status TEXT, pnl REAL, issued_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE learning_jobs (job_id TEXT PRIMARY KEY, job_type TEXT, league TEXT, status TEXT, details_json TEXT, created_at TEXT, updated_at TEXT)"
        )
        conn.commit()

    with patch("betting_engine.providers.DATA", tmp_path), patch(
        "betting_engine.polymarket_rd_prioritizer.DATA", tmp_path
    ), patch(
        "betting_engine.autonomous_roi_governor.DATA", tmp_path
    ), patch(
        "betting_engine.autonomous_roi_governor.STATUS_PATH", tmp_path / "roi_governor_status.json"
    ), patch(
        "betting_engine.system_resource_governor.RESOURCE_STATUS_PATH", tmp_path / "resource_governor_status.json"
    ), patch(
        "betting_engine.supreme_autonomous_governor.STATUS_PATH", tmp_path / "supreme_autonomous_status.json"
    ), patch(
        "betting_engine.supreme_system_auditor.load_supreme_system_audit", return_value=None
    ), patch(
        "betting_engine.executive_inquisitor.load_executive_inquisitor_status", return_value=None
    ), patch(
        "betting_engine.superintelligent_profit_engine.load_superintelligent_profit_status", return_value=None
    ), patch(
        "betting_engine.polymarket_rd_prioritizer.PolymarketService.get_open_events", return_value=[]
    ):
        PolymarketRDPrioritizer._cached_report = None
        assert isinstance(srv.funnel_supervision_status(), dict)
        assert isinstance(srv.roi_governor_status(), dict)
        assert isinstance(srv.resource_governor_status(), dict)
        assert isinstance(srv.supreme_governor_status(), dict)
        assert isinstance(srv.supreme_system_audit_status(), dict)
        assert isinstance(srv.executive_inquiry_status(), dict)
        assert isinstance(srv.profit_engine_status(), dict)
        assert isinstance(srv.data_integrity_status_route(), dict)
        rd_res = srv.polymarket_rd_priorities()
        assert isinstance(rd_res, dict)

    for forbidden_file in (
        "funnel_proportionality_status.json",
        "roi_governor_status.json",
        "resource_governor_status.json",
        "supreme_autonomous_status.json",
        "supreme_system_audit.json",
        "executive_inquisitor_status.json",
        "superintelligent_profit_status.json",
        "data_integrity_status.json",
    ):
        assert not (tmp_path / forbidden_file).exists(), f"GET route mutated disk file: {forbidden_file}"

    with sqlite3.connect(str(eng_db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM learning_jobs").fetchone()[0] == 0
