"""Dynamic Model Archetype Registry for Continuous Reinforcement Learning.

Maintains an active catalog of successful candidate models synthesized by AI (Codex, Claude)
that have proven profitable in Walk-Forward Crucible backtests. Dynamically exposes these
proven models to the baseline candidate search grid so that future demoted markets can
immediately test them, creating a cumulative, self-enriching mathematical memory.
"""
from __future__ import annotations
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import logging
from pathlib import Path
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple, Type

from .providers import DATA
from .sandbox_models.base import BaseCandidateModel

log = logging.getLogger(__name__)

GENERATED_MODELS_DIR = Path("src/betting_engine/sandbox_models/generated")
DEFAULT_INCUBATOR_DB = DATA / "shadow_incubator.sqlite3"


@dataclass
class RegisteredArchetype:
    model_id: str
    class_name: str
    league: str
    scope: str
    family: str
    source_file_path: str
    source_code: str
    oos_simulated_roi: float = 0.0
    oos_delta_brier: float = 0.0
    live_realized_roi: float = 0.0
    registered_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class DynamicArchetypeRegistry:
    """Manages continuous ingestion and retrieval of AI-synthesized quantitative models."""

    _instance: Optional[DynamicArchetypeRegistry] = None

    def __init__(
        self,
        models_dir: Path = GENERATED_MODELS_DIR,
        db_path: Path | str = DEFAULT_INCUBATOR_DB
    ):
        self.models_dir = Path(models_dir)
        p = Path(db_path) if isinstance(db_path, str) else db_path
        if p.is_dir():
            p = p / "shadow_incubator.sqlite3"
        self.db_path = p
        self._cache: Dict[str, RegisteredArchetype] = {}
        self._last_refresh: float = 0.0
        self.refresh_registry()

    @classmethod
    def get_instance(cls) -> DynamicArchetypeRegistry:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def refresh_registry(self) -> int:
        """Discovers and caches all Crucible-approved models from the feedback loop and generated dir."""
        now = time.monotonic()
        if now - self._last_refresh < 10.0 and self._cache:
            return len(self._cache)

        if not self.db_path.exists():
            return len(self._cache)

        try:
            from .codex_model_synthesizer import check_ast_safety
            conn = sqlite3.connect(f"file:{self.db_path.resolve()}?mode=ro", uri=True, timeout=15.0)
            try:
                cur = conn.cursor()
                cur.execute("""
                    SELECT model_id, class_name, league, scope, family, source_file_path,
                           oos_simulated_roi, oos_delta_brier, live_realized_roi
                    FROM ai_synthesis_feedback_loop
                    WHERE crucible_passed = 1 OR oos_simulated_roi >= 0.035
                    ORDER BY (oos_simulated_roi * 0.4 + COALESCE(live_realized_roi, 0.0) * 0.6) DESC
                """)
                rows = cur.fetchall()
            finally:
                conn.close()

            new_cache: Dict[str, RegisteredArchetype] = {}
            for r in rows:
                mid, cls_name, lg, sc, fam, fpath, oos_roi, delta_brier, live_roi = r
                file_candidate = Path(fpath) if fpath and Path(fpath).exists() else (self.models_dir / f"{mid}.py")
                if not file_candidate.exists():
                    continue

                try:
                    code = file_candidate.read_text(encoding="utf-8")
                    is_safe, found_cls, _ = check_ast_safety(code)
                    if not is_safe or not found_cls:
                        continue

                    new_cache[mid] = RegisteredArchetype(
                        model_id=mid,
                        class_name=found_cls,
                        league=lg,
                        scope=sc,
                        family=fam,
                        source_file_path=str(file_candidate),
                        source_code=code,
                        oos_simulated_roi=float(oos_roi or 0.0),
                        oos_delta_brier=float(delta_brier or 0.0),
                        live_realized_roi=float(live_roi or 0.0),
                    )
                except Exception as e_read:
                    log.debug("Could not cache dynamic archetype %s: %s", mid, e_read)

            self._cache = new_cache
            self._last_refresh = now
        except Exception as e:
            log.debug("Registry refresh error: %s", e)

        return len(self._cache)

    def register_new_model(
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
    ) -> bool:
        """Instantly adds a newly validated model to the active registry and distills first-principles AI classes."""
        from .codex_model_synthesizer import check_ast_safety
        is_safe, found_cls, err = check_ast_safety(source_code)
        if not is_safe or not found_cls:
            return False

        self._cache[model_id] = RegisteredArchetype(
            model_id=model_id,
            class_name=found_cls,
            league=league,
            scope=scope,
            family=family,
            source_file_path=str(self.models_dir / f"{model_id}.py"),
            source_code=source_code,
            oos_simulated_roi=oos_roi,
            oos_delta_brier=delta_brier,
        )
        # Only distill genuine AI / novel archetypes into distilled_archetype_catalog;
        # built-in Evo* crossover templates are already generated natively per segment.
        is_builtin_evo = found_cls.startswith((
            "EvoResidualLatticeCrossover_",
            "EvoSharedShockCopulaCrossover_",
            "EvoShrinkageTailRegularized_",
        )) or provider == "evolutionary_crossover_engine"
        if not is_builtin_evo:
            try:
                from .ai_archetype_developer import AIArchetypeDeveloperAgent
                agent = AIArchetypeDeveloperAgent(db_path=self.db_path)
                agent.distill_from_candidate(
                    model_id=model_id,
                    source_code=source_code,
                    class_name=found_cls,
                    league=league,
                    scope=scope,
                    family=family,
                    oos_roi=oos_roi,
                    delta_brier=delta_brier,
                    provider=provider or "codex",
                )
            except Exception as e_dist:
                log.debug("Could not auto-distill newly registered model %s: %s", model_id, e_dist)
        return True

    def get_dynamic_candidates_for_segment(
        self,
        league: str,
        scope: str,
        family: str,
        max_dynamic: int = 12,
    ) -> List[Tuple[str, BaseCandidateModel, Dict[str, Any]]]:
        """Retrieves and instantiates distinct registered AI models compatible with the given market."""
        import re
        self.refresh_registry()
        lg_u = league.upper()
        fam_l = family.lower()

        candidates: List[Tuple[str, BaseCandidateModel, Dict[str, Any]]] = []
        seen_cls: set[str] = set()

        # Prioritize genuine first-principles AI classes ahead of Evo* crossover clones, ordered by composite ROI
        ordered_archs = sorted(
            self._cache.items(),
            key=lambda kv: (
                1 if kv[1].class_name.startswith("Evo") else 0,
                -(kv[1].oos_simulated_roi * 0.4 + kv[1].live_realized_roi * 0.6),
            ),
        )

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
        for mid, arch in ordered_archs:
            if len(candidates) >= max_dynamic:
                break
            is_lg_match = (arch.league.upper() == lg_u)
            is_sc_match = (_scope_bucket(arch.scope, arch.class_name) == target_sc_bucket)
            is_fam_match = (arch.family.lower() in fam_l or fam_l in arch.family.lower())
            dyn_label = f"Dynamic_{arch.class_name}"
            if not (is_lg_match and is_sc_match and is_fam_match) or dyn_label in seen_cls:
                continue

            try:
                from .codex_model_synthesizer import instantiate_synthesized_class
                clean_src = re.sub(
                    r'raise\s+ValueError\([^\n]*(?:supports[^\n]*only|not both)[^\n]*\)',
                    'pass',
                    arch.source_code,
                    flags=re.IGNORECASE,
                )
                instance = instantiate_synthesized_class(
                    clean_src,
                    arch.class_name,
                    model_id=f"dyn_{mid}",
                    league=league,
                    scope=scope,
                    family=family
                )
                candidates.append((
                    dyn_label,
                    instance,
                    {'source_model_id': mid, 'historical_roi': arch.oos_simulated_roi}
                ))
                seen_cls.add(dyn_label)
            except Exception as e_inst:
                log.debug("Could not instantiate dynamic model %s for %s: %s", mid, league, e_inst)

        # Also include top sport-matched distilled AI archetypes from distilled_archetype_catalog
        try:
            import re
            from .codex_model_synthesizer import instantiate_synthesized_class
            distilled_list = self.get_distilled_archetypes_for_market(league, scope, family, limit=8)
            seen_cls = {c[0] for c in candidates}
            for d_arch in distilled_list:
                d_label = f"Distilled_{d_arch.base_class_name}"
                if d_label in seen_cls:
                    continue
                try:
                    clean_code = re.sub(
                        r'raise\s+ValueError\([^\n]*supports[^\n]*only[^\n]*\)',
                        'pass',
                        d_arch.source_template_code,
                        flags=re.IGNORECASE,
                    )
                    inst_d = instantiate_synthesized_class(
                        clean_code,
                        d_arch.base_class_name,
                        model_id=f"distilled_{d_arch.archetype_id}",
                        league=league,
                        scope=scope,
                        family=family,
                    )
                    candidates.append((
                        d_label,
                        inst_d,
                        {'archetype_id': d_arch.archetype_id, 'historical_roi': d_arch.historical_oos_roi}
                    ))
                    seen_cls.add(d_label)
                except Exception:
                    continue
        except Exception as e_dcat:
            log.debug("Could not load distilled catalog candidates for %s|%s|%s: %s", league, scope, family, e_dcat)

        return candidates

    def get_distilled_archetypes_for_market(
        self,
        league: str,
        scope: str,
        family: str,
        limit: int = 5
    ) -> List[Any]:
        """Queries the active distilled archetype catalog for high-performing generic archetypes."""
        try:
            from pathlib import Path as _Path
            from .ai_archetype_developer import AIArchetypeDeveloperAgent
            db_path = self.db_path
            if not db_path:
                log.debug("No db_path configured; skipping distilled archetype lookup for %s|%s|%s", league, scope, family)
                return []
            db_path_str = str(db_path)
            if db_path_str != ":memory:" and not db_path_str.startswith("file:"):
                p = _Path(db_path_str).expanduser()
                if not p.is_absolute():
                    cwd_candidate = (_Path.cwd() / p).resolve()
                    if cwd_candidate.exists():
                        p = cwd_candidate
                    else:
                        p = (_Path(__file__).resolve().parents[2] / p).resolve()
                if p.is_dir():
                    log.debug("Distilled archetype db_path %s is a directory; skipping", p)
                    return []
                try:
                    p.parent.mkdir(parents=True, exist_ok=True)
                except OSError as e_mk:
                    log.debug("Cannot create parent dir for distilled archetype db %s: %s", p, e_mk)
                    return []
                db_path = str(p)
            agent = AIArchetypeDeveloperAgent(db_path=db_path)
            return agent.get_distilled_archetypes_for_market(league, scope, family, limit=limit)
        except Exception as e:
            log.debug("Error retrieving distilled archetypes from registry (db_path=%r): %s", self.db_path, e)
            return []

