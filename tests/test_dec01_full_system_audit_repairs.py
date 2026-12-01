"""Rigorous non-tautological regression tests for the 2026-12-01 Full-System Audit repairs (Workstreams 1-7)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from unittest.mock import patch

import pytest

from betting_engine.ai_archetype_developer import AIArchetypeDeveloperAgent
from betting_engine.codex_model_synthesizer import (
    CodexModelSynthesizer,
    _is_archetype_compatible_with_target,
)
from betting_engine.contracts import EXTENDED_LEAGUE_SET, EXTENDED_SOCCER_LEAGUES
from betting_engine.domain import Game, Outcome, Quote
from betting_engine.funnel_proportionality_supervisor import FunnelProportionalitySupervisor
from betting_engine.markets import StakeSportsbook
from betting_engine.models import SoccerModel, TennisLeagueModel, build_league_model
from betting_engine.native_test_protocol import PINNED, ROOT
from betting_engine.polymarket_executor import PolymarketAutonomousExecutor
from betting_engine.polymarket_rd_prioritizer import PolymarketRDPrioritizer
from betting_engine.providers import SportsData, _preserve_verified_context
from betting_engine.shadow_market_incubator import ShadowMarketIncubator
from betting_engine.stake_api import SPORTS, TOURNAMENTS, soccer_league
from betting_engine.supreme_autonomous_governor import (
    SupremeAutonomousGovernor,
    get_supreme_governor_status,
)
from betting_engine.system_resource_governor import SystemResourceGovernor
from betting_engine.tournament_engine import TournamentEngine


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

    # Valid top-division men's tournaments
    assert soccer_league("soccer", {"slug": "la-liga", "name": "LaLiga", "category": {"slug": "spain"}}) == "LALIGA"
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
    now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
    sd = SportsData()

    # Verify ESPN scoreboard parsing for esp.1 / ger.1 / ita.1
    sample_scoreboard = {
        "events": [
            {
                "id": "701001",
                "date": "2026-12-02T20:00Z",
                "competitions": [
                    {
                        "venue": {"fullName": "Santiago Bernabeu"},
                        "status": {"type": {"state": "pre", "completed": False}},
                        "competitors": [
                            {
                                "homeAway": "home",
                                "score": "0",
                                "team": {"abbreviation": "RMA", "displayName": "Real Madrid"},
                                "records": [{"summary": "10-2-1"}],
                            },
                            {
                                "homeAway": "away",
                                "score": "0",
                                "team": {"abbreviation": "BAR", "displayName": "Barcelona"},
                                "records": [{"summary": "11-1-2"}],
                            },
                        ],
                    }
                ],
            }
        ]
    }
    with patch("betting_engine.providers.get_json", return_value=sample_scoreboard):
        games_esp = sd.soccer_current(now, league="LALIGA", espn_slug="esp.1")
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
            Game(
                game_id=f"{lg}:h1",
                league=lg,
                starts_at=now - timedelta(days=10),
                home=home_t,
                away=away_t,
                status="final",
                home_score=2,
                away_score=1,
            ),
            Game(
                game_id=f"{lg}:h2",
                league=lg,
                starts_at=now - timedelta(days=5),
                home=away_t,
                away=home_t,
                status="final",
                home_score=1,
                away_score=1,
            ),
        ]
        model = build_league_model(lg, hist, as_of=now)
        assert isinstance(model, SoccerModel)
        upcoming = Game(
            game_id=f"{lg}:u1",
            league=lg,
            starts_at=now + timedelta(hours=24),
            home=home_t,
            away=away_t,
            status="scheduled",
        )
        p_h, p_d, p_a, meta = model.probabilities(upcoming)
        assert 0.02 < p_h < 0.95
        assert 0.05 < p_d < 0.60, f"{lg} must preserve realistic 3-way soccer draw probability, got {p_d}"
        assert 0.02 < p_a < 0.95
        assert abs((p_h + p_d + p_a) - 1.0) < 1e-6
        assert meta["expected_total"] > 1.5

    # Independent CHALLENGER TennisLeagueModel probability axioms (2-way, zero draw)
    tennis_hist = [
        Game(
            game_id="CHALLENGER:t1",
            league="CHALLENGER",
            starts_at=now - timedelta(days=4),
            home="Player Alpha",
            away="Player Beta",
            status="final",
            home_score=2,
            away_score=0,
            context={"surface": "hard"},
        )
    ]
    ch_model = build_league_model("CHALLENGER", tennis_hist, as_of=now)
    assert isinstance(ch_model, TennisLeagueModel)
    ch_game = Game(
        game_id="CHALLENGER:u1",
        league="CHALLENGER",
        starts_at=now + timedelta(hours=12),
        home="Player Alpha",
        away="Player Beta",
        status="scheduled",
        context={"surface": "hard", "best_of": 3},
    )
    p_h_t, p_d_t, p_a_t, _ = ch_model.probabilities(ch_game)
    assert p_d_t == 0.0
    assert 0.50 < p_h_t < 0.99  # Player Alpha won 2-0 recently -> favored over Beta
    assert abs((p_h_t + p_a_t) - 1.0) < 1e-6


def test_ws2_challenger_and_extended_soccer_enter_shadow_incubator_ungraduated():
    """Ungraduated CHALLENGER and LALIGA fixtures populate raw_fixture_markets ($0.00) without missing_league_model drops."""
    now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
    ch_game = Game(
        game_id="CHALLENGER:m1",
        league="CHALLENGER",
        starts_at=now + timedelta(hours=8),
        home="Challenger One",
        away="Challenger Two",
        status="scheduled",
    )
    la_game = Game(
        game_id="LALIGA:m1",
        league="LALIGA",
        starts_at=now + timedelta(hours=10),
        home="Real Madrid",
        away="Sevilla",
        status="scheduled",
    )
    models = {
        "CHALLENGER": build_league_model("CHALLENGER", [], as_of=now),
        "LALIGA": build_league_model("LALIGA", [], as_of=now),
    }

    fake_raw_fixtures = [
        (
            {
                "id": "fx-ch-1",
                "slug": "challenger-one-vs-challenger-two",
                "league": "CHALLENGER",
                "tournament_slug": "challenger-maia",
                "category_slug": "challenger",
                "starts_at": (now + timedelta(hours=8)).isoformat(),
                "home": "Challenger One",
                "away": "Challenger Two",
            },
            [
                Quote(
                    fixture_id="fx-ch-1",
                    market="Winner",
                    family="moneyline",
                    status="active",
                    outcomes=(
                        Outcome("o1", "Challenger One", 1.85),
                        Outcome("o2", "Challenger Two", 1.95),
                    ),
                )
            ],
        ),
        (
            {
                "id": "fx-la-1",
                "slug": "real-madrid-vs-sevilla",
                "league": "LALIGA",
                "tournament_slug": "la-liga",
                "category_slug": "spain",
                "starts_at": (now + timedelta(hours=10)).isoformat(),
                "home": "Real Madrid",
                "away": "Sevilla",
            },
            [
                Quote(
                    fixture_id="fx-la-1",
                    market="1x2",
                    family="three_way",
                    status="active",
                    outcomes=(
                        Outcome("o3", "Real Madrid", 1.55),
                        Outcome("o4", "Draw", 4.10),
                        Outcome("o5", "Sevilla", 5.80),
                    ),
                )
            ],
        ),
    ]

    sb = StakeSportsbook(client=object())
    with patch("betting_engine.markets.live_fixtures", return_value=(fake_raw_fixtures, {"ok": True})), patch(
        "betting_engine.decisions._get_graduated_segments", return_value=set()
    ), patch("betting_engine.decisions._get_demoted_segments", return_value=set()):
        funded_markets, status = sb.markets([ch_game, la_game], models, now)

    # Ungraduated new leagues must NOT enter funded_markets ($0.00 bankroll protection)
    assert funded_markets == []
    # Zero outcomes dropped as missing_league_model
    assert int((status.get("unmodeled_reasons") or {}).get("missing_league_model", 0)) == 0
    # Captured cleanly in raw_fixture_markets for Shadow Incubator $0.00 paper-trading
    raw_leagues = {m.game.league for m in sb.raw_fixture_markets}
    assert {"CHALLENGER", "LALIGA"}.issubset(raw_leagues)


# ==============================================================================
# WORKSTREAM 3: Tier 1 -> Tier 2 -> Tier 3 Lifecycle, Tagging, Brier Gate & Eviction SQL
# ==============================================================================

def test_ws3_tier2_lifecycle_never_falls_back_to_baseline_or_evicted_wagers(tmp_path: Path):
    """Tier 2 evaluation must strictly isolate incubated_model_id (zero baseline fallback) and persist eviction cleanly."""
    db_path = tmp_path / "shadow_incubator.sqlite3"
    inc = ShadowMarketIncubator(db_path=db_path)
    admitted_iso = "2026-11-25T00:00:00+00:00"
    after_admit_iso = "2026-11-26T12:00:00+00:00"

    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            INSERT INTO demoted_markets
            (segment_key, league, scope, family, demoted_at, reason, live_roi, live_bets,
             incubated_model_id, model_archetype, incubation_phase, admitted_to_incubator_at, last_evaluated_at)
            VALUES (?, 'NBA', 'full_game', 'totals', ?, 'negative_roi', -0.12, 20,
                    'cand_fresh_01', 'CustomFreshTotalsModel', 'incubating_with_new_model', ?, ?)
            """,
            ("NBA|full_game|totals", admitted_iso, admitted_iso, admitted_iso),
        )
        # Ensure ai_synthesis_feedback_loop exists with canonical oos_simulated_roi column (NOT oos_roi)
        AIArchetypeDeveloperAgent(db_path=db_path)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_synthesis_feedback_loop (
                id TEXT PRIMARY KEY,
                segment_key TEXT,
                league TEXT,
                scope TEXT,
                family TEXT,
                model_id TEXT,
                class_name TEXT,
                generator_provider TEXT,
                oos_sample_size INTEGER,
                oos_win_rate REAL,
                oos_simulated_roi REAL,
                oos_delta_brier REAL,
                crucible_passed INTEGER DEFAULT 0,
                current_tier INTEGER DEFAULT 1,
                graduation_status TEXT DEFAULT 'quarantine',
                failure_reason TEXT,
                learned_insight TEXT,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )

        # Insert 30 winning 'baseline' wagers and 30 winning 'old_evicted_99' wagers AFTER admitted_to_incubator_at
        for idx in range(30):
            for wrong_mid in ("baseline", "old_evicted_99"):
                conn.execute(
                    """
                    INSERT INTO incubated_wagers
                    (wager_key, game_id, league, market, family, scope, side, selection, line,
                     odds, model_prob, market_prob, ev, virtual_stake, status, result, virtual_pnl,
                     starts_at, created_at, settled_at, model_id, model_archetype)
                    VALUES (?, ?, 'NBA', 'NBA|full_game|totals', 'totals', 'full_game', 'over', 'Over 225.5', 225.5,
                            2.10, 0.56, 0.48, 0.176, 1.0, 'settled', 'won', 1.10,
                            ?, ?, ?, ?, 'LegacyArch')
                    """,
                    (
                        f"wk_{wrong_mid}_{idx}",
                        f"NBA:g_{wrong_mid}_{idx}",
                        after_admit_iso,
                        after_admit_iso,
                        after_admit_iso,
                        wrong_mid,
                    ),
                )
        conn.commit()

    # Step A: cand_fresh_01 has 0 wagers of its own -> MUST NOT fall back to 'baseline' or promote!
    res_zero = inc.evaluate_tier2_lifecycle()
    assert res_zero["promoted_count"] == 0
    assert res_zero["evicted_count"] == 0
    with sqlite3.connect(str(db_path)) as conn:
        grad_row = conn.execute("SELECT 1 FROM graduated_markets WHERE segment_key = 'NBA|full_game|totals'").fetchone()
        phase_row = conn.execute(
            "SELECT incubation_phase, incubated_model_id FROM demoted_markets WHERE segment_key = 'NBA|full_game|totals'"
        ).fetchone()
    assert grad_row is None
    assert phase_row == ("incubating_with_new_model", "cand_fresh_01")

    # Step B: Now insert 26 losing wagers specifically for cand_fresh_01 -> must evict AND insert feedback without SQLite error
    with sqlite3.connect(str(db_path)) as conn:
        for idx in range(26):
            conn.execute(
                """
                INSERT INTO incubated_wagers
                (wager_key, game_id, league, market, family, scope, side, selection, line,
                 odds, model_prob, market_prob, ev, virtual_stake, status, result, virtual_pnl,
                 starts_at, created_at, settled_at, model_id, model_archetype)
                VALUES (?, ?, 'NBA', 'NBA|full_game|totals', 'totals', 'full_game', 'over', 'Over 225.5', 225.5,
                        1.95, 0.58, 0.51, 0.131, 1.0, 'settled', 'lost', -1.0,
                        ?, ?, ?, 'cand_fresh_01', 'CustomFreshTotalsModel')
                """,
                (f"wk_fresh_{idx}", f"NBA:g_fresh_{idx}", after_admit_iso, after_admit_iso, after_admit_iso),
            )
        conn.commit()

    res_evict = inc.evaluate_tier2_lifecycle()
    assert res_evict["evicted_count"] == 1
    with sqlite3.connect(str(db_path)) as conn:
        fb = conn.execute(
            "SELECT model_id, graduation_status, oos_simulated_roi FROM ai_synthesis_feedback_loop WHERE model_id = 'cand_fresh_01'"
        ).fetchone()
    assert fb is not None, "Eviction feedback row must persist into ai_synthesis_feedback_loop without SQL column error"
    assert fb[0] == "cand_fresh_01"
    assert fb[1] == "evicted_tier2"
    assert fb[2] < -0.50


