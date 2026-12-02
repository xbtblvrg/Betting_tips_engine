"""AI Archetype Developer Agent for Continuous Quantitative Evolution.

Harvests candidate models that successfully graduated through the Walk-Forward Crucible,
distills their structural innovations into generic parameterized archetypes, and registers
them in the active distilled archetype catalog. Transforms the algorithmic engine from
a static 5-template fallback into a self-enriching, adaptive smart synthesis engine.
"""
from __future__ import annotations

import ast
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import importlib.util
import json
import logging
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any, Dict, List, Optional, Tuple, Type

from .providers import DATA
from .sandbox_models.base import BaseCandidateModel, DiscreteDistribution

log = logging.getLogger(__name__)

DEFAULT_INCUBATOR_DB = DATA / "shadow_incubator.sqlite3"
DISTILLED_ARCHETYPES_DIR = Path("src/betting_engine/sandbox_models/archetypes/dynamically_distilled")
GENERATED_MODELS_DIR = Path("src/betting_engine/sandbox_models/generated")


@dataclass
class DistilledArchetypeRecord:
    archetype_id: str
    name: str
    base_class_name: str
    category: str
    compatible_leagues: List[str]
    compatible_families: List[str]
    source_template_code: str
    parameter_spec: Dict[str, Any]
    origin_model_id: str
    origin_provider: str
    historical_oos_roi: float
    historical_delta_brier: float
    times_instantiated: int = 0
    times_crucible_passed: int = 0
    is_active: bool = True
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class AIArchetypeDeveloperAgent:
    """Autonomous agent that harvests winning candidate models and expands the algorithmic engine."""

    _instance: Optional[AIArchetypeDeveloperAgent] = None

    def __init__(
        self,
        db_path: Path | str = DEFAULT_INCUBATOR_DB,
        archetypes_dir: Optional[Path | str] = None,
        generated_dir: Optional[Path | str] = None,
    ):
        p = Path(db_path) if isinstance(db_path, str) else db_path
        if p.is_dir():
            p = p / "shadow_incubator.sqlite3"
        self.db_path = p
        is_prod_db = (self.db_path.resolve() == Path(DEFAULT_INCUBATOR_DB).resolve())
        self.archetypes_dir = Path(archetypes_dir) if archetypes_dir is not None else (DISTILLED_ARCHETYPES_DIR if is_prod_db else (self.db_path.parent / "dynamically_distilled"))
        self.generated_dir = Path(generated_dir) if generated_dir is not None else (GENERATED_MODELS_DIR if is_prod_db else (self.db_path.parent / "generated"))
        self.archetypes_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_table_exists()

    @classmethod
    def get_instance(cls) -> AIArchetypeDeveloperAgent:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _ensure_table_exists(self) -> None:
        """Idempotently ensures distilled_archetype_catalog exists in SQLite."""
        if not self.db_path.parent.exists():
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(f"file:{self.db_path.resolve()}", uri=True, timeout=30.0)) as conn:
            with conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS distilled_archetype_catalog (
                        archetype_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        base_class_name TEXT NOT NULL,
                        category TEXT NOT NULL,
                        compatible_leagues TEXT NOT NULL,
                        compatible_families TEXT NOT NULL,
                        source_template_code TEXT NOT NULL,
                        parameter_spec TEXT NOT NULL,
                        origin_model_id TEXT NOT NULL,
                        origin_provider TEXT NOT NULL,
                        historical_oos_roi REAL NOT NULL,
                        historical_delta_brier REAL NOT NULL,
                        times_instantiated INTEGER DEFAULT 0,
                        times_crucible_passed INTEGER DEFAULT 0,
                        is_active INTEGER DEFAULT 1,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_distilled_archetypes_category ON distilled_archetype_catalog(category)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_distilled_archetypes_active ON distilled_archetype_catalog(is_active)")

    @staticmethod
    def categorize_model(class_name: str, code: str, league: str, family: str) -> Tuple[str, List[str], List[str]]:
        """Determines category, compatible leagues, and compatible families from code and domain mechanics."""
        combined = f"{class_name.lower()} {code.lower()}"
        lg_u = league.upper().strip()
        fam_l = family.lower().strip()

        # 1. Category
        if "possession" in combined and "lattice" in combined:
            category = "possession_lattice"
        elif "compound" in combined or "possess" in combined:
            category = "compound_possession"
        elif "weibull" in combined or "renewal" in combined or "hazard" in combined:
            category = "renewal_hazard"
        elif "markov" in combined or "tennis" in combined:
            category = "absorbing_markov"
        elif "dixon" in combined or "copula" in combined:
            category = "bivariate_tail"
        elif "hurdle" in combined or "negbin" in combined or "negative_binomial" in combined:
            category = "hurdle_overdispersion"
        elif "laplace" in combined or "skellam" in combined or "spread" in combined:
            category = "score_differential"
        else:
            category = "general_divergent"

        # 2. Compatible Leagues (Strict Sport-Domain Affinity; never match 'nfl' inside 'inflation')
        basketball = ["NBA", "WNBA", "NCAAM", "NCAAW", "EUROBASKET"]
        football = ["NFL", "NCAAF", "CFL"]
        hockey = ["NHL", "NCAA_ICE_HOCKEY", "KHL", "SHL"]
        soccer = ["MLS", "EPL", "UCL", "UEL", "EUROPA_LEAGUE", "LALIGA", "BUNDESLIGA", "SERIEA", "SERIE_A", "LIGUE_1"]
        tennis = ["ATP", "WTA", "CHALLENGER", "ITF"]
        baseball = ["MLB", "NCAA_BASEBALL", "NPB", "KBO"]

        if lg_u in basketball or "basketball" in lg_u:
            compatible_leagues = basketball
        elif lg_u in football or "football" in lg_u:
            compatible_leagues = football
        elif lg_u in hockey or "hockey" in lg_u:
            compatible_leagues = hockey
        elif lg_u in soccer or "soccer" in lg_u:
            compatible_leagues = soccer
        elif lg_u in tennis or "tennis" in lg_u:
            compatible_leagues = tennis
        elif lg_u in baseball or "baseball" in lg_u:
            compatible_leagues = baseball
        else:
            compatible_leagues = [lg_u]

        # 3. Compatible Families
        compatible_families = [fam_l]
        if any(t in fam_l for t in ("totals", "home_total", "away_total")):
            for extra in ("totals", "home_total", "away_total"):
                if extra not in compatible_families:
                    compatible_families.append(extra)
        elif any(t in fam_l for t in ("tennis_sets", "sets", "spreads", "moneyline", "three_way", "double_chance")):
            for extra in ("tennis_sets", "sets", "spreads", "moneyline", "three_way", "double_chance"):
                if extra not in compatible_families:
                    compatible_families.append(extra)
        # Only generalize across all score-lattice families when the model relies on BaseCandidateModel's
        # universal score-lattice evaluator rather than a custom single-market evaluate_market override.
        has_custom_eval = ("def evaluate_market" in code and "super().evaluate_market" not in code)
        if "scores" in code and not has_custom_eval:
            for extra in ("totals", "home_total", "away_total", "spreads", "moneyline", "three_way", "double_chance", "both_score", "asian_lines", "tennis_sets", "sets", "set_handicap"):
                if extra not in compatible_families:
                    compatible_families.append(extra)

        return category, compatible_leagues, compatible_families

    def distill_from_candidate(
        self,
        model_id: str,
        source_code: str,
        class_name: str,
        league: str,
        scope: str,
        family: str,
        oos_roi: float = 0.0,
        delta_brier: float = 0.0,
        provider: str = "codex",
    ) -> Optional[DistilledArchetypeRecord]:
        """Validates and distills a winning candidate model into a reusable parameterized archetype."""
        from .codex_model_synthesizer import check_ast_safety, instantiate_synthesized_class

        # 1. Safety check, Evo* template exclusion & reusable template normalization
        if str(class_name or '').startswith((
            "EvoResidualLatticeCrossover_",
            "EvoSharedShockCopulaCrossover_",
            "EvoShrinkageTailRegularized_",
        )) or provider == "evolutionary_crossover_engine":
            log.debug("[DISTILL] Skipping built-in Evo* crossover template %s (%s)", model_id, class_name)
            return None
        log.debug("[DISTILL] Starting candidate validation for %s (%s|%s|%s, oos_roi=%.2f%%)", model_id, league, scope, family, (oos_roi or 0.0) * 100.0)
        source_code = re.sub(
            r'raise\s+ValueError\([^\n]*supports[^\n]*only[^\n]*\)',
            'pass',
            source_code,
            flags=re.IGNORECASE,
        )
        is_safe, found_class, err = check_ast_safety(source_code)
        if not is_safe or not found_class:
            log.debug("[DISTILL] Rejected unsafe or malformed code for %s: %s", model_id, err)
            return None

        # 2. Runtime sanity instantiation test
        try:
            instance = instantiate_synthesized_class(
                source_code,
                found_class,
                model_id=f"distill_test_{model_id}",
                league=league,
                scope=scope,
                family=family,
            )
            # Evaluate with full segment context
            try:
                from .historical_trainer import get_default_segment_context
                sample_ctx = get_default_segment_context(league, scope)
            except Exception:
                sample_ctx = {"home_expected": 2.5, "away_expected": 2.0}
            dist = instance.predict_distribution(sample_ctx)
            has_valid_dist = (
                (isinstance(dist, DiscreteDistribution) or type(dist).__name__ == 'DiscreteDistribution')
                and (
                    (dist.p_home + dist.p_away + getattr(dist, 'p_draw', 0.0)) > 0.0
                    or (bool(dist.scores) and sum(dist.scores.values()) > 0.0)
                )
            )
            if not has_valid_dist:
                log.debug("[DISTILL] Rejected model %s: distribution has zero mass or invalid type", model_id)
                return None
        except Exception as e_run:
            log.debug("[DISTILL] Runtime test execution error for %s: %s", model_id, e_run)
            return None

        # 3. Categorize & generate archetype ID
        category, comp_leagues, comp_families = self.categorize_model(
            found_class, source_code, league, family
        )
        safe_name = re.sub(r'[^a-zA-Z0-9_]', '_', found_class)
        archetype_id = f"arch_{category}_{safe_name[:30]}_{league.lower()}"
        log.debug("[DISTILL] Categorized model %s into '%s' (compatible with %d leagues, %d families)", model_id, category, len(comp_leagues), len(comp_families))

        # 4. Extract parameter spec
        param_spec: Dict[str, Any] = {
            "origin_league": league,
            "origin_scope": scope,
            "origin_family": family,
            "category": category,
            "calibratable_priors": [
                "baseline_home", "baseline_away", "dispersion_alpha", "hazard_shape_k"
            ]
        }

        record = DistilledArchetypeRecord(
            archetype_id=archetype_id,
            name=f"Distilled {found_class}",
            base_class_name=found_class,
            category=category,
            compatible_leagues=comp_leagues,
            compatible_families=comp_families,
            source_template_code=source_code,
            parameter_spec=param_spec,
            origin_model_id=model_id,
            origin_provider=provider,
            historical_oos_roi=float(oos_roi or 0.0),
            historical_delta_brier=float(delta_brier or 0.0),
            times_instantiated=0,
            times_crucible_passed=1,
            is_active=True,
        )

        # 5. Commit to catalog & save to file
        saved = self.save_archetype(record)
        if saved:
            log.info("[DISTILL] Successfully distilled champion model %s into archetype %s (Category: %s, OOS ROI: +%.1f%%)", model_id, record.archetype_id, record.category, record.historical_oos_roi * 100.0)
        else:
            log.warning("[DISTILL] Failed to save distilled archetype %s to catalog or disk", record.archetype_id)
        return record

    def save_archetype(self, record: DistilledArchetypeRecord) -> bool:
        """Persists archetype code to disk and registers metadata in SQLite."""
        # 1. Save Python file
        file_path = self.archetypes_dir / f"{record.archetype_id}.py"
        try:
            file_path.write_text(record.source_template_code, encoding="utf-8")
            try:
                repo_root = Path(__file__).resolve().parents[2]
                if file_path.resolve().is_relative_to(repo_root / "src"):
                    rel_arch = file_path.resolve().relative_to(repo_root)
                    for mirror_sub in ("data/development/accepted", "data/development/workspace"):
                        mirror_base = repo_root / mirror_sub
                        if mirror_base.exists():
                            mirror_dst = mirror_base / rel_arch
                            mirror_dst.parent.mkdir(parents=True, exist_ok=True)
                            mirror_dst.write_text(record.source_template_code, encoding="utf-8")
            except Exception:
                pass
            log.debug("[DISTILL] Wrote archetype template file to %s (%d bytes)", file_path, len(record.source_template_code))
        except Exception as e_file:
            log.warning("Could not write archetype file %s: %s", file_path, e_file)
            return False

        # 2. Insert or replace in SQLite (with WAL busy_timeout and retry backoff for multi-worker concurrency)
        now = datetime.now(timezone.utc).isoformat()
        import time
        last_err = None
        for attempt in range(4):
            try:
                with closing(sqlite3.connect(f"file:{self.db_path.resolve()}", uri=True, timeout=30.0)) as conn:
                    conn.execute("PRAGMA journal_mode=WAL;")
                    conn.execute("PRAGMA busy_timeout=30000;")
                    with conn:
                        conn.execute("""
                            INSERT INTO distilled_archetype_catalog (
                                archetype_id, name, base_class_name, category, compatible_leagues,
                                compatible_families, source_template_code, parameter_spec, origin_model_id,
                                origin_provider, historical_oos_roi, historical_delta_brier, times_instantiated,
                                times_crucible_passed, is_active, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(archetype_id) DO UPDATE SET
                                historical_oos_roi = MAX(distilled_archetype_catalog.historical_oos_roi, excluded.historical_oos_roi),
                                times_crucible_passed = distilled_archetype_catalog.times_crucible_passed + 1,
                                compatible_leagues = excluded.compatible_leagues,
                                compatible_families = excluded.compatible_families,
                                parameter_spec = excluded.parameter_spec,
                                origin_model_id = excluded.origin_model_id,
                                source_template_code = excluded.source_template_code,
                                updated_at = excluded.updated_at
                        """, (
                            record.archetype_id,
                            record.name,
                            record.base_class_name,
                            record.category,
                            json.dumps(record.compatible_leagues),
                            json.dumps(record.compatible_families),
                            record.source_template_code,
                            json.dumps(record.parameter_spec),
                            record.origin_model_id,
                            record.origin_provider,
                            record.historical_oos_roi,
                            record.historical_delta_brier,
                            record.times_instantiated,
                            record.times_crucible_passed,
                            1 if record.is_active else 0,
                            record.created_at,
                            now,
                        ))
                log.debug("[DISTILL] Registered archetype %s in SQLite catalog at %s", record.archetype_id, self.db_path)
                log.info("Successfully registered distilled archetype: %s (%s)", record.archetype_id, record.name)
                return True
            except sqlite3.OperationalError as e_lock:
                last_err = e_lock
                time.sleep(0.25 * (attempt + 1))
            except Exception as e_db:
                log.error("Failed to commit archetype %s to database: %s", record.archetype_id, e_db)
                return False
        log.error("Failed to commit archetype %s to database after retries: %s", record.archetype_id, last_err)
        return False

    def get_distilled_archetypes_for_market(
        self,
        league: str,
        scope: str,
        family: str,
        limit: int = 5,
    ) -> List[DistilledArchetypeRecord]:
        """Retrieves active distilled archetypes matching the given market, ranked by ROI."""
        if not self.db_path.exists():
            return []

        lg_u = league.upper().strip()
        fam_l = family.lower().strip()

        log.debug("[DISTILL-CATALOG] Querying archetypes for league=%s scope=%s family=%s (catalog_path=%s)", lg_u, scope, fam_l, self.db_path)
        def _scope_bucket(sc_val: str, cls_hint: str = "") -> str:
            s = str(sc_val or "").lower().strip()
            c = str(cls_hint or "")
            if "quarter" in s or re.search(r'(?:Quarter\d?|_quarter_\d|(?<![A-Za-z])Q[1-4](?![A-Za-z]))', c):
                return "quarter"
            if "half" in s or re.search(r'(?:Half\d?|_half_[12]|FirstHalf|SecondHalf|(?<![A-Za-z])[12]H(?![A-Za-z]))', c):
                return "half"
            if "period" in s or re.search(r'(?:Period\d?|_period_[1-3])', c):
                return "period"
            if "innings_1_5" in s or re.search(r'(?:First5|F5Inning|Innings15|_innings_1_5)', c):
                return "innings_1_5"
            if "inning" in s or re.search(r'(?:Inning\d?|_inning_\d|NRFI|YRFI)', c):
                return "inning"
            if "set_" in s or re.search(r'(?:Set[1-5]|_set_[1-5])', c):
                return "set"
            return "full_game"

        target_sc_bucket = _scope_bucket(scope)
        records: List[DistilledArchetypeRecord] = []
        try:
            with closing(sqlite3.connect(f"file:{self.db_path.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                cur = conn.cursor()
                cur.execute("""
                    SELECT archetype_id, name, base_class_name, category, compatible_leagues,
                           compatible_families, source_template_code, parameter_spec, origin_model_id,
                           origin_provider, historical_oos_roi, historical_delta_brier,
                           times_instantiated, times_crucible_passed, is_active, created_at, updated_at
                    FROM distilled_archetype_catalog
                    WHERE is_active = 1
                    ORDER BY
                        CASE WHEN base_class_name LIKE 'Evo%' OR origin_provider = 'evolutionary_crossover_engine' THEN 1 ELSE 0 END ASC,
                        historical_oos_roi DESC,
                        times_crucible_passed DESC
                """)
                rows = cur.fetchall()

            for r in rows:
                leagues = json.loads(r[4])
                families = json.loads(r[5])
                param_spec = json.loads(r[7])
                origin_sc = str((param_spec or {}).get("origin_scope") or "")
                arch_sc_bucket = _scope_bucket(origin_sc, str(r[2] or ""))

                # Match league, scope bucket (preventing Q1/1H models from mispricing full_game and vice versa), and family
                match_lg = (lg_u in [x.upper() for x in leagues])
                match_sc = (arch_sc_bucket == target_sc_bucket)
                match_fam = any(fam_l in str(f).lower() or str(f).lower() in fam_l for f in families)

                if match_lg and match_sc and match_fam:
                    records.append(DistilledArchetypeRecord(
                        archetype_id=r[0],
                        name=r[1],
                        base_class_name=r[2],
                        category=r[3],
                        compatible_leagues=leagues,
                        compatible_families=families,
                        source_template_code=r[6],
                        parameter_spec=param_spec,
                        origin_model_id=r[8],
                        origin_provider=r[9],
                        historical_oos_roi=float(r[10] or 0.0),
                        historical_delta_brier=float(r[11] or 0.0),
                        times_instantiated=int(r[12] or 0),
                        times_crucible_passed=int(r[13] or 0),
                        is_active=bool(r[14]),
                        created_at=r[15],
                        updated_at=r[16],
                    ))
                    if len(records) >= limit:
                        break
            log.debug("[DISTILL-CATALOG] Found %d matching archetypes for %s|%s|%s", len(records), lg_u, scope, fam_l)
        except Exception as e:
            log.debug("[DISTILL-CATALOG] Error querying distilled archetypes: %s", e)

        return records

    def bootstrap_from_existing_champions(self, min_roi: float = 0.035, limit: int = 100) -> int:
        """Scans ai_synthesis_feedback_loop for existing champion models and distills them."""
        if not self.db_path.exists():
            log.debug("[DISTILL-BOOTSTRAP] Database %s does not exist, skipping bootstrap", self.db_path)
            return 0

        harvested_count = 0
        try:
            with closing(sqlite3.connect(f"file:{self.db_path.resolve()}?mode=ro", uri=True, timeout=10.0)) as conn:
                cur = conn.cursor()
                cur.execute("""
                    SELECT model_id, class_name, league, scope, family, source_file_path,
                           MAX(oos_simulated_roi) as max_roi, MAX(oos_delta_brier) as max_brier, generator_provider
                    FROM ai_synthesis_feedback_loop
                    WHERE crucible_passed = 1 AND oos_simulated_roi >= ?
                      AND class_name NOT LIKE 'EvoResidualLatticeCrossover_%'
                      AND class_name NOT LIKE 'EvoSharedShockCopulaCrossover_%'
                      AND class_name NOT LIKE 'EvoShrinkageTailRegularized_%'
                      AND COALESCE(generator_provider, '') != 'evolutionary_crossover_engine'
                      AND model_id NOT IN (SELECT origin_model_id FROM distilled_archetype_catalog WHERE origin_model_id IS NOT NULL)
                      AND (class_name || '|' || UPPER(league)) NOT IN (
                          SELECT base_class_name || '|' || UPPER(COALESCE(json_extract(parameter_spec, '$.origin_league'), ''))
                          FROM distilled_archetype_catalog
                          WHERE base_class_name IS NOT NULL
                      )
                    GROUP BY class_name, league
                    ORDER BY CASE WHEN generator_provider IN ('codex', 'claude') THEN 0 ELSE 1 END, max_roi DESC
                    LIMIT ?
                """, (min_roi, limit))
                rows = cur.fetchall()

            log.debug("[DISTILL-BOOTSTRAP] Scanned feedback loop, found %d champion candidate models (min_roi=%.2f%%)", len(rows), min_roi * 100.0)
            for r in rows:
                mid, cls_name, lg, sc, fam, fpath, oos_roi, delta_brier, provider = r
                # Find source file
                candidate_paths = [
                    Path(fpath) if fpath else None,
                    self.generated_dir / f"{mid}.py",
                ]
                source_code = None
                for cp in candidate_paths:
                    if cp and cp.exists():
                        try:
                            source_code = cp.read_text(encoding="utf-8")
                            break
                        except Exception:
                            pass

                if source_code:
                    rec = self.distill_from_candidate(
                        model_id=mid,
                        source_code=source_code,
                        class_name=cls_name,
                        league=lg,
                        scope=sc,
                        family=fam,
                        oos_roi=float(oos_roi or 0.0),
                        delta_brier=float(delta_brier or 0.0),
                        provider=provider or "codex",
                    )
                    if rec:
                        harvested_count += 1
                else:
                    log.debug("[DISTILL-BOOTSTRAP] Could not find source code for champion %s (checked %s)", mid, candidate_paths)
        except Exception as e:
            log.warning("[DISTILL-BOOTSTRAP] Bootstrap from existing champions encountered error: %s", e)

        log.info("[DISTILL-BOOTSTRAP] Bootstrapped %d distilled archetypes from existing champions.", harvested_count)
        return harvested_count
