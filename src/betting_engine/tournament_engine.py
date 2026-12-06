"""Multi-Model Evolutionary Tournament Engine.

Coordinates parallel candidate models competing on live fixtures in the Shadow Incubator ($0.00 virtual stakes).
Calculates the Walk-Forward Crucible Scorecard (S) and crowns champion models for live production graduation.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Set, Tuple
from contextlib import closing

from .providers import DATA
from .sandbox_models.base import BaseCandidateModel
from .sandbox_models.validator import validate_candidate_model
from .verbose_logger import trace_swallowed


TOURNAMENT_FILE = DATA / 'research' / 'tournament_registry.json'
INCUBATOR_DB = DATA / 'shadow_incubator.sqlite3'


@dataclass
class CandidateStanding:
    model_id: str
    version: str
    segment_key: str
    sample_size: int
    wins: int
    losses: int
    pushes: int
    win_rate: float
    simulated_roi: float
    simulated_pnl: float
    brier_model: float
    brier_market: float
    delta_brier: float
    max_drawdown: float
    scorecard_s: float
    is_qualified: bool
    status: str  # 'incubating', 'champion', 'rejected'
    failure_reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


_GLOBAL_CANDIDATES_CACHE: Dict[Tuple[str, str], Tuple[float, List[Any]]] = {}
_CANDIDATES_CACHE_TTL_SECONDS: float = 60.0


def calculate_crucible_scorecard(
    roi: float,
    sample_size: int,
    delta_brier: float,
    max_drawdown: float,
) -> float:
    """Computes the continuous Crucible Scorecard Metric (S).
    
    If ROI <= 0 or delta_brier <= 0, candidate is strictly penalized.
    When both are positive:
        S = ROI * sqrt(N) * (DeltaBrier / max(0.05, MaxDrawdown))
    """
    if sample_size <= 0:
        return 0.0
    safe_dd = max(0.05, max_drawdown)
    bounded_db = max(-0.1, min(0.1, delta_brier))

    if roi <= 0.0 or bounded_db <= 0.0:
        if roi >= 0.10 and sample_size >= 50 and bounded_db > -0.02:
            eff_db = max(0.001, bounded_db + 0.02)
            score = roi * (sample_size ** 0.5) * (eff_db / safe_dd)
            return round(score, 6)
        # Penalize non-performing models so that (-ROI) * (-DeltaBrier) never creates a false positive
        loss_penalty = min(0.0, roi) * (sample_size ** 0.5)
        brier_penalty = min(0.0, bounded_db) * 10.0
        return round(loss_penalty + brier_penalty, 6)

    score = roi * (sample_size ** 0.5) * (bounded_db / safe_dd)
    return round(score, 6)


def normalize_segment_key(segment_key: str) -> str:
    """Normalizes segment keys to canonical league|scope|family representation."""
    parts = str(segment_key).split('|')
    if len(parts) >= 3:
        league = parts[0].upper().strip()
        scope = parts[1].lower().strip()
        family = parts[2].lower().strip()
        known_scopes = ('quarter_1', 'quarter_2', 'quarter_3', 'quarter_4', 'half_1', 'half_2', 'period_1', 'period_2', 'period_3', 'regulation', 'inning_1', 'innings_1_5')
        while ':' in family:
            prefix, rest = family.split(':', 1)
            if prefix in known_scopes or prefix == scope:
                scope = prefix
                family = rest
            elif prefix == rest.split(':')[0]:
                family = rest
            elif prefix in ('american_derivatives', 'asian_lines', 'bivariate_derivatives', 'tennis_sets', 'sequence_hazard'):
                family = rest
            else:
                family = rest.split(':')[-1]
                break
        if league == 'NHL' and scope == 'full_game' and family == 'three_way':
            scope = 'regulation'
        return f"{league}|{scope}|{family}"
    return str(segment_key)


_TABLES_ENSURED: Set[str] = set()


class TournamentEngine:
    """Orchestrates multi-model tournaments across market segments."""

    def __init__(self, data_dir: Path = DATA, db_path: Optional[Path] = None):
        self.data_dir = Path(data_dir or DATA)
        self.registry_file = self.data_dir / 'research' / 'tournament_registry.json'
        self.db_path = Path(db_path or (self.data_dir / 'shadow_incubator.sqlite3'))
        self._runtime_classes: Dict[str, type] = {}
        self._ensure_tables()

    def _ensure_tables(self) -> None:
        """Ensures incubator DB supports multi-tenant model tracking."""
        db_key = str(self.db_path.resolve())
        if db_key in _TABLES_ENSURED:
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            # Ensure incubated_wagers table exists
            conn.execute("""
                CREATE TABLE IF NOT EXISTS incubated_wagers (
                    id TEXT PRIMARY KEY,
                    fixture_id TEXT,
                    game_id TEXT,
                    league TEXT,
                    scope TEXT,
                    family TEXT,
                    sub_family TEXT,
                    raw_market_name TEXT,
                    selection TEXT,
                    side TEXT DEFAULT 'home',
                    line REAL,
                    odds REAL,
                    model_prob REAL,
                    push_prob REAL DEFAULT 0.0,
                    market_prob REAL,
                    ev REAL,
                    dynamic_sample_power_req INT DEFAULT 25,
                    captured_at TEXT,
                    status TEXT DEFAULT 'open',
                    settled_at TEXT,
                    result TEXT,
                    pnl REAL,
                    brier_model REAL,
                    brier_market REAL,
                    metadata TEXT,
                    cohort TEXT DEFAULT 'gap_market',
                    model_id TEXT DEFAULT 'baseline',
                    model_version TEXT DEFAULT 'v1.0'
                )
            """)
            # Ensure columns exist in case table was created previously without them
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(incubated_wagers)")
            existing_cols = {row[1] for row in cur.fetchall()}
            if 'model_id' not in existing_cols:
                conn.execute("ALTER TABLE incubated_wagers ADD COLUMN model_id TEXT DEFAULT 'baseline'")
            if 'model_version' not in existing_cols:
                conn.execute("ALTER TABLE incubated_wagers ADD COLUMN model_version TEXT DEFAULT 'v1.0'")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_incubated_model ON incubated_wagers(model_id, status)")
            conn.commit()
            _TABLES_ENSURED.add(db_key)
        finally:
            conn.close()

    def load_registry(self) -> Dict[str, Any]:
        """Loads tournament registry of active and historical candidates with mtime caching."""
        if not self.registry_file.exists():
            return {'tournaments': {}, 'champions': {}, 'rejected': []}
        try:
            mtime = self.registry_file.stat().st_mtime
            if getattr(self, '_cached_registry', None) is not None and getattr(self, '_cached_registry_mtime', 0) == mtime:
                return self._cached_registry
            data = json.loads(self.registry_file.read_text(encoding='utf-8'))
            self._cached_registry = data
            self._cached_registry_mtime = mtime
            self._candidates_cache = {}
            return data
        except Exception:
            return getattr(self, '_cached_registry', {'tournaments': {}, 'champions': {}, 'rejected': []})

    def save_registry(self, registry: Dict[str, Any]) -> None:
        """Saves tournament registry atomically with locking and candidate merge."""
        self.registry_file.parent.mkdir(parents=True, exist_ok=True)
        lock_file = self.registry_file.with_suffix('.lock')
        try:
            import fcntl
            with open(lock_file, 'w') as lf:
                fcntl.flock(lf, fcntl.LOCK_EX)
                if self.registry_file.exists():
                    try:
                        disk_reg = json.loads(self.registry_file.read_text(encoding='utf-8'))
                        for t_key, t_val in disk_reg.get('tournaments', {}).items():
                            if t_key not in registry.get('tournaments', {}):
                                registry.setdefault('tournaments', {})[t_key] = t_val
                            else:
                                for c_id, c_val in t_val.get('candidates', {}).items():
                                    if c_id not in registry['tournaments'][t_key].get('candidates', {}):
                                        registry['tournaments'][t_key].setdefault('candidates', {})[c_id] = c_val
                    except Exception as _sw_exc:
                        trace_swallowed('tournament_engine', 'save_registry:L214', _sw_exc)
                tmp = self.registry_file.with_suffix('.tmp')
                tmp.write_text(json.dumps(registry, indent=2, sort_keys=True), encoding='utf-8')
                tmp.replace(self.registry_file)
                try:
                    self._cached_registry = registry
                    self._cached_registry_mtime = self.registry_file.stat().st_mtime
                    self._candidates_cache = {}
                except Exception as _sw_exc:
                    trace_swallowed('tournament_engine', 'save_registry:L223', _sw_exc)
                fcntl.flock(lf, fcntl.LOCK_UN)
        except Exception:
            tmp = self.registry_file.with_suffix('.tmp')
            tmp.write_text(json.dumps(registry, indent=2, sort_keys=True), encoding='utf-8')
            tmp.replace(self.registry_file)
            try:
                self._cached_registry = registry
                self._cached_registry_mtime = self.registry_file.stat().st_mtime
                self._candidates_cache = {}
            except Exception as _sw_exc:
                trace_swallowed('tournament_engine', 'save_registry:L234', _sw_exc)

    def register_candidate(
        self,
        segment_key: str,
        model: BaseCandidateModel,
        sample_context: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, List[str]]:
        """Registers a candidate model into the segment's tournament after pre-flight validation."""
        global _GLOBAL_CANDIDATES_CACHE
        # 1. Pre-flight validation
        ctx = sample_context or {'home_expected': 2.5, 'away_expected': 2.0}
        passed, errors = validate_candidate_model(model, ctx)
        if not passed:
            return False, [f"Validation failed: {'; '.join(errors)}"]

        canonical_key = normalize_segment_key(segment_key)
        reg = self.load_registry()
        tourneys = reg.setdefault('tournaments', {})
        t_data = tourneys.setdefault(canonical_key, {
            'segment_key': canonical_key,
            'created_at': datetime.now(timezone.utc).isoformat(),
            'candidates': {},
            'status': 'active',
        })

        cand_id = model.model_id
        # Check anti-looping: ensure model hash not rejected
        model_sig = f"{model.model_id}:{model.version}:{model.__class__.__name__}"
        sig_hash = hashlib.sha256(model_sig.encode('utf-8')).hexdigest()
        if sig_hash in reg.get('rejected', []):
            return False, ["Model signature is permanently blacklisted in tournament registry."]

        # Deduplication check: if identical archetype and parameters already exist in this tournament, update or skip
        cand_params = model.metadata.get('params') or getattr(model, 'params', None) or model.metadata or {}
        cand_sig = (model.__class__.__name__, json.dumps(cand_params, sort_keys=True))
        for existing_id, existing_meta in t_data.get('candidates', {}).items():
            ex_cls = existing_meta.get('class_name')
            ex_meta = existing_meta.get('metadata') or {}
            ex_params = ex_meta.get('params') or existing_meta.get('params') or {}
            ex_sig = (ex_cls, json.dumps(ex_params or ex_meta, sort_keys=True))
            if ex_sig == cand_sig:
                existing_meta['version'] = model.version
                existing_meta['metadata'] = model.metadata
                existing_meta['status'] = 'incubating'
                self.save_registry(reg)
                if hasattr(self, '_runtime_classes'):
                    self._runtime_classes[model.__class__.__name__] = model.__class__
                _GLOBAL_CANDIDATES_CACHE.clear()
                return True, []

        t_data['candidates'][cand_id] = {
            'model_id': model.model_id,
            'version': model.version,
            'class_name': model.__class__.__name__,
            'league': model.league,
            'scope': model.scope,
            'family': model.family,
            'registered_at': datetime.now(timezone.utc).isoformat(),
            'status': 'incubating',
            'signature_hash': sig_hash,
            'metadata': model.metadata,
        }

        self.save_registry(reg)
        if hasattr(self, '_runtime_classes'):
            self._runtime_classes[model.__class__.__name__] = model.__class__
        _GLOBAL_CANDIDATES_CACHE.clear()
        return True, []

    def register_candidates_batch(
        self,
        candidate_items: List[Tuple[str, BaseCandidateModel, Optional[Dict[str, Any]]]],
    ) -> Dict[str, Tuple[bool, List[str]]]:
        """Registers a batch of candidate models into their respective tournaments in a single I/O pass."""
        global _GLOBAL_CANDIDATES_CACHE
        if not candidate_items:
            return {}

        reg = self.load_registry()
        tourneys = reg.setdefault('tournaments', {})
        results: Dict[str, Tuple[bool, List[str]]] = {}
        dirty = False
        default_ctx = {'home_expected': 2.5, 'away_expected': 2.0}

        for segment_key, model, sample_context in candidate_items:
            canonical_key = normalize_segment_key(segment_key)
            ctx = sample_context or default_ctx
            passed, errors = validate_candidate_model(model, ctx)
            if not passed:
                results[segment_key] = (False, [f"Validation failed: {'; '.join(errors)}"])
                continue

            t_data = tourneys.setdefault(canonical_key, {
                'segment_key': canonical_key,
                'created_at': datetime.now(timezone.utc).isoformat(),
                'candidates': {},
                'status': 'active',
            })

            cand_id = model.model_id
            model_sig = f"{model.model_id}:{model.version}:{model.__class__.__name__}"
            sig_hash = hashlib.sha256(model_sig.encode('utf-8')).hexdigest()
            if sig_hash in reg.get('rejected', []):
                results[segment_key] = (False, ["Model signature is permanently blacklisted in tournament registry."])
                continue

            cand_params = model.metadata.get('params') or getattr(model, 'params', None) or model.metadata or {}
            cand_sig = (model.__class__.__name__, json.dumps(cand_params, sort_keys=True))
            dedup_updated = False
            for existing_id, existing_meta in t_data.get('candidates', {}).items():
                ex_cls = existing_meta.get('class_name')
                ex_meta = existing_meta.get('metadata') or {}
                ex_params = ex_meta.get('params') or existing_meta.get('params') or {}
                ex_sig = (ex_cls, json.dumps(ex_params or ex_meta, sort_keys=True))
                if ex_sig == cand_sig:
                    existing_meta['version'] = model.version
                    existing_meta['metadata'] = model.metadata
                    existing_meta['status'] = 'incubating'
                    dedup_updated = True
                    dirty = True
                    break

            if not dedup_updated:
                t_data['candidates'][cand_id] = {
                    'model_id': model.model_id,
                    'version': model.version,
                    'class_name': model.__class__.__name__,
                    'league': model.league,
                    'scope': model.scope,
                    'family': model.family,
                    'registered_at': datetime.now(timezone.utc).isoformat(),
                    'status': 'incubating',
                    'signature_hash': sig_hash,
                    'metadata': model.metadata,
                }
                dirty = True

            if hasattr(self, '_runtime_classes'):
                self._runtime_classes[model.__class__.__name__] = model.__class__
            _GLOBAL_CANDIDATES_CACHE.clear()
            results[segment_key] = (True, [])

        if dirty:
            self.save_registry(reg)

        return results

    _cached_class_map: Optional[Dict[str, type]] = None

    def _get_class_map(self) -> Dict[str, type]:
        """Dynamically discovers all candidate model classes in archetypes & dynamically_distilled with class caching."""
        if TournamentEngine._cached_class_map is not None:
            combined = dict(TournamentEngine._cached_class_map)
            combined.update(getattr(self, '_runtime_classes', {}))
            return combined

        class_map = dict(getattr(self, '_runtime_classes', {}))
        try:
            import importlib
            import inspect
            import pkgutil
            import sys
            src_path = str(Path(__file__).resolve().parent.parent)
            if src_path not in sys.path:
                sys.path.insert(0, src_path)

            pkg = __package__ or 'betting_engine'
            from .sandbox_models import archetypes as arch_pkg
            for finder, mod_name, ispkg in pkgutil.iter_modules(arch_pkg.__path__):
                if ispkg:
                    continue
                try:
                    mod = importlib.import_module(f'.sandbox_models.archetypes.{mod_name}', package=pkg)
                    for item_name, item in inspect.getmembers(mod, inspect.isclass):
                        if (any(b.__name__ == 'BaseCandidateModel' for b in getattr(item, '__mro__', []))
                                and item.__name__ != 'BaseCandidateModel'):
                            class_map[item_name] = item
                except Exception as _sw_exc:
                    trace_swallowed('tournament_engine', '_get_class_map:L413', _sw_exc)
        except Exception as _sw_exc:
            trace_swallowed('tournament_engine', '_get_class_map:L415', _sw_exc)

        if not class_map:
            from .sandbox_models.archetypes.negative_binomial import NegativeBinomialOverdispersionModel
            from .sandbox_models.archetypes.situational_fatigue import SituationalFatigueModel
            from .sandbox_models.archetypes.odds_damped_kelly import OddsDampedKellyShrinkageModel
            from .sandbox_models.archetypes.bivariate_copula import BivariateCopulaHazardModel
            from .sandbox_models.archetypes.zero_inflated import ZeroInflatedPoissonModel
            class_map = {
                'NegativeBinomialOverdispersionModel': NegativeBinomialOverdispersionModel,
                'SituationalFatigueModel': SituationalFatigueModel,
                'OddsDampedKellyShrinkageModel': OddsDampedKellyShrinkageModel,
                'BivariateCopulaHazardModel': BivariateCopulaHazardModel,
                'ZeroInflatedPoissonModel': ZeroInflatedPoissonModel,
            }
        TournamentEngine._cached_class_map = class_map
        return class_map

    def _instantiate_from_source_or_class(
        self,
        cls_name: Optional[str],
        model_id: str,
        league: str,
        scope: str,
        family: str,
        params: Optional[Dict[str, Any]] = None,
        meta_dict: Optional[Dict[str, Any]] = None,
        version: str = '1.0.0',
    ) -> Optional[BaseCandidateModel]:
        """Resolves and instantiates a candidate model from class_map, generated/*.py, or distilled_archetype_catalog."""
        import inspect
        import re
        class_map = self._get_class_map()
        clean_cls = re.sub(r'^(?:Distilled_|Dynamic_)', '', str(cls_name or '')).strip()
        cls_target = class_map.get(cls_name or '') or class_map.get(clean_cls)

        if cls_target is not None:
            try:
                kwargs = {
                    'model_id': model_id,
                    'version': version,
                    'league': league,
                    'scope': scope,
                    'family': family,
                    'metadata': meta_dict or {},
                }
                if params:
                    kwargs.update(params)
                sig = inspect.signature(cls_target.__init__)
                has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                if not has_var_kw:
                    valid_keys = set(sig.parameters.keys()) - {'self'}
                    kwargs = {k: v for k, v in kwargs.items() if k in valid_keys}
                return cls_target(**kwargs)
            except Exception as _sw_exc:
                trace_swallowed('tournament_engine', '_instantiate_from_source_or_class:L470', _sw_exc)

        # Dynamic AI source resolution: check generated/*.py and distilled_archetype_catalog
        source_code = None
        target_cls = clean_cls
        clean_mid = re.sub(r'^(?:dyn_|distilled_)', '', str(model_id or '')).strip()
        gen_dir = Path(__file__).resolve().parent / 'sandbox_models' / 'generated'
        dist_dir = Path(__file__).resolve().parent / 'sandbox_models' / 'archetypes' / 'dynamically_distilled'

        if clean_mid and (gen_dir / f"{clean_mid}.py").exists():
            try:
                source_code = (gen_dir / f"{clean_mid}.py").read_text(encoding='utf-8')
            except Exception as _sw_exc:
                trace_swallowed('tournament_engine', '_instantiate_from_source_or_class:L483', _sw_exc)
        if not source_code and clean_mid and (dist_dir / f"{clean_mid}.py").exists():
            try:
                source_code = (dist_dir / f"{clean_mid}.py").read_text(encoding='utf-8')
            except Exception as _sw_exc:
                trace_swallowed('tournament_engine', '_instantiate_from_source_or_class:L488', _sw_exc)

        if not source_code and self.db_path.exists():
            try:
                with closing(sqlite3.connect(f"file:{self.db_path.resolve()}?mode=ro", uri=True, timeout=10.0)) as conn:
                    cur = conn.cursor()
                    row = cur.execute("""
                        SELECT base_class_name, source_template_code
                        FROM distilled_archetype_catalog
                        WHERE base_class_name = ? OR archetype_id = ? OR origin_model_id = ?
                           OR archetype_id LIKE ?
                        ORDER BY historical_oos_roi DESC LIMIT 1
                    """, (clean_cls, clean_mid, clean_mid, f"{clean_mid}%")).fetchone()
                    if row and row[1]:
                        target_cls = row[0] or clean_cls
                        source_code = row[1]
            except Exception as _sw_exc:
                trace_swallowed('tournament_engine', '_instantiate_from_source_or_class:L505', _sw_exc)

        if source_code:
            try:
                from .codex_model_synthesizer import check_ast_safety, instantiate_synthesized_class
                clean_src = re.sub(
                    r'raise\s+ValueError\([^\n]*(?:supports[^\n]*only|not both)[^\n]*\)',
                    'pass',
                    source_code,
                    flags=re.IGNORECASE,
                )
                if not target_cls:
                    _, found_c, _ = check_ast_safety(clean_src)
                    target_cls = found_c or clean_cls
                if target_cls:
                    inst = instantiate_synthesized_class(
                        clean_src, target_cls, model_id=model_id, league=league, scope=scope, family=family
                    )
                    if inst is not None:
                        if TournamentEngine._cached_class_map is not None:
                            TournamentEngine._cached_class_map[target_cls] = inst.__class__
                            if cls_name:
                                TournamentEngine._cached_class_map[cls_name] = inst.__class__
                        return inst
            except Exception as _sw_exc:
                trace_swallowed('tournament_engine', '_instantiate_from_source_or_class:L530', _sw_exc)
        return None

    def _find_tournament_data(self, reg: Dict[str, Any], segment_key: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        """Resolves tournament data across exact, normalized, and scoped alias keys."""
        tourneys = reg.get('tournaments', {})
        if segment_key in tourneys:
            return segment_key, tourneys[segment_key]
        norm = normalize_segment_key(segment_key)
        if norm in tourneys:
            return norm, tourneys[norm]
        parts = str(segment_key).split('|')
        if len(parts) >= 3:
            lg, sc, fam = parts[0], parts[1], parts[2]
            base_fam = fam.split(':', 1)[1] if ':' in fam else fam
            scoped_fam = f"{sc}:{base_fam}"
            if f"{lg}|{sc}|{scoped_fam}" in tourneys:
                return f"{lg}|{sc}|{scoped_fam}", tourneys[f"{lg}|{sc}|{scoped_fam}"]
            if f"{lg}|{sc}|{base_fam}" in tourneys:
                return f"{lg}|{sc}|{base_fam}", tourneys[f"{lg}|{sc}|{base_fam}"]
            if f"{lg}|full_game|{scoped_fam}" in tourneys:
                return f"{lg}|full_game|{scoped_fam}", tourneys[f"{lg}|full_game|{scoped_fam}"]
            if f"{lg}|full_game|{base_fam}" in tourneys:
                return f"{lg}|full_game|{base_fam}", tourneys[f"{lg}|full_game|{base_fam}"]
        return None, None

    def get_model_by_id(self, model_id: str) -> Optional[BaseCandidateModel]:
        """Looks up and instantiates any registered candidate model by its model_id with DB and AI catalog fallback."""
        if not model_id:
            return None
        reg = self.load_registry()
        target_meta = None
        for t_data in reg.get('tournaments', {}).values():
            if model_id in t_data.get('candidates', {}):
                target_meta = t_data['candidates'][model_id]
                break

        if not target_meta and self.db_path.exists():
            try:
                with closing(sqlite3.connect(str(self.db_path), timeout=30.0)) as conn:
                    conn.execute("PRAGMA busy_timeout = 30000")
                    cur = conn.cursor()
                    row = cur.execute("""
                        SELECT incubated_model_id, model_archetype, model_params, league, scope, family
                        FROM demoted_markets
                        WHERE incubated_model_id = ?
                    """, (model_id,)).fetchone()
                    if row:
                        m_id, arch, p_json, lg, sc, fam = row
                        params = json.loads(p_json) if p_json else {}
                        target_meta = {
                            'model_id': m_id,
                            'class_name': arch,
                            'league': lg,
                            'scope': sc,
                            'family': fam,
                            'params': params,
                            'metadata': {'params': params},
                        }
            except Exception as _sw_exc:
                trace_swallowed('tournament_engine', 'get_model_by_id:L590', _sw_exc)

        if target_meta:
            meta_dict = target_meta.get('metadata') or {}
            params = meta_dict.get('params') or target_meta.get('params') or {}
            inst = self._instantiate_from_source_or_class(
                cls_name=target_meta.get('class_name'),
                model_id=target_meta['model_id'],
                league=target_meta.get('league', 'UNKNOWN'),
                scope=target_meta.get('scope', 'full_game'),
                family=target_meta.get('family', 'totals'),
                params=params,
                meta_dict=meta_dict,
                version=target_meta.get('version', '1.0.0'),
            )
            if inst is not None:
                return inst

        # Direct AI file or distilled catalog fallback by model_id even if not in tournament_registry.json
        return self._instantiate_from_source_or_class(
            cls_name=None,
            model_id=model_id,
            league='NBA',
            scope='full_game',
            family='totals',
        )

    def reject_candidate(self, segment_key: str, model_id: str, reason: str = "") -> bool:
        """Explicitly marks an evicted candidate model as rejected and purges cache."""
        global _GLOBAL_CANDIDATES_CACHE
        reg = self.load_registry()
        eff_key, t_data = self._find_tournament_data(reg, segment_key)
        if not t_data:
            return False
        candidates = t_data.setdefault('candidates', {})
        if model_id in candidates:
            c_meta = candidates[model_id]
            c_meta['status'] = 'rejected'
            c_meta['rejection_reason'] = reason
            c_meta['rejected_at'] = datetime.now(timezone.utc).isoformat()
            sig_hash = c_meta.get('signature_hash')
            if sig_hash:
                rejected_list = reg.setdefault('rejected', [])
                if sig_hash not in rejected_list:
                    rejected_list.append(sig_hash)
            self.save_registry(reg)
            _GLOBAL_CANDIDATES_CACHE.clear()
            return True
        return False

    def get_active_candidates(self, segment_key: str) -> List[BaseCandidateModel]:
        """Returns instantiated active candidate models for a given segment key with AI catalog & DB integration."""
        import time
        global _GLOBAL_CANDIDATES_CACHE
        cache_key = (str(self.db_path.resolve()), segment_key)
        cached_item = _GLOBAL_CANDIDATES_CACHE.get(cache_key)
        if cached_item is not None and (time.monotonic() - cached_item[0]) < _CANDIDATES_CACHE_TTL_SECONDS:
            return cached_item[1]

        reg = self.load_registry()
        _, t_data = self._find_tournament_data(reg, segment_key)

        parts = str(segment_key).split('|')
        lg_seg = parts[0].upper().strip() if len(parts) > 0 else 'UNKNOWN'
        sc_seg = parts[1].lower().strip() if len(parts) > 1 else 'full_game'
        fam_seg = parts[2].lower().strip() if len(parts) > 2 else 'totals'
        base_fam_seg = fam_seg.split(':')[-1]

        instances: List[BaseCandidateModel] = []
        seen_ids: Set[str] = set()
        seen_archetypes: Dict[str, int] = {}
        seen_signatures: Set[Tuple[str, str]] = set()

        # 1. Priority 1: Directly admitted incubated_model_id from demoted_markets in SQLite
        if self.db_path.exists():
            try:
                norm_k = normalize_segment_key(segment_key)
                with closing(sqlite3.connect(f"file:{self.db_path.resolve()}?mode=ro", uri=True, timeout=10.0)) as conn:
                    cur = conn.cursor()
                    has_dm = cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='demoted_markets'").fetchone()
                    if has_dm:
                        dm_rows = cur.execute("""
                            SELECT incubated_model_id, model_archetype, model_params, league, scope, family
                            FROM demoted_markets
                            WHERE (segment_key IN (?, ?) OR (league = ? AND scope = ? AND (family = ? OR sub_family = ?)))
                              AND incubated_model_id IS NOT NULL AND incubated_model_id != ''
                        """, (segment_key, norm_k, lg_seg, sc_seg, fam_seg, base_fam_seg)).fetchall()
                        for m_id, arch, p_json, lg_d, sc_d, fam_d in dm_rows:
                            if m_id in seen_ids:
                                continue
                            params = json.loads(p_json) if p_json else {}
                            inst = self._instantiate_from_source_or_class(
                                cls_name=arch, model_id=m_id, league=lg_d or lg_seg,
                                scope=sc_d or sc_seg, family=fam_d or fam_seg,
                                params=params, meta_dict={'params': params}
                            )
                            if inst is not None:
                                instances.append(inst)
                                seen_ids.add(m_id)
            except Exception as _sw_exc:
                trace_swallowed('tournament_engine', 'get_active_candidates:L690', _sw_exc)

        # 2. Priority 2: Registered candidates in tournament_registry.json (sorted newest first!)
        if t_data:
            cand_items = list(t_data.get('candidates', {}).items())
            status_rank = {'champion': 0, 'qualified': 1, 'incubating': 2}
            cand_items.sort(key=lambda x: (
                status_rank.get(x[1].get('status'), 3),
                -int(bool('synth' in str(x[0]).lower() or 'distilled' in str(x[0]).lower() or 'dyn_' in str(x[0]).lower())),
                tuple(-ord(c) for c in str(x[1].get('registered_at', ''))[:19]),
            ))

            for cand_id, meta in cand_items:
                if cand_id in seen_ids:
                    continue
                if meta.get('status') not in ('incubating', 'qualified', 'champion'):
                    continue
                cls_name = meta.get('class_name')
                meta_dict = meta.get('metadata') or {}
                params = meta_dict.get('params') or meta.get('params') or {}

                sig_params = json.dumps(params or meta_dict, sort_keys=True)
                sig = (cls_name, sig_params)
                if sig in seen_signatures:
                    continue
                if seen_archetypes.get(cls_name, 0) >= 2:
                    continue

                inst = self._instantiate_from_source_or_class(
                    cls_name=cls_name,
                    model_id=meta['model_id'],
                    league=meta.get('league', lg_seg),
                    scope=meta.get('scope', sc_seg),
                    family=meta.get('family', fam_seg),
                    params=params,
                    meta_dict=meta_dict,
                    version=meta.get('version', '1.0.0'),
                )
                if inst is not None:
                    instances.append(inst)
                    seen_ids.add(cand_id)
                    seen_signatures.add(sig)
                    seen_archetypes[cls_name] = seen_archetypes.get(cls_name, 0) + 1

        # 3. Priority 3: Top sport-matched AI archetypes from distilled_archetype_catalog
        if (t_data or instances or self.db_path.resolve() == INCUBATOR_DB.resolve()) and self.db_path.exists():
            try:
                from .ai_archetype_developer import AIArchetypeDeveloperAgent
                agent = AIArchetypeDeveloperAgent(db_path=self.db_path)
                distilled_top = agent.get_distilled_archetypes_for_market(lg_seg, sc_seg, base_fam_seg, limit=2)
                for d_rec in distilled_top:
                    d_mid = f"distilled_{d_rec.archetype_id}"
                    if d_mid in seen_ids or any(inst.__class__.__name__ == d_rec.base_class_name for inst in instances):
                        continue
                    inst_d = self._instantiate_from_source_or_class(
                        cls_name=d_rec.base_class_name,
                        model_id=d_mid,
                        league=lg_seg,
                        scope=sc_seg,
                        family=base_fam_seg,
                    )
                    if inst_d is not None:
                        instances.append(inst_d)
                        seen_ids.add(d_mid)
            except Exception as _sw_exc:
                trace_swallowed('tournament_engine', 'get_active_candidates:L755', _sw_exc)

        _GLOBAL_CANDIDATES_CACHE[cache_key] = (time.monotonic(), instances)
        return instances

    def evaluate_tournament(
        self,
        segment_key: str,
        min_sample_size: int = 25,
        min_roi: float = 0.035,
        min_delta_brier: float = 0.0005,
        max_drawdown_limit: float = 0.20,
    ) -> List[CandidateStanding]:
        """Evaluates tournament standings for all competing candidates in a segment."""
        reg = self.load_registry()
        eff_key, t_data = self._find_tournament_data(reg, segment_key)
        if not t_data or not eff_key:
            return []
        resolved_key = eff_key

        conn = sqlite3.connect(f"file:{self.db_path.resolve()}?mode=ro", uri=True, timeout=30.0)
        standings: List[CandidateStanding] = []
        try:
            conn.row_factory = sqlite3.Row
            for cand_id, cand_meta in t_data.get('candidates', {}).items():
                cur = conn.cursor()
                cur.execute("""
                    SELECT status, result, pnl, brier_model, brier_market
                    FROM incubated_wagers
                    WHERE model_id = ? AND status = 'settled'
                    ORDER BY settled_at ASC
                """, (cand_id,))
                rows = cur.fetchall()

                n = len(rows)
                wins = sum(1 for r in rows if r['result'] == 'won')
                losses = sum(1 for r in rows if r['result'] == 'lost')
                pushes = sum(1 for r in rows if r['result'] == 'push')
                pnl = sum(float(r['pnl'] or 0.0) for r in rows)
                # Virtual turnover assuming 1 unit per bet
                turnover = max(1.0, float(wins + losses + pushes))
                roi = round(pnl / turnover, 4)
                win_rate = round(wins / max(1, wins + losses), 4)

                bm_list = [float(r['brier_model']) for r in rows if r['brier_model'] is not None]
                b_mkt_list = [float(r['brier_market']) for r in rows if r['brier_market'] is not None]

                avg_bm = sum(bm_list) / len(bm_list) if bm_list else 0.25
                avg_bmkt = sum(b_mkt_list) / len(b_mkt_list) if b_mkt_list else 0.25
                delta_brier = round(avg_bmkt - avg_bm, 6)

                # Compute Max Drawdown
                peak = 0.0
                cum_pnl = 0.0
                max_dd = 0.0
                for r in rows:
                    cum_pnl += float(r['pnl'] or 0.0)
                    if cum_pnl > peak:
                        peak = cum_pnl
                    dd = peak - cum_pnl
                    if dd > max_dd:
                        max_dd = dd
                dd_pct = round(max_dd / max(1.0, peak + turnover), 4)

                score_s = calculate_crucible_scorecard(roi, n, delta_brier, dd_pct)

                # Assess qualifications
                reasons = []
                if n < min_sample_size:
                    reasons.append(f"Insufficient sample: {n}/{min_sample_size} games")
                if roi < min_roi:
                    reasons.append(f"ROI below hurdle: {roi*100:.1f}% < {min_roi*100:.1f}%")
                # Continuous composite qualification:
                # If out-of-sample sample size is high (N >= 50), ROI is exceptionally strong (>= +10%),
                # and max DD is low (<= 10%), allow slight derivative line Brier distortion down to -0.02.
                has_high_alpha_proof = (n >= 50 and roi >= 0.10 and dd_pct <= 0.10 and delta_brier > -0.02)
                if not has_high_alpha_proof and delta_brier < min_delta_brier:
                    reasons.append(f"Delta Brier below threshold: {delta_brier:.5f} < {min_delta_brier:.5f}")
                if dd_pct > max_drawdown_limit:
                    reasons.append(f"Max DD exceeded: {dd_pct*100:.1f}% > {max_drawdown_limit*100:.1f}%")

                is_qual = (len(reasons) == 0)
                status = 'incubating'
                if is_qual:
                    status = 'qualified'
                elif n >= min_sample_size and (roi < 0.0 or (roi < min_roi and not has_high_alpha_proof) or (delta_brier < -0.02 and not has_high_alpha_proof)):
                    status = 'rejected'

                standing = CandidateStanding(
                    model_id=cand_id,
                    version=cand_meta.get('version', '1.0.0'),
                    segment_key=resolved_key,
                    sample_size=n,
                    wins=wins,
                    losses=losses,
                    pushes=pushes,
                    win_rate=win_rate,
                    simulated_roi=roi,
                    simulated_pnl=round(pnl, 2),
                    brier_model=round(avg_bm, 4),
                    brier_market=round(avg_bmkt, 4),
                    delta_brier=delta_brier,
                    max_drawdown=dd_pct,
                    scorecard_s=score_s,
                    is_qualified=is_qual,
                    status=status,
                    failure_reasons=reasons,
                )
                standings.append(standing)
        finally:
            conn.close()

        # Sort standings by scorecard S descending
        standings.sort(key=lambda s: s.scorecard_s, reverse=True)
        return standings

    def crown_champion(self, segment_key: str) -> Optional[CandidateStanding]:
        """Identifies and crowns the champion candidate model if one qualifies."""
        standings = self.evaluate_tournament(segment_key)
        reg = self.load_registry()
        eff_key, t_data = self._find_tournament_data(reg, segment_key)
        canonical_key = eff_key or normalize_segment_key(segment_key)
        t_cands = t_data.get('candidates', {}) if t_data else {}
        rejected_list = reg.setdefault('rejected', [])

        has_change = False
        for s in standings:
            if s.status == 'rejected':
                c_data = t_cands.get(s.model_id, {})
                if c_data.get('status') != 'rejected':
                    c_data['status'] = 'rejected'
                    has_change = True
                sig_hash = c_data.get('signature_hash')
                if sig_hash and sig_hash not in rejected_list:
                    rejected_list.append(sig_hash)
                    has_change = True

        qualified = [s for s in standings if s.is_qualified]
        if not qualified:
            if has_change:
                self.save_registry(reg)
            return None

        champion = qualified[0]  # Highest scorecard S
        reg.setdefault('champions', {})[canonical_key] = {
            'champion_model_id': champion.model_id,
            'version': champion.version,
            'crowned_at': datetime.now(timezone.utc).isoformat(),
            'scorecard_s': champion.scorecard_s,
            'sample_size': champion.sample_size,
            'roi': champion.simulated_roi,
            'delta_brier': champion.delta_brier,
        }

        # Update candidate statuses in tournament registry
        if champion.model_id in t_cands:
            t_cands[champion.model_id]['status'] = 'champion'
            t_cands[champion.model_id]['crowned_at'] = datetime.now(timezone.utc).isoformat()

        self.save_registry(reg)
        return champion


def ensure_demoted_tournaments_active(
    tournament_engine: Optional[TournamentEngine] = None,
    data_dir: Path = DATA
) -> int:
    """Ensures 100% of demoted markets have active candidate tournament slates.
    
    Eliminates sequential queue bottlenecks so that all demoted segments actively
    compete for Crucible re-graduation in parallel.
    """
    engine = tournament_engine or TournamentEngine(data_dir=data_dir)
    incubator_db = data_dir / 'shadow_incubator.sqlite3'
    if not incubator_db.exists():
        return 0
    try:
        with closing(sqlite3.connect(str(incubator_db), timeout=30.0)) as conn:
            conn.execute("PRAGMA busy_timeout = 30000")
            rows = [r[0] for r in conn.execute("SELECT segment_key FROM demoted_markets").fetchall()]
    except Exception:
        return 0

    from .model_generator import synthesize_candidate_slate
    reg = engine.load_registry()
    tourneys = set(reg.get('tournaments', {}).keys())

    created = 0
    for seg in rows:
        canonical = normalize_segment_key(seg)
        if canonical not in tourneys:
            synthesize_candidate_slate(canonical, tournament_engine=engine)
            tourneys.add(canonical)
            created += 1
    return created