def test_ws3_shadow_incubator_stamps_bound_candidate_model_id_even_when_baseline_skips(tmp_path: Path):
    """Bound Tier 2 candidate models must evaluate upcoming fixtures and stamp model_id even if baseline EV < 0.035."""
    db_path = tmp_path / "shadow_incubator.sqlite3"
    inc = ShadowMarketIncubator(db_path=db_path)
    te = TournamentEngine(tmp_path, db_path=db_path)

    cand_code = """
from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution

class BoundSpreadCandidateModel(BaseCandidateModel):
    def __init__(self, model_id='cand_bound_01', version='1.0', league='NBA', scope='full_game', family='spreads'):
        super().__init__(model_id=model_id, version=version, league=league, scope=scope, family=family)

    def predict_distribution(self, game_context):
        return DiscreteDistribution.from_scores({(118, 104): 0.72, (106, 110): 0.28})
"""
    gen_dir = tmp_path / "generated"
    gen_dir.mkdir(parents=True, exist_ok=True)
    src_file = gen_dir / "cand_bound_01.py"
    src_file.write_text(cand_code.strip(), encoding="utf-8")

    now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            INSERT INTO demoted_markets
            (segment_key, league, scope, family, demoted_at, reason,
             incubated_model_id, model_archetype, incubation_phase, admitted_to_incubator_at)
            VALUES ('NBA|full_game|american_derivatives:spreads', 'NBA', 'full_game', 'american_derivatives:spreads',
                    ?, 'negative_roi', 'cand_bound_01', 'BoundSpreadCandidateModel', 'incubating_with_new_model', ?)
            """,
            (now.isoformat(), now.isoformat()),
        )
        conn.execute(
            """
            INSERT INTO ai_synthesis_feedback_loop
            (id, segment_key, league, scope, family, model_id, class_name, generator_provider,
             source_file_path, oos_sample_size, oos_win_rate, oos_simulated_roi, oos_delta_brier,
             oos_max_drawdown, crucible_passed, current_tier, graduation_status, created_at, updated_at)
            VALUES ('fb_bound_01', 'NBA|full_game|spreads', 'NBA', 'full_game', 'spreads',
                    'cand_bound_01', 'BoundSpreadCandidateModel', 'codex', ?, 30, 0.62, 0.14, 0.025,
                    0.08, 1, 2, 'incubating_tier2', ?, ?)
            """,
            (str(src_file), now.isoformat(), now.isoformat()),
        )
        conn.commit()

    game = Game(
        game_id="NBA:bound_test_1",
        league="NBA",
        starts_at=now + timedelta(hours=6),
        home="Boston Celtics",
        away="Miami Heat",
        status="scheduled",
    )
    # Baseline model gives Celtics -4.5 low probability (so baseline EV < 0.035 -> baseline skips)
    class _LowProbBaseline:
        def game_frame(self, g):
            return {"home_expected": 108.0, "away_expected": 108.0}

        def contract_probabilities(self, g, family, line=None, scope="full_game"):
            return {"home": 0.44, "away": 0.44}

    quote = Quote(
        fixture_id="fx-bound-1",
        market="Handicap",
        family="spreads",
        status="active",
        outcomes=(
            Outcome("o_h", "Boston Celtics -4.5", 1.95, line=-4.5),
            Outcome("o_a", "Miami Heat +4.5", 1.87, line=4.5),
        ),
    )

    inserted = inc.incubate_fixture_gap_markets(
        raw_fixtures=[({"league": "NBA"}, [quote])],
        matched_games={"fx-bound-1": game},
        models={"NBA": _LowProbBaseline()},
        live_candidate_keys=set(),
        tournament_engine=te,
    )
    assert inserted >= 1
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
    # Seed archetype with high ROI (+0.30) but NEGATIVE delta_brier (-0.025)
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
    inc_db = tmp_path / "shadow_incubator.sqlite3"
    ShadowMarketIncubator(db_path=inc_db)
    with sqlite3.connect(str(inc_db)) as conn:
        # 1. EPL|full_game|three_way is demoted, while EPL|full_game|moneyline is graduated
        conn.execute(
            """
            INSERT INTO demoted_markets (segment_key, league, scope, family, demoted_at, reason)
            VALUES ('EPL|full_game|three_way', 'EPL', 'full_game', 'three_way', '2026-11-30T10:00:00+00:00', 'leak')
            """
        )
        conn.execute(
            """
            INSERT INTO graduated_markets (segment_key, league, scope, family, graduated_at, sample_size, roi, win_rate, brier_score)
            VALUES ('EPL|full_game|moneyline', 'EPL', 'full_game', 'moneyline', '2026-11-29T10:00:00+00:00', 30, 0.11, 0.58, 0.21)
            """
        )
        # 2. NHL|full_game|totals has a stale demoted_markets row BEFORE re-graduation -> MUST BE ELIGIBLE
        conn.execute(
            """
            INSERT INTO demoted_markets (segment_key, league, scope, family, demoted_at, reason)
            VALUES ('NHL|full_game|totals', 'NHL', 'full_game', 'totals', '2026-11-20T00:00:00+00:00', 'old_leak')
            """
        )
        conn.execute(
            """
            INSERT INTO graduated_markets (segment_key, league, scope, family, graduated_at, sample_size, roi, win_rate, brier_score)
            VALUES ('NHL|full_game|totals', 'NHL', 'full_game', 'totals', '2026-11-28T00:00:00+00:00', 32, 0.09, 0.56, 0.22)
            """
        )
        # 3. NBA|full_game|spreads was demoted AFTER graduation -> MUST REMAIN BLOCKED
        conn.execute(
            """
            INSERT INTO graduated_markets (segment_key, league, scope, family, graduated_at, sample_size, roi, win_rate, brier_score)
            VALUES ('NBA|full_game|spreads', 'NBA', 'full_game', 'spreads', '2026-11-22T00:00:00+00:00', 28, 0.06, 0.55, 0.23)
            """
        )
        conn.execute(
            """
            INSERT INTO demoted_markets (segment_key, league, scope, family, demoted_at, reason)
            VALUES ('NBA|full_game|spreads', 'NBA', 'full_game', 'spreads', '2026-11-30T01:33:00+00:00', 'post_grad_leak')
            """
        )
        conn.commit()

    scoreboard = {
        "alpha_segments": [
            {"segment": "EPL|full_game|moneyline", "bets": 12, "roi": 0.14, "pnl": 8.40},
            {"segment": "NHL|full_game|totals", "bets": 15, "roi": 0.08, "pnl": 5.20},
            {"segment": "NBA|full_game|spreads", "bets": 10, "roi": 0.05, "pnl": 2.10},
        ],
        "exploration_segments": [
            {"segment": "EPL|half_1|totals", "bets": 4, "roi": 0.18, "pnl": 3.10},
        ],
        "tourniquet_segments": [],
    }
    with sqlite3.connect(str(inc_db)) as conn:
        conn.execute(
            """
            INSERT INTO graduated_markets (segment_key, league, scope, family, graduated_at, sample_size, roi, win_rate, brier_score)
            VALUES ('EPL|half_1|totals', 'EPL', 'half_1', 'totals', '2026-11-29T00:00:00+00:00', 27, 0.12, 0.60, 0.20)
            """
        )
        conn.commit()

    executor = PolymarketAutonomousExecutor(data_dir=tmp_path)
    with patch.object(executor, "_load_segment_scoreboard", return_value=scoreboard), patch(
        "betting_engine.decisions._get_graduated_segments",
        return_value={"EPL|full_game|moneyline", "NHL|full_game|totals", "EPL|half_1|totals"},
    ), patch(
        "betting_engine.decisions._get_demoted_segments",
        return_value={"EPL|full_game|three_way", "NBA|full_game|spreads"},
    ):
        assert executor.is_market_eligible("EPL", "full_game", "moneyline", require_tier_4=True) is True
        assert executor.is_market_eligible("EPL", "full_game", "three_way", require_tier_4=True) is False
        assert executor.is_market_eligible("NHL", "full_game", "totals", require_tier_4=True) is True
        assert executor.is_market_eligible("NBA", "full_game", "spreads", require_tier_4=True) is False
        assert executor.is_market_eligible("EPL", "half_1", "totals", require_tier_4=True) is True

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
    db_path = tmp_path / "shadow_incubator.sqlite3"
    inc = ShadowMarketIncubator(db_path=db_path)
    now = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)

    with sqlite3.connect(str(db_path)) as conn:
        # Wager 1: NBA half_2_ot totals Over 118.5 (Game goes to OT: Final 124-119 = 243; H1 was 58-60 = 118 -> H2+OT = 66-59 = 125 > 118.5 -> WON!)
        conn.execute(
            """
            INSERT INTO incubated_wagers
            (wager_key, game_id, league, market, family, scope, side, selection, line,
             odds, model_prob, market_prob, ev, virtual_stake, status, starts_at, created_at, model_id)
            VALUES ('wk_h2ot_1', 'NBA:401910061', 'NBA', 'NBA|half_2_ot|totals', 'totals', 'half_2_ot',
                    'over', 'Over 118.5', 118.5, 1.92, 0.56, 0.52, 0.0752, 1.0, 'open', ?, ?, 'baseline')
            """,
            ((now - timedelta(hours=3)).isoformat(), (now - timedelta(hours=4)).isoformat()),
        )
        # Wager 2: NBA quarter_4_ot spread Home -4.5 (Final 124-119; Q1+Q2+Q3 = 88-89 -> Q4+OT = 36-30, margin +6 > 4.5 -> WON!)
        conn.execute(
            """
            INSERT INTO incubated_wagers
            (wager_key, game_id, league, market, family, scope, side, selection, line,
             odds, model_prob, market_prob, ev, virtual_stake, status, starts_at, created_at, model_id)
            VALUES ('wk_q4ot_1', 'NBA:401910061', 'NBA', 'NBA|quarter_4_ot|spreads', 'spreads', 'quarter_4_ot',
                    'home', 'Home -4.5', -4.5, 1.95, 0.55, 0.51, 0.0725, 1.0, 'open', ?, ?, 'baseline')
            """,
            ((now - timedelta(hours=3)).isoformat(), (now - timedelta(hours=4)).isoformat()),
        )
        conn.commit()

    final_ot_game = Game(
        game_id="NBA:401910061",
        league="NBA",
        starts_at=now - timedelta(hours=3),
        home="Lakers",
        away="Suns",
        status="final",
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

    settled = inc.settle_incubated_wagers([final_ot_game])
    assert settled == 2
    with sqlite3.connect(str(db_path)) as conn:
        r1 = conn.execute("SELECT status, result, virtual_pnl FROM incubated_wagers WHERE wager_key = 'wk_h2ot_1'").fetchone()
        r2 = conn.execute("SELECT status, result, virtual_pnl FROM incubated_wagers WHERE wager_key = 'wk_q4ot_1'").fetchone()
    assert r1 == ("settled", "won", pytest.approx(0.92, abs=1e-4))
    assert r2 == ("settled", "won", pytest.approx(0.95, abs=1e-4))


def test_ws5_providers_preserve_verified_segment_scores_and_incubator_backfills_espn_summary(tmp_path: Path):
    """Schedule refreshes must never overwrite populated segment_scores with {}, and missing linescores backfill from ESPN."""
    now = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
    prev_game = Game(
        game_id="NBA:401910062",
        league="NBA",
        starts_at=now - timedelta(hours=3),
        home="Knicks",
        away="Bulls",
        status="final",
        home_score=110,
        away_score=102,
        context={"segment_scores": {"half_1": {"home": 54, "away": 50}}, "result_source": "espn_scoreboard"},
    )
    refreshed_empty = Game(
        game_id="NBA:401910062",
        league="NBA",
        starts_at=now - timedelta(hours=3),
        home="Knicks",
        away="Bulls",
        status="final",
        home_score=110,
        away_score=102,
        context={"segment_scores": {}},
    )
    merged = _preserve_verified_context([refreshed_empty], [prev_game])
    assert merged[0].context["segment_scores"] == {"half_1": {"home": 54, "away": 50}}

    # Also verify ESPN summary backfill when segment_scores is completely missing on a final game
    db_path = tmp_path / "shadow_incubator.sqlite3"
    inc = ShadowMarketIncubator(db_path=db_path)
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            INSERT INTO incubated_wagers
            (wager_key, game_id, league, market, family, scope, side, selection, line,
             odds, model_prob, market_prob, ev, virtual_stake, status, starts_at, created_at, model_id)
            VALUES ('wk_bf_1', 'NBA:401910064', 'NBA', 'NBA|half_2_ot|moneyline', 'moneyline', 'half_2_ot',
                    'away', 'Away', None, 2.05, 0.53, 0.49, 0.0865, 1.0, 'open', ?, ?, 'baseline')
            """,
            ((now - timedelta(hours=5)).isoformat(), (now - timedelta(hours=6)).isoformat()),
        )
        conn.commit()

    bare_final_game = Game(
        game_id="NBA:401910064",
        league="NBA",
        starts_at=now - timedelta(hours=5),
        home="Nuggets",
        away="Warriors",
        status="final",
        home_score=108,
        away_score=112,
        context={},
    )
    fake_espn_summary = {
        "header": {
            "competitions": [
                {
                    "status": {"type": {"completed": True}},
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
    with patch("betting_engine.espn_results._fetch_json", return_value=fake_espn_summary):
        settled_bf = inc.settle_incubated_wagers([bare_final_game])
    # H1: Home 58, Away 50 -> H2+OT: Home 50, Away 62 -> Away won!
    assert settled_bf == 1
    with sqlite3.connect(str(db_path)) as conn:
        row_bf = conn.execute("SELECT status, result, virtual_pnl FROM incubated_wagers WHERE wager_key = 'wk_bf_1'").fetchone()
    assert row_bf == ("settled", "won", pytest.approx(1.05, abs=1e-4))


# ==============================================================================
# WORKSTREAM 6: Autonomous Supervisors (NameError, Distinct Model Count, 2h Cooldown)
# ==============================================================================

def test_ws6_supreme_governor_audit_runs_without_now_nameerror(tmp_path: Path):
    """SupremeAutonomousGovernor.audit_and_repair_alpha_leaks() must execute cleanly without NameError on 'now'."""
    eng_db = tmp_path / "engine.sqlite3"
    inc_db = tmp_path / "shadow_incubator.sqlite3"
    ShadowMarketIncubator(db_path=inc_db)
    now_iso = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(str(eng_db)) as conn:
        conn.execute(
            """
            CREATE TABLE system_decisions (
                id TEXT PRIMARY KEY,
                league TEXT,
                market_scope TEXT,
                family TEXT,
                funded INTEGER,
                stake REAL,
                pnl REAL,
                result TEXT,
                created_at TEXT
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
            conn.execute(
                "INSERT INTO system_decisions VALUES (?, 'NHL', 'full_game', 'totals', 1, 1.0, -1.0, 'lost', ?)",
                (f"sd_{i}", now_iso),
            )
        conn.commit()

    gov = SupremeAutonomousGovernor(data_dir=tmp_path)
    res = gov.audit_and_repair_alpha_leaks()
    assert isinstance(res, dict)
    assert "negative_segments_detected" in res


def test_ws6_funnel_supervisor_counts_distinct_games_bound_strictly_to_incubated_model_id(tmp_path: Path):
    """FunnelProportionalitySupervisor must count DISTINCT game_id for dm.incubated_model_id only (no baseline inflation)."""
    inc_db = tmp_path / "shadow_incubator.sqlite3"
    eng_db = tmp_path / "engine.sqlite3"
    ShadowMarketIncubator(db_path=inc_db)
    with sqlite3.connect(str(eng_db)) as conn:
        conn.execute("CREATE TABLE learning_jobs (job_id TEXT PRIMARY KEY, status TEXT, job_type TEXT, league TEXT, details_json TEXT, created_at TEXT)")
        conn.commit()

    admitted_iso = "2026-11-28T00:00:00+00:00"
    settled_iso = "2026-11-29T00:00:00+00:00"
    with sqlite3.connect(str(inc_db)) as conn:
        conn.execute(
            """
            INSERT INTO demoted_markets
            (segment_key, league, scope, family, demoted_at, reason,
             incubated_model_id, model_archetype, incubation_phase, admitted_to_incubator_at)
            VALUES ('MLB|full_game|totals', 'MLB', 'full_game', 'totals', ?, 'leak',
                    'cand_mlb_only', 'MLBTestModel', 'incubating_with_new_model', ?)
            """,
            (admitted_iso, admitted_iso),
        )
        # 35 'baseline' settled wagers on distinct games -> must NOT be counted toward cand_mlb_only!
        for idx in range(35):
            conn.execute(
                """
                INSERT INTO incubated_wagers
                (wager_key, game_id, league, market, family, scope, side, selection, line,
                 odds, model_prob, market_prob, ev, virtual_stake, status, result, virtual_pnl,
                 starts_at, created_at, settled_at, model_id)
                VALUES (?, ?, 'MLB', 'MLB|full_game|totals', 'totals', 'full_game', 'over', 'Over 8.5', 8.5,
                        1.95, 0.55, 0.51, 0.0725, 1.0, 'settled', 'won', 0.95, ?, ?, ?, 'baseline')
                """,
                (f"wk_base_{idx}", f"MLB:base_{idx}", settled_iso, settled_iso, settled_iso),
            )
        # 3 settled wagers for cand_mlb_only across ONLY 2 distinct games (MLB:cand_g1 has 2 wagers, MLB:cand_g2 has 1)
        for wk, gid in (("wk_c1", "MLB:cand_g1"), ("wk_c2", "MLB:cand_g1"), ("wk_c3", "MLB:cand_g2")):
            conn.execute(
                """
                INSERT INTO incubated_wagers
                (wager_key, game_id, league, market, family, scope, side, selection, line,
                 odds, model_prob, market_prob, ev, virtual_stake, status, result, virtual_pnl,
                 starts_at, created_at, settled_at, model_id)
                VALUES (?, ?, 'MLB', 'MLB|full_game|totals', 'totals', 'full_game', 'over', 'Over 8.5', 8.5,
                        1.95, 0.55, 0.51, 0.0725, 1.0, 'settled', 'won', 0.95, ?, ?, ?, 'cand_mlb_only')
                """,
                (wk, gid, settled_iso, settled_iso, settled_iso),
            )
        conn.commit()

    sup = FunnelProportionalitySupervisor(data_dir=tmp_path)
    report = sup.audit_and_heal(read_only=True)
    t2_metrics = report["stages"]["stage_4_tier2_incubator"]
    assert t2_metrics["near_graduation_15_plus"] == 0, f"Baseline wagers leaked into near_graduation count: {t2_metrics}"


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
                 crucible_passed, created_at, updated_at)
                VALUES (?, 'NHL|period_2|totals', 'NHL', 'period_2', 'totals', ?, 'FallbackCls',
                        'algorithmic_fallback', 0, ?, ?)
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
    db_path = tmp_path / "shadow_incubator.sqlite3"
    inc = ShadowMarketIncubator(db_path=db_path)
    now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)

    game = Game(
        game_id="EPL:longshot_1",
        league="EPL",
        starts_at=now + timedelta(hours=12),
        home="Arsenal",
        away="Ipswich",
        status="scheduled",
    )

    class _UnderdogModel:
        def game_frame(self, g):
            return {"home_expected": 2.1, "away_expected": 0.7}

        def contract_probabilities(self, g, family, line=None, scope="full_game"):
            # True probability 8.0% at odds 19.50 -> EV = +56.0%
            return {"home": 0.74, "draw": 0.18, "away": 0.08}

    quote = Quote(
        fixture_id="fx-long-1",
        market="1x2",
        family="three_way",
        status="active",
        outcomes=(
            Outcome("o_h", "Arsenal", 1.22),
            Outcome("o_d", "Draw", 5.20),
            Outcome("o_a", "Ipswich", 19.50),
        ),
    )
    inserted = inc.incubate_fixture_gap_markets(
        raw_fixtures=[({"league": "EPL"}, [quote])],
        matched_games={"fx-long-1": game},
        models={"EPL": _UnderdogModel()},
        live_candidate_keys=set(),
    )
    assert inserted >= 1
    with sqlite3.connect(str(db_path)) as conn:
        row = conn.execute(
            "SELECT odds, model_prob, ev FROM incubated_wagers WHERE game_id = 'EPL:longshot_1' AND side = 'away'"
        ).fetchone()
    assert row is not None, "Odds 19.50 positive-EV underdog must be admitted into incubated_wagers"
    assert row[0] == pytest.approx(19.50)
    assert row[2] == pytest.approx(round(0.08 * 19.50 - 1.0, 4))


def test_ws7_r38_get_endpoints_do_not_enqueue_jobs_or_write_status_files(tmp_path: Path):
    """R38 GET read-purity: read-only status calls must insert 0 learning_jobs and create 0 status files."""
    eng_db = tmp_path / "engine.sqlite3"
    inc_db = tmp_path / "shadow_incubator.sqlite3"
    ShadowMarketIncubator(db_path=inc_db)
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
                league TEXT,
                market_scope TEXT,
                family TEXT,
                funded INTEGER,
                stake REAL,
                pnl REAL,
                result TEXT,
                created_at TEXT
            )
            """
        )
        conn.commit()

    # 1. PolymarketRDPrioritizer read-only call
    prio = PolymarketRDPrioritizer(data_dir=tmp_path)
    prio_res = prio.compute_priorities(enqueue_jobs=False, persist_cache=False)
    assert prio_res["enqueued_r_and_d_jobs"] == 0
    assert not (tmp_path / "polymarket_rd_priorities.json").exists()

    # 2. SystemResourceGovernor read-only call
    rg = SystemResourceGovernor(data_dir=tmp_path)
    rg_res = rg.evaluate_and_govern(persist=False)
    assert "mode" in rg_res
    assert not (tmp_path / "resource_governor_status.json").exists()

    # 3. FunnelProportionalitySupervisor & SupremeAutonomousGovernor read-only calls
    sup = FunnelProportionalitySupervisor(data_dir=tmp_path)
    sup.audit_and_heal(read_only=True)
    assert not (tmp_path / "funnel_supervision_status.json").exists()

    gov_res = get_supreme_governor_status(data_dir=tmp_path, read_only=True)
    assert "status" in gov_res
    assert not (tmp_path / "supreme_governor_status.json").exists()

    with sqlite3.connect(str(eng_db)) as conn:
        job_count = conn.execute("SELECT COUNT(*) FROM learning_jobs").fetchone()[0]
    assert job_count == 0


def test_ws7_passive_wal_checkpoint_preserves_100_percent_of_ledger_rows(tmp_path: Path):
    """Non-destructive PRAGMA wal_checkpoint(PASSIVE) flushes WAL frames with zero row loss."""
    inc_db = tmp_path / "shadow_incubator.sqlite3"
    inc = ShadowMarketIncubator(db_path=inc_db)
    now_iso = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(str(inc_db)) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        for idx in range(10):
            conn.execute(
                """
                INSERT INTO incubated_wagers
                (wager_key, game_id, league, market, family, scope, side, selection, line,
                 odds, model_prob, market_prob, ev, virtual_stake, status, starts_at, created_at, model_id)
                VALUES (?, ?, 'NBA', 'NBA|full_game|moneyline', 'moneyline', 'full_game', 'home', 'Home', None,
                        1.90, 0.56, 0.52, 0.064, 1.0, 'open', ?, ?, 'baseline')
                """,
                (f"wal_wk_{idx}", f"NBA:wal_{idx}", now_iso, now_iso),
            )
        conn.commit()

    inc._passive_wal_checkpoint()
    with sqlite3.connect(str(inc_db)) as conn:
        remaining = conn.execute("SELECT COUNT(*) FROM incubated_wagers").fetchone()[0]
    assert remaining == 10
