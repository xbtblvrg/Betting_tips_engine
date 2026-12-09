"""Autonomous Daily Zero-Anchoring Permissionless Recursive Self-Improvement (RSI) Engine.

Executes once per Europe/Budapest calendar day (plus manual --force / --audit-only triggers):
1. Phase 1: 4-Pillar Unanchored Empirical System Sweep (Errors, Holes, Congestions, Stalls)
   with immediate deterministic safe remediations (passive WAL checkpointing, Tier 2 graduation
   evaluation, spinning development task parking).
2. Phase 2: Zero-Anchoring First-Principles AI Diagnosis & Patch Synthesis (strictly verified
   free of suggestive recipe enumerations, statistical buzzword menus, or static overrides).
3. Phase 3: Permissionless Fail-Closed Validation, 3-Way Mirror Promotion (root, accepted,
   workspace), Native Binding Verification, and Live Health Activation with 100% atomic rollback.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import gzip
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.request import urlopen
import uuid
from zoneinfo import ZoneInfo

from . import ai_delegation as _ai_delegation_mod
from .ai_delegation import decode, file_lock, invoke, read as read_json_safe
from .codex_model_synthesizer import is_provider_circuit_open, record_provider_cli_outcome
from .domain import parse_time, utcnow
from .io_utils import atomic_bytes, atomic_json
from .native_test_protocol import COPY_SOURCE, PINNED, PROTECTED_ADDITIONS, _bindings
from .providers import DATA
from .verbose_logger import ensure_adequate_nofile_limit, get_verbose_logger, setup_verbose_logging, trace_scope
from .verbose_logger import trace_swallowed

log = logging.getLogger(__name__)

BUDAPEST_TZ = ZoneInfo("Europe/Budapest")
DEFAULT_HOUR_BP = 4
DEFAULT_MINUTE_BP = 15
WAL_CHECKPOINT_THRESHOLD_BYTES = 32 * 1024 * 1024  # 32 MiB
MAX_LOG_TAIL_BYTES = 256 * 1024
MAX_SYNTHESIS_ATTEMPTS_PER_RUN = 10
MIN_SELF_CORRECTION_ROUNDS_PER_FINDING = 2  # 1 initial + at least 2 self-correction rounds = 3 tries/finding
MAX_INTRADAY_CONTINUATIONS = 2
PROVIDER_WATERFALL: Tuple[str, ...] = ("agy", "codex", "claude", "grok")

MANDATORY_REGRESSION_TESTS: Tuple[str, ...] = (
    "tests/test_native_test_protocol.py",
    "tests/test_governance.py",
    "tests/test_portfolio_invariants.py",
    "tests/test_autonomous_rsi_engine.py",
)

EXPANSION_INCUBATING_LEAGUES = frozenset({"LALIGA", "BUNDESLIGA", "SERIEA", "CHALLENGER"})

OFF_LIMITS_PATHS = (
    frozenset(PINNED.keys())
    | {COPY_SOURCE}
    | frozenset(PROTECTED_ADDITIONS)
    | {"src/betting_engine/development.py"}
)

_ORIGINAL_INVOKE = _ai_delegation_mod.invoke

# Programmatic Zero-Anchoring Guard (User Directive 2026-11-04 & Commandment 10):
# Rejects any prompt that anchors the model with statistical distribution names,
# named formula candidates, parenthetical buzzword menus, or exemplar cues.
_FORBIDDEN_ANCHOR_RULES: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("distribution_anchor:negative_binomial", re.compile(r"\bnegative[\s\-]+binomial\b", re.I)),
    ("distribution_anchor:copula", re.compile(r"\bcopulas?\b", re.I)),
    ("method_anchor:bayesian_shrinkage", re.compile(r"\bbayesian[\s\-]+shrinkage\b", re.I)),
    ("method_anchor:renewal_hazards", re.compile(r"\brenewal[\s\-]+hazards?\b", re.I)),
    ("model_anchor:dixon_coles", re.compile(r"\bdixon[\s\-]+coles\b", re.I)),
    ("distribution_anchor:skellam", re.compile(r"\bskellam\b", re.I)),
    ("distribution_anchor:weibull", re.compile(r"\bweibull\b", re.I)),
    ("distribution_anchor:poisson_gamma", re.compile(r"\bpoisson[\s\-]+gamma\b", re.I)),
    ("method_anchor:kalman_filter", re.compile(r"\bkalman[\s\-]+(?:filter|rating)\b", re.I)),
    ("method_anchor:ornstein_uhlenbeck", re.compile(r"\bornstein[\s\-]+uhlenbeck\b", re.I)),
    ("model_anchor:bradley_terry", re.compile(r"\bbradley[\s\-]+terry\b", re.I)),
    ("model_anchor:plackett_luce", re.compile(r"\bplackett[\s\-]+luce\b", re.I)),
    ("exemplar_cue:pl_dot", re.compile(r"(?:^|[\s(\[{,;:])pl\.", re.I)),
    ("exemplar_cue:e_g", re.compile(r"(?:^|[\s(\[{,;:])e\.g\.", re.I)),
    ("exemplar_cue:i_e", re.compile(r"(?:^|[\s(\[{,;:])i\.e\.", re.I)),
    ("exemplar_cue:such_as", re.compile(r"\bsuch\s+as\b", re.I)),
    ("exemplar_cue:for_example", re.compile(r"\bfor\s+(?:example|instance)\b", re.I)),
    ("recipe_menu_override", re.compile(r"\b(?:choose|select|pick)\s+one\s+of\s+the\s+following\b", re.I)),
)

_TRANSIENT_JOB_MARKERS: Tuple[str, ...] = (
    "capacity_busy",
    "cadence_wait",
    "cooldown",
    "rate limit",
    "quota",
    "429",
    "circuit_open",
    "lock busy",
    "timed out",
    "timeout",
    "source generation changed",
    "worker restarted",
)

_PAYLOAD_MARKER = "\nTELEMETRY_AND_SOURCE_PAYLOAD:\n"
_VERBATIM_TELEMETRY_KEYS = frozenset({
    "location",
    "exception",
    "error",
    "errors",
    "message",
    "samples",
    "sample",
    "detail",
    "path",
    "target_paths",
    "off_limits_paths",
})


def _strip_verbatim_source_and_logs_for_anchor_check(prompt: str) -> str:
    """Strips only verbatim disk source-window code and raw runtime exception text when scanning structured RSI prompts.

    All authored prompt instructions, schema directives, hard_system_invariants, and non-verbatim finding fields
    remain 100% subject to _FORBIDDEN_ANCHOR_RULES.
    """
    if _PAYLOAD_MARKER not in prompt:
        return prompt
    header, raw_json = prompt.split(_PAYLOAD_MARKER, 1)
    try:
        payload = json.loads(raw_json)
    except ValueError:
        return prompt
    if not isinstance(payload, dict):
        return prompt

    sanitized: Dict[str, Any] = {}
    for top_k, top_v in payload.items():
        if top_k == "source_windows" and isinstance(top_v, list):
            clean_wins = []
            for win in top_v:
                if isinstance(win, dict):
                    clean_wins.append({
                        k: (
                            "<verbatim_source_window>"
                            if k in ("content", "path", "module_imports_header")
                            else v
                        )
                        for k, v in win.items()
                    })
            sanitized[top_k] = clean_wins
        elif top_k in ("prior_attempt_feedback", "recent_rsi_history"):
            sanitized[top_k] = "<verbatim_runtime_telemetry>"
        elif top_k == "empirical_finding" and isinstance(top_v, dict):
            sanitized[top_k] = {
                k: ("<verbatim_runtime_telemetry>" if k in _VERBATIM_TELEMETRY_KEYS else v)
                for k, v in top_v.items()
            }
        elif top_k == "editable_module_catalog" and isinstance(top_v, list):
            sanitized[top_k] = [
                {
                    k: ("<verbatim_module_doc>" if k in ("docstring_head", "path") else v)
                    for k, v in item.items()
                }
                if isinstance(item, dict)
                else item
                for item in top_v
            ]
        elif top_k == "holistic_telemetry" and isinstance(top_v, dict):
            sanitized[top_k] = {
                k: (
                    "<verbatim_runtime_telemetry>"
                    if k in ("degraded_components", "guard_failure_clusters", "ledger_replay_audit", "already_detected_codes")
                    else v
                )
                for k, v in top_v.items()
            }
        elif top_k == "hard_system_invariants" and isinstance(top_v, dict):
            sanitized[top_k] = {
                k: ("<verbatim_paths>" if k == "off_limits_paths" else v)
                for k, v in top_v.items()
            }
        else:
            sanitized[top_k] = top_v
    return header + _PAYLOAD_MARKER + json.dumps(sanitized, sort_keys=True)


def verify_zero_prompt_anchoring(prompt: str) -> Tuple[bool, List[str]]:
    """Programmatically verifies that an AI prompt contains zero anchored recipes or exemplars."""
    if not isinstance(prompt, str) or not prompt.strip():
        return False, ["empty_or_non_string_prompt"]
    scannable = _strip_verbatim_source_and_logs_for_anchor_check(prompt)
    violations: List[str] = []
    for code, pattern in _FORBIDDEN_ANCHOR_RULES:
        match = pattern.search(scannable)
        if match:
            violations.append(f"{code}:{match.group(0).strip()}")
    return len(violations) == 0, violations


def build_first_principles_rsi_prompt(
    finding: Dict[str, Any],
    source_windows: List[Dict[str, Any]],
    invariants: Optional[Dict[str, Any]] = None,
    *,
    prior_attempt_feedback: Optional[Dict[str, Any]] = None,
    recent_rsi_history: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Constructs a pure empirical telemetry + AST source-window prompt with zero solution anchoring."""
    default_invariants = {
        "stake_bounds_usd": [0.50, 8.00],
        "daily_risk_limit": None,
        "minimum_daily_funded_picks_budapest": 100,
        "minimum_weekly_portfolio_roi_pct": 10.0,
        "immutable_tables_and_dbs": [
            "bets",
            "system_decisions",
            "bet_outcomes",
            "data/shadow_evidence.sqlite3",
        ],
        "off_limits_paths": sorted(OFF_LIMITS_PATHS),
        "existing_tests_immutable": True,
        "allowed_new_test_glob": "tests/test_rsi_auto_*.py",
    }
    merged_invariants = {**default_invariants, **(invariants or {})}
    payload: Dict[str, Any] = {
        "empirical_finding": finding,
        "source_windows": source_windows,
        "hard_system_invariants": merged_invariants,
    }
    if prior_attempt_feedback:
        payload["prior_attempt_feedback"] = prior_attempt_feedback
    if recent_rsi_history:
        payload["recent_rsi_history"] = recent_rsi_history

    prompt = (
        "ROLE: Autonomous First-Principles Systems & Quantitative Repair Synthesizer.\n"
        "TASK: Deduce the exact causal root cause from empirical_finding and source_windows, "
        "and synthesize a minimal deterministic code repair from first principles.\n"
        "REASONING PROTOCOL:\n"
        "1. Trace the exact execution path, data types, and mathematical invariants from input state to observed failure.\n"
        "2. Inspect module_imports_header and full enclosing function/class bodies in source_windows to preserve all caller contracts.\n"
        "3. If prior_attempt_feedback is present, diagnose why the previous candidate failed validation and resolve that exact failure.\n"
        "4. Include an independent, non-tautological regression test under tests/test_rsi_auto_<name>.py when testable invariants apply.\n"
        "CONSTRAINTS:\n"
        "1. Respect every constraint in hard_system_invariants.\n"
        "2. Never modify off_limits_paths, SQLite databases, or any existing file under tests/.\n"
        "3. New regression tests, if included, must use a new file path matching tests/test_rsi_auto_<name>.py "
        "with target_code set to an empty string.\n"
        "4. Every edit to an existing file must specify exact contiguous target_code present in source_windows "
        "and its complete drop-in replacement_code.\n"
        "OUTPUT SCHEMA: Return ONLY a single valid JSON object with exact keys:\n"
        '{"causal_mechanism": "<step-by-step execution trace causing the anomaly>", '
        '"invariant_check": "<verification of boundary conditions, callers, and system invariants>", '
        '"root_cause": "<concise factual root cause>", '
        '"edits": [{"path": "<repo-relative path>", "target_code": "<exact target>", "replacement_code": "<replacement>"}], '
        '"target_tests": ["<repo-relative pytest file path>"]}\n'
        "TELEMETRY_AND_SOURCE_PAYLOAD:\n"
        + json.dumps(payload, indent=2, sort_keys=True)
    )
    ok, violations = verify_zero_prompt_anchoring(prompt)
    if not ok:
        raise ValueError(f"Constructed RSI prompt violated zero-anchoring policy: {violations}")
    return prompt


def build_open_ended_discovery_prompt(
    holistic_telemetry: Dict[str, Any],
    editable_module_catalog: List[Dict[str, Any]],
    invariants: Optional[Dict[str, Any]] = None,
) -> str:
    """Constructs a zero-anchoring first-principles telemetry-to-code anomaly discovery prompt."""
    default_invariants = {
        "stake_bounds_usd": [0.50, 8.00],
        "daily_risk_limit": None,
        "minimum_daily_funded_picks_budapest": 100,
        "minimum_weekly_portfolio_roi_pct": 10.0,
        "off_limits_paths": sorted(OFF_LIMITS_PATHS),
    }
    merged_invariants = {**default_invariants, **(invariants or {})}
    payload = {
        "holistic_telemetry": holistic_telemetry,
        "editable_module_catalog": editable_module_catalog,
        "hard_system_invariants": merged_invariants,
    }
    prompt = (
        "ROLE: Autonomous First-Principles System Anomaly & Bottleneck Investigator.\n"
        "TASK: Inspect holistic_telemetry and editable_module_catalog from first principles. "
        "Identify latent code defects, silent funnel drops, mathematical inconsistencies, congestions, "
        "or stalls that are NOT already listed in holistic_telemetry.already_detected_codes and ARE "
        "resolvable by deterministic code edits inside editable_module_catalog.\n"
        "CONSTRAINTS:\n"
        "1. Report at most 2 distinct, empirically grounded anomalies backed by numbers in holistic_telemetry.\n"
        "2. Do not propose edits to off_limits_paths or upstream external network outages.\n"
        "3. If no unaddressed code-resolvable anomaly is evidenced by holistic_telemetry, return an empty anomalies list.\n"
        "OUTPUT SCHEMA: Return ONLY a single valid JSON object with exact keys:\n"
        '{"anomalies": [{"code": "<short_snake_case_id>", "observed_evidence": "<factual metrics>", '
        '"hypothesis": "<first-principles root cause hypothesis>", '
        '"target_paths": ["<repo-relative path from editable_module_catalog>"], '
        '"search_tokens": ["<symbol_or_function_token>"]}]}\n'
        "TELEMETRY_AND_SOURCE_PAYLOAD:\n"
        + json.dumps(payload, indent=2, sort_keys=True)
    )
    ok, violations = verify_zero_prompt_anchoring(prompt)
    if not ok:
        raise ValueError(f"Constructed open-ended RSI discovery prompt violated zero-anchoring policy: {violations}")
    return prompt


def _tail_text(path: Path, max_bytes: int = MAX_LOG_TAIL_BYTES) -> str:
    try:
        size = path.stat().st_size
        if size <= 0:
            return ""
        with path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
            raw = fh.read(max_bytes)
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return ""


def _tail_verbose_jsonl_lines(logs_dir: Path, max_bytes: int = MAX_LOG_TAIL_BYTES) -> List[str]:
    """Reads recent lines from verbose_debug.jsonl, falling back to verbose_debug.jsonl.1.gz after rotation."""
    active = logs_dir / "verbose_debug.jsonl"
    lines: List[str] = []
    active_size = active.stat().st_size if active.is_file() else 0
    if active_size < max_bytes // 2:
        gz_backup = logs_dir / "verbose_debug.jsonl.1.gz"
        if gz_backup.is_file():
            try:
                with gzip.open(gz_backup, "rb") as gz_f:
                    raw = gz_f.read()
                if len(raw) > max_bytes:
                    raw = raw[-max_bytes:]
                lines.extend(raw.decode("utf-8", errors="replace").splitlines())
            except OSError as _sw_exc:
                trace_swallowed("autonomous_rsi_engine", "_tail_verbose_jsonl_lines:gz", _sw_exc)
    if active.is_file():
        lines.extend(_tail_text(active, max_bytes=max_bytes).splitlines())
    return lines


def _read_tail_jsonl(path: Path, limit: int = 20) -> List[Dict[str, Any]]:
    if limit <= 0 or not path.is_file():
        return []
    text = _tail_text(path, max_bytes=max(MAX_LOG_TAIL_BYTES, limit * 8192))
    rows: List[Dict[str, Any]] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                rows.append(obj)
        except ValueError as _sw_exc:
            trace_swallowed('autonomous_rsi_engine', '_read_tail_jsonl:L345', _sw_exc)
            continue
    return rows[-limit:]


def get_rsi_status_readonly(root_or_data: Optional[Path] = None, journal_limit: int = 20) -> Dict[str, Any]:
    """Strictly read-only status & journal reader (R38 compliant: zero file/DB/lock writes)."""
    base = Path(root_or_data).resolve() if root_or_data is not None else DATA.parent.resolve()
    data_dir = base if base.name == "data" else base / "data"
    rsi_dir = data_dir / "rsi"
    status_path = rsi_dir / "daily_rsi_status.json"
    journal_path = rsi_dir / "daily_rsi_journal.jsonl"
    lock_path = rsi_dir / "daily_rsi.lock"

    status_doc: Dict[str, Any] = {}
    if status_path.is_file():
        try:
            loaded = json.loads(status_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                status_doc = loaded
        except (OSError, ValueError):
            status_doc = {"state": "corrupt_status_file"}

    locked = False
    if lock_path.is_file():
        try:
            with lock_path.open("r") as fh:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    locked = True
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            locked = False

    now_utc = utcnow()
    now_bp = now_utc.astimezone(BUDAPEST_TZ)
    today_bp = now_bp.strftime("%Y-%m-%d")
    completed_today = status_doc.get("last_completed_budapest_date") == today_bp
    target_h = int(status_doc.get("target_hour_bp", DEFAULT_HOUR_BP))
    target_m = int(status_doc.get("target_minute_bp", DEFAULT_MINUTE_BP))
    due_today = (not completed_today) and ((now_bp.hour, now_bp.minute) >= (target_h, target_m))

    journal_entries = _read_tail_jsonl(journal_path, limit=journal_limit)

    return {
        "state": "running" if locked else (status_doc.get("state") or ("completed_today" if completed_today else "idle")),
        "running": locked,
        "budapest_today": today_bp,
        "budapest_now": now_bp.isoformat(),
        "completed_today": completed_today,
        "due_today": due_today,
        "target_schedule_budapest": f"{target_h:02d}:{target_m:02d}",
        "last_completed_budapest_date": status_doc.get("last_completed_budapest_date"),
        "last_run_at": status_doc.get("last_run_at"),
        "last_cycle_id": status_doc.get("last_cycle_id"),
        "status": status_doc,
        "recent_journal": journal_entries,
    }


def _extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    if not text or not isinstance(text, str):
        return None
    cleaned = text.strip()
    fence_matches = re.findall(r"```(?:json)?\s*\n(.*?)\n```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    candidates = [*fence_matches, cleaned]
    for cand in candidates:
        s = cand.strip()
        if not s:
            continue
        try:
            parsed = json.loads(s)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            start = s.find("{")
            end = s.rfind("}")
            if 0 <= start < end:
                try:
                    parsed = json.loads(s[start : end + 1])
                    if isinstance(parsed, dict):
                        return parsed
                except ValueError as _sw_exc:
                    trace_swallowed('autonomous_rsi_engine', '_extract_json_object:L429', _sw_exc)
                    continue
    return None


class AutonomousRSIEngine:
    """Autonomous Daily Zero-Anchoring Permissionless RSI Engine."""

    def __init__(
        self,
        root: Optional[Path] = None,
        *,
        target_hour_bp: int = DEFAULT_HOUR_BP,
        target_minute_bp: int = DEFAULT_MINUTE_BP,
        ai_runner: Optional[Callable[..., Dict[str, Any]]] = None,
    ) -> None:
        resolved = Path(root).resolve() if root is not None else DATA.parent.resolve()
        if resolved.name == "data" and (resolved.parent / "src").exists():
            resolved = resolved.parent
        self.root = resolved
        self.data_dir = self.root / "data"
        self.rsi_dir = self.data_dir / "rsi"
        self.status_path = self.rsi_dir / "daily_rsi_status.json"
        self.journal_path = self.rsi_dir / "daily_rsi_journal.jsonl"
        self.lock_path = self.rsi_dir / "daily_rsi.lock"
        self.backups_dir = self.rsi_dir / "backups"
        self.wip_dir = self.rsi_dir / "wip_candidates"
        self.target_hour_bp = int(target_hour_bp)
        self.target_minute_bp = int(target_minute_bp)
        self.ai_runner = ai_runner
        ensure_adequate_nofile_limit()

    def _read_status(self) -> Dict[str, Any]:
        if not self.status_path.is_file():
            return {}
        try:
            obj = json.loads(self.status_path.read_text(encoding="utf-8"))
            return obj if isinstance(obj, dict) else {}
        except (OSError, ValueError):
            return {}

    def is_locked(self) -> bool:
        if not self.lock_path.is_file():
            return False
        try:
            with self.lock_path.open("r") as fh:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    return False
        except OSError:
            return False

    @contextmanager
    def _acquire_daily_lock(self):
        self.rsi_dir.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError as _sw_exc:
                    trace_swallowed('autonomous_rsi_engine', '_acquire_daily_lock:L499', _sw_exc)

    def _wip_path_for_finding(self, finding_code: str) -> Path:
        raw = str(finding_code or "unknown").strip()
        slug = re.sub(r"[^a-zA-Z0-9_.-]+", "_", raw).strip("_")[:72] or "finding"
        short_hash = _ai_delegation_mod.digest(raw)[:8]
        return self.wip_dir / f"{slug}_{short_hash}.json"

    def _load_wip_dossier(self, finding_code: str) -> Optional[Dict[str, Any]]:
        if not finding_code:
            return None
        path = self._wip_path_for_finding(finding_code)
        if not path.is_file():
            return None
        doc = read_json_safe(path, {})
        if isinstance(doc, dict) and doc.get("state") == "unresolved_wip" and doc.get("attempts"):
            return doc
        return None

    def _save_wip_attempt(
        self,
        finding_code: str,
        cycle_id: str,
        provider: Optional[str],
        patch: Dict[str, Any],
        failure_reason: str,
    ) -> str:
        """Persists failed candidate code, causal diagnosis, and test output so R&D work is never lost."""
        self.wip_dir.mkdir(parents=True, exist_ok=True)
        path = self._wip_path_for_finding(finding_code)
        existing = read_json_safe(path, {})
        prev_attempts = list(existing.get("attempts") or []) if isinstance(existing, dict) else []
        attempt_entry = {
            "attempt_index": int(existing.get("total_attempts") or len(prev_attempts)) + 1,
            "cycle_id": cycle_id,
            "saved_at": utcnow().isoformat(),
            "provider": provider,
            "causal_mechanism": patch.get("causal_mechanism"),
            "invariant_check": patch.get("invariant_check"),
            "root_cause": patch.get("root_cause"),
            "edits": patch.get("edits"),
            "target_tests": patch.get("target_tests"),
            "validation_failure_reason": str(failure_reason or "")[:2000],
        }
        updated = {
            "finding_code": finding_code,
            "state": "unresolved_wip",
            "total_attempts": attempt_entry["attempt_index"],
            "updated_at": attempt_entry["saved_at"],
            "attempts": [*prev_attempts[-3:], attempt_entry],
        }
        atomic_json(path, updated)
        return str(path)

    def _mark_wip_resolved(self, finding_code: str, cycle_id: str, modified_files: List[str]) -> None:
        if not finding_code:
            return
        path = self._wip_path_for_finding(finding_code)
        if not path.is_file():
            return
        existing = read_json_safe(path, {})
        if isinstance(existing, dict):
            existing["state"] = "resolved_and_promoted"
            existing["resolved_in_cycle"] = cycle_id
            existing["resolved_at"] = utcnow().isoformat()
            existing["promoted_files"] = modified_files
            atomic_json(path, existing)

    def _has_emergency_congestion(self, now_dt: datetime) -> bool:
        """Fast (<10ms) read-only check for live congestion/flood that should wake RSI intraday."""
        eng_db = self.data_dir / "engine.sqlite3"
        if eng_db.is_file():
            try:
                with closing(sqlite3.connect(f"file:{eng_db.resolve()}?mode=ro", uri=True, timeout=2.0)) as conn:
                    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    if "learning_jobs" in tables:
                        row = conn.execute(
                            """
                            SELECT COUNT(*) AS cnt FROM learning_jobs
                            WHERE status IN ('queued', 'retry')
                            GROUP BY kind ORDER BY cnt DESC LIMIT 1
                            """
                        ).fetchone()
                        if row and int(row[0] or 0) >= 100:
                            return True
            except Exception as _sw_exc:
                trace_swallowed("autonomous_rsi_engine", "_has_emergency_congestion:db", _sw_exc)
        sc_path = self.data_dir / "shadow_capture.json"
        if sc_path.is_file():
            sc_doc = read_json_safe(sc_path, {})
            if isinstance(sc_doc, dict) and sc_doc.get("state") == "attention_required" and int(sc_doc.get("rejected") or 0) >= 100:
                ts_raw = sc_doc.get("checked_at")
                try:
                    if not ts_raw or (now_dt - parse_time(str(ts_raw))).total_seconds() <= 86400:
                        return True
                except (TypeError, ValueError):
                    return True
        return False

    def is_due_today(self, now: Optional[datetime] = None, *, force: bool = False) -> bool:
        """Checks whether today's Europe/Budapest daily RSI sweep, WIP continuation, or emergency congestion wake is due."""
        if force:
            return True
        now_dt = now or utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        now_bp = now_dt.astimezone(BUDAPEST_TZ)
        today_bp_str = now_bp.strftime("%Y-%m-%d")
        status = self._read_status()
        if status.get("last_completed_budapest_date") == today_bp_str:
            cont = status.get("pending_continuation")
            cont_count = int(cont.get("continuation_count_today") or 0) if isinstance(cont, dict) and cont.get("budapest_date") == today_bp_str else 0
            if (
                isinstance(cont, dict)
                and cont.get("budapest_date") == today_bp_str
                and cont.get("unresolved_codes")
                and cont_count < MAX_INTRADAY_CONTINUATIONS
                and cont.get("next_continuation_at")
            ):
                try:
                    if now_dt >= parse_time(str(cont["next_continuation_at"])):
                        return True
                except (TypeError, ValueError):
                    return False
            # Emergency intraday wake on severe live congestion/queue flood (min 2h cooldown, bounded intraday budget)
            if cont_count < MAX_INTRADAY_CONTINUATIONS:
                last_run_raw = status.get("last_run_at")
                cooldown_ok = True
                if last_run_raw:
                    try:
                        cooldown_ok = (now_dt - parse_time(str(last_run_raw))).total_seconds() >= 7200.0
                    except (TypeError, ValueError):
                        cooldown_ok = False
                if cooldown_ok and self._has_emergency_congestion(now_dt):
                    return True
            return False
        return (now_bp.hour, now_bp.minute) >= (self.target_hour_bp, self.target_minute_bp)

    def _append_journal(self, record: Dict[str, Any]) -> None:
        self.rsi_dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, sort_keys=True) + "\n"
        fd = os.open(str(self.journal_path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)

    def _load_latest_publication_offline(self, allow_http_fallback: bool = False) -> Dict[str, Any]:
        eng_db = self.data_dir / "engine.sqlite3"
        if eng_db.is_file():
            try:
                from .storage import decode_publication
                with closing(sqlite3.connect(f"file:{eng_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                    row = conn.execute("SELECT id, payload FROM publications ORDER BY id DESC LIMIT 1").fetchone()
                    if row and row[1] is not None:
                        decoded = decode_publication(row[1])
                        if isinstance(decoded, dict):
                            return {**decoded, "version": row[0]}
            except Exception as exc:
                log.debug("Offline publication read warning: %s", exc)
        if allow_http_fallback and "PYTEST_CURRENT_TEST" not in os.environ:
            try:
                with urlopen("http://127.0.0.1:8765/api/dashboard", timeout=3) as resp:
                    data = json.load(resp)
                    if isinstance(data, dict):
                        return data
            except Exception as _sw_exc:
                trace_swallowed('autonomous_rsi_engine', '_load_latest_publication_offline:L624', _sw_exc)
        return {}

    def _scan_pillar1_errors(
        self,
        pub: Dict[str, Any],
        now_dt: datetime,
        allow_http_fallback: bool = False,
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        cutoff_24h = now_dt - timedelta(hours=24)
        logs_dir = self.data_dir / "logs"
        log_tracebacks: List[Dict[str, Any]] = []
        seen_tb_sigs = Counter()

        if logs_dir.is_dir():
            for log_file in sorted(logs_dir.glob("*.log")):
                try:
                    mtime = datetime.fromtimestamp(log_file.stat().st_mtime, tz=timezone.utc)
                except OSError as _sw_exc:
                    trace_swallowed('autonomous_rsi_engine', '_scan_pillar1_errors:L643', _sw_exc)
                    continue
                if mtime < cutoff_24h:
                    continue
                tail = _tail_text(log_file)
                if "Traceback (most recent call last):" not in tail:
                    continue
                chunks = tail.split("Traceback (most recent call last):")
                latest_seen_ts: Optional[datetime] = None
                ts_pattern = re.compile(
                    r"(20\d{2}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)"
                )

                def _advance_ts(segment_txt: str, prev_ts: Optional[datetime]) -> Optional[datetime]:
                    found = ts_pattern.findall(segment_txt)
                    if not found:
                        return prev_ts
                    raw_last = found[-1].strip()
                    if " " in raw_last and "T" not in raw_last:
                        raw_last = raw_last.replace(" ", "T", 1)
                    if not raw_last.endswith("Z") and "+" not in raw_last[10:] and "-" not in raw_last[10:]:
                        raw_last += "Z"
                    try:
                        return parse_time(raw_last)
                    except Exception:
                        return prev_ts

                latest_seen_ts = _advance_ts(chunks[0], latest_seen_ts)
                for chunk in chunks[1:]:
                    tb_ts = latest_seen_ts
                    latest_seen_ts = _advance_ts(chunk, latest_seen_ts)
                    if tb_ts is not None and tb_ts < cutoff_24h:
                        continue
                    frame_lines: List[str] = []
                    exc_line = ""
                    for raw_ln in chunk.splitlines():
                        stripped = raw_ln.strip()
                        if not stripped:
                            continue
                        if raw_ln[:1].isspace():
                            if stripped.startswith('File "'):
                                frame_lines.append(stripped)
                            continue
                        if not frame_lines:
                            break
                        if stripped.startswith((
                            "--- Logging error ---",
                            "Call stack:",
                            "===",
                            "During handling of the above exception",
                            "The above exception was the direct cause",
                            "INFO:",
                            "WARNING:",
                            "DEBUG:",
                        )):
                            break
                        exc_line = stripped[:240]
                        break
                    if not frame_lines or not exc_line:
                        continue
                    loc_line = frame_lines[-1][:240]
                    repo_rel: Optional[str] = None
                    repo_lineno: Optional[int] = None
                    for fln in reversed(frame_lines):
                        m_f = re.match(r'^File "([^"]+)", line (\d+)', fln)
                        if not m_f:
                            continue
                        raw_fp, raw_lno = m_f.group(1), int(m_f.group(2))
                        cand_p = Path(raw_fp)
                        if not cand_p.is_absolute():
                            cand_p = (self.root / cand_p).resolve()
                        else:
                            cand_p = cand_p.resolve()
                        if cand_p.is_relative_to(self.root):
                            rel_cand = cand_p.relative_to(self.root).as_posix()
                            if rel_cand.startswith(("src/", "scripts/")):
                                repo_rel = rel_cand
                                repo_lineno = raw_lno
                                break
                    sig = f"{log_file.name}|{loc_line}|{exc_line}"
                    seen_tb_sigs[sig] += 1
                    if seen_tb_sigs[sig] == 1:
                        tb_entry: Dict[str, Any] = {
                            "log_file": log_file.name,
                            "location": loc_line,
                            "exception": exc_line,
                        }
                        if repo_rel:
                            tb_entry["repo_path"] = repo_rel
                            tb_entry["lineno"] = repo_lineno
                        log_tracebacks.append(tb_entry)
            for item in log_tracebacks:
                if "log_file" in item:
                    sig = f"{item['log_file']}|{item['location']}|{item['exception']}"
                    item["occurrences_in_tail"] = seen_tb_sigs[sig]

            verbose_lines = _tail_verbose_jsonl_lines(logs_dir)
            swallowed_counts: Counter[str] = Counter()
            swallowed_samples: Dict[str, Dict[str, Any]] = {}
            failed_or_slow_stages: List[Dict[str, Any]] = []
            if verbose_lines:
                verbose_err_counts: Counter[str] = Counter()
                verbose_samples: Dict[str, Dict[str, Any]] = {}
                for line in verbose_lines:
                    s = line.strip()
                    if not s.startswith("{"):
                        continue
                    try:
                        rec = json.loads(s)
                    except ValueError as _sw_exc:
                        trace_swallowed('autonomous_rsi_engine', '_scan_pillar1_errors:L750', _sw_exc)
                        continue
                    ts_raw = rec.get("timestamp")
                    if ts_raw:
                        try:
                            if parse_time(str(ts_raw)) < cutoff_24h:
                                continue
                        except (ValueError, TypeError) as _sw_exc:
                            trace_swallowed('autonomous_rsi_engine', '_scan_pillar1_errors:L762', _sw_exc)
                    ev_type = str(rec.get("event_type") or "")
                    qdata = rec.get("quant_data") if isinstance(rec.get("quant_data"), dict) else {}
                    if ev_type == "swallowed_exception":
                        sw_key = f"{rec.get('component') or rec.get('module')}:{qdata.get('context')}:{qdata.get('exception_type')}"
                        swallowed_counts[sw_key] += 1
                        swallowed_samples.setdefault(
                            sw_key,
                            {
                                "component": rec.get("component") or rec.get("module"),
                                "context": qdata.get("context"),
                                "exception_type": qdata.get("exception_type"),
                                "exception_message": str(qdata.get("exception_message") or "")[:180],
                                "trace_id": rec.get("trace_id"),
                                "cycle_id": rec.get("cycle_id"),
                            },
                        )
                        continue
                    if ev_type == "stage_trace":
                        st_status = str(qdata.get("status") or "")
                        dur_ms = qdata.get("duration_ms")
                        if st_status == "failed" or (isinstance(dur_ms, (int, float)) and dur_ms >= 30000.0):
                            failed_or_slow_stages.append({
                                "component": rec.get("component") or rec.get("module"),
                                "stage": qdata.get("stage"),
                                "status": st_status,
                                "duration_ms": dur_ms,
                                "trace_id": rec.get("trace_id"),
                                "cycle_id": rec.get("cycle_id"),
                                "job_id": rec.get("job_id"),
                            })
                        continue
                    lvl = str(rec.get("level") or "").upper()
                    msg = str(rec.get("message") or "")
                    exc_txt = str(rec.get("exc_info") or rec.get("exception") or "")
                    if lvl not in ("ERROR", "CRITICAL") and "Traceback" not in exc_txt and "Traceback" not in msg:
                        continue
                    key = f"{rec.get('module', 'unknown')}:{rec.get('func', 'unknown')}:{msg[:140]}"
                    verbose_err_counts[key] += 1
                    verbose_samples.setdefault(
                        key,
                        {
                            "module": rec.get("module"),
                            "func": rec.get("func"),
                            "lineno": rec.get("lineno"),
                            "message": msg[:240],
                            "trace_id": rec.get("trace_id"),
                            "cycle_id": rec.get("cycle_id"),
                            "job_id": rec.get("job_id"),
                        },
                    )
                for key, cnt in verbose_err_counts.most_common(15):
                    sample = dict(verbose_samples[key], count=cnt, source="verbose_debug.jsonl")
                    log_tracebacks.append(sample)
        else:
            swallowed_counts = Counter()
            swallowed_samples = {}
            failed_or_slow_stages = []

        shadow_capture_summary: Dict[str, Any] = {}
        sc_path = self.data_dir / "shadow_capture.json"
        if sc_path.is_file():
            sc_doc = read_json_safe(sc_path, {})
            if isinstance(sc_doc, dict):
                sc_reasons: Counter[str] = Counter()
                for tr in sc_doc.get("trials") or []:
                    if isinstance(tr, dict):
                        for rej in tr.get("rejected") or []:
                            if isinstance(rej, dict):
                                sc_reasons[str(rej.get("reason") or "unknown")] += 1
                shadow_capture_summary = {
                    "state": sc_doc.get("state"),
                    "checked_at": sc_doc.get("checked_at"),
                    "accepted": int(sc_doc.get("accepted") or 0),
                    "duplicates": int(sc_doc.get("duplicates") or 0),
                    "rejected": int(sc_doc.get("rejected") or 0),
                    "rejection_reasons": dict(sc_reasons.most_common(10)),
                }

        status = pub.get("status") if isinstance(pub.get("status"), dict) else {}
        guard = (status.get("governance") or {}).get("guard") or {}
        guard_clusters: Counter[str] = Counter()
        guard_samples: Dict[str, Dict[str, Any]] = {}
        for f in guard.get("failures") or []:
            if not isinstance(f, dict):
                continue
            errs = f.get("errors") or f.get("reasons") or ([f["reason"]] if f.get("reason") else [])
            for code in errs:
                if not code:
                    continue
                code_s = str(code)
                guard_clusters[code_s] += 1
                guard_samples.setdefault(
                    code_s,
                    {"tip_id": f.get("tip_id") or f.get("id"), "game_id": f.get("game_id"), "league": f.get("league")},
                )

        forecast_errors = list(status.get("errors") or [])[:25]
        model_load_errors = dict(status.get("model_load_errors") or {})
        segment_errors = {**(status.get("segment_errors") or {}), **(status.get("period_errors") or {})}

        degraded_components: List[Dict[str, Any]] = []
        comp_payload: Optional[Dict[str, Any]] = None
        if allow_http_fallback and "PYTEST_CURRENT_TEST" not in os.environ:
            try:
                with urlopen("http://127.0.0.1:8765/api/component-health", timeout=2) as resp:
                    comp_payload = json.load(resp)
            except Exception:
                comp_payload = None
        if comp_payload is None and pub:
            try:
                from .component_health import audit_components
                comp_payload = audit_components(
                    pub,
                    read_json_safe(self.data_dir / "learning_worker.json", {}),
                    read_json_safe(self.data_dir / "market_catalog/latest.json", {}),
                    read_json_safe(self.data_dir / "research/catalog.json", {}),
                    now=now_dt,
                    closing=read_json_safe(self.data_dir / "closing_capture.json", None)
                    if (self.data_dir / "closing_capture.json").is_file()
                    else None,
                )
            except Exception as exc:
                log.debug("Offline component_health audit warning: %s", exc)

        for chk in (comp_payload or {}).get("checks") or []:
            if isinstance(chk, dict) and chk.get("state") in (
                "degraded",
                "stale",
                "missing",
                "failed",
                "needs_implementation",
            ):
                degraded_components.append({
                    "component": chk.get("component"),
                    "state": chk.get("state"),
                    "detail": str(chk.get("detail") or "")[:240],
                })

        learning_job_exceptions: List[Dict[str, Any]] = []
        eng_db = self.data_dir / "engine.sqlite3"
        if eng_db.is_file():
            try:
                with closing(sqlite3.connect(f"file:{eng_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    if "learning_jobs" in tables:
                        cols = {r[1] for r in conn.execute("PRAGMA table_info(learning_jobs)").fetchall()}
                        err_col = "last_error" if "last_error" in cols else ("error" if "error" in cols else None)
                        ts_col = "updated_at" if "updated_at" in cols else ("created_at" if "created_at" in cols else None)
                        if err_col:
                            q = f"SELECT id, kind, status, {err_col}" + (f", {ts_col}" if ts_col else ", NULL") + (
                                f" FROM learning_jobs WHERE {err_col} IS NOT NULL AND {err_col} != '' ORDER BY id DESC LIMIT 100"
                            )
                            for jid, jkind, jstat, jerr, jts in conn.execute(q).fetchall():
                                if str(jstat or "").lower() in ("superseded", "completed", "resolved"):
                                    continue
                                err_str = str(jerr or "")
                                if any(m in err_str.lower() for m in _TRANSIENT_JOB_MARKERS):
                                    continue
                                if jts:
                                    try:
                                        if parse_time(str(jts)) < cutoff_24h:
                                            continue
                                    except (ValueError, TypeError) as _sw_exc:
                                        trace_swallowed('autonomous_rsi_engine', '_scan_pillar1_errors:L863', _sw_exc)
                                learning_job_exceptions.append({
                                    "job_id": jid,
                                    "kind": jkind,
                                    "status": jstat,
                                    "error": err_str[:240],
                                    "updated_at": jts,
                                })
            except Exception as exc:
                log.debug("learning_jobs error scan warning: %s", exc)

        findings: List[Dict[str, Any]] = []
        for tb in log_tracebacks[:10]:
            repo_p = tb.get("repo_path")
            mod_name = tb.get("module")
            if not repo_p and isinstance(mod_name, str) and re.fullmatch(r"[a-zA-Z0-9_]+", mod_name):
                cand_mod = f"src/betting_engine/{mod_name}.py"
                if (self.root / cand_mod).is_file():
                    repo_p = cand_mod
            if repo_p and repo_p not in OFF_LIMITS_PATHS:
                lno = tb.get("lineno")
                t_lines = {repo_p: [int(lno)]} if isinstance(lno, int) and lno > 0 else {}
                findings.append({
                    "pillar": "errors",
                    "code": f"log_traceback:{Path(repo_p).stem}",
                    "location": tb.get("location") or f"{repo_p}:{lno}",
                    "exception": tb.get("exception") or tb.get("message") or "",
                    "func": tb.get("func"),
                    "target_paths": [repo_p],
                    "target_lines": t_lines,
                })

        for code_s, count in guard_clusters.items():
            if code_s == "model_pick_website_route_unconfirmed" or count >= 10:
                # Re-verify against current presentation logic if evaluated_candidates exist in pub
                still_present = True
                if code_s == "model_pick_website_route_unconfirmed" and pub.get("evaluated_candidates"):
                    try:
                        from .presentation import stake_market
                        unconfirmed_non_nhl = [
                            c
                            for c in pub.get("evaluated_candidates", [])
                            if c.get("league") != "NHL"
                            and stake_market(c).get("navigation_status") == "website_tab_unconfirmed"
                        ]
                        if not unconfirmed_non_nhl:
                            still_present = False
                    except Exception as _sw_exc:
                        trace_swallowed('autonomous_rsi_engine', '_scan_pillar1_errors:L911', _sw_exc)
                if still_present and code_s != "composite_market_validation_not_established":
                    findings.append({
                        "pillar": "errors",
                        "code": f"guard_rejection_cluster:{code_s}",
                        "error_code": code_s,
                        "count": count,
                        "sample": guard_samples.get(code_s),
                        "target_paths": ["src/betting_engine/presentation.py", "src/betting_engine/markets.py"],
                    })
        if model_load_errors:
            findings.append({
                "pillar": "errors",
                "code": "model_load_errors",
                "errors": model_load_errors,
                "target_paths": ["src/betting_engine/engine.py", "src/betting_engine/models.py"],
            })
        if forecast_errors:
            findings.append({
                "pillar": "errors",
                "code": "forecast_errors",
                "count": len(forecast_errors),
                "samples": forecast_errors[:5],
                "target_paths": ["src/betting_engine/engine.py", "src/betting_engine/decisions.py"],
            })
        if segment_errors:
            findings.append({
                "pillar": "errors",
                "code": "segment_errors",
                "errors": segment_errors,
                "target_paths": ["src/betting_engine/engine.py", "src/betting_engine/scope_markets.py"],
            })
        if learning_job_exceptions:
            findings.append({
                "pillar": "errors",
                "code": "learning_job_exceptions",
                "count": len(learning_job_exceptions),
                "samples": learning_job_exceptions[:5],
                "target_paths": ["src/betting_engine/learning.py"],
            })

        ledger_replay_audit: Dict[str, Any] = {"checked": 0, "failed": 0, "failures": []}
        if eng_db.is_file() and (self.root / "src/betting_engine/instructions.py").is_file():
            try:
                from .instructions import _original_budget
                with closing(sqlite3.connect(f"file:{eng_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    if "bets" in tables:
                        bet_rows = conn.execute("SELECT id, payload FROM bets ORDER BY rowid DESC LIMIT 30").fetchall()
                        for bid, b_raw in bet_rows:
                            if not b_raw:
                                continue
                            try:
                                b_doc = json.loads(b_raw) if isinstance(b_raw, str) else b_raw
                            except ValueError as _sw_exc:
                                trace_swallowed('autonomous_rsi_engine', '_scan_pillar1_errors:L966', _sw_exc)
                                continue
                            if not isinstance(b_doc, dict) or "sizing" not in b_doc:
                                continue
                            ledger_replay_audit["checked"] += 1
                            try:
                                _original_budget(b_doc)
                            except Exception as rep_exc:
                                ledger_replay_audit["failed"] += 1
                                if len(ledger_replay_audit["failures"]) < 5:
                                    ledger_replay_audit["failures"].append({
                                        "bet_id": str(bid),
                                        "league": b_doc.get("league"),
                                        "market": b_doc.get("market"),
                                        "error": f"{type(rep_exc).__name__}: {str(rep_exc)[:200]}",
                                    })
            except Exception as exc:
                log.debug("Ledger replay audit warning: %s", exc)

        if ledger_replay_audit["failed"] > 0:
            findings.append({
                "pillar": "errors",
                "code": "ledger_replay_drift",
                "checked": ledger_replay_audit["checked"],
                "failed": ledger_replay_audit["failed"],
                "samples": ledger_replay_audit["failures"],
                "target_paths": [
                    "src/betting_engine/instructions.py",
                    "src/betting_engine/outcome_sizing.py",
                ],
            })

        if shadow_capture_summary.get("state") == "attention_required" and int(shadow_capture_summary.get("rejected") or 0) >= 10:
            sc_ts = shadow_capture_summary.get("checked_at")
            sc_recent = True
            if sc_ts:
                try:
                    sc_recent = parse_time(str(sc_ts)) >= cutoff_24h
                except (ValueError, TypeError) as _sw_exc:
                    trace_swallowed("autonomous_rsi_engine", "_scan_pillar1_errors:shadow_capture_ts", _sw_exc)
            if sc_recent:
                findings.append({
                    "pillar": "errors",
                    "code": "shadow_capture_contract_rejections",
                    "rejected": shadow_capture_summary["rejected"],
                    "rejection_reasons": shadow_capture_summary.get("rejection_reasons") or {},
                    "target_paths": [
                        "src/betting_engine/closing_prices.py",
                        "src/betting_engine/scope_markets.py",
                        "src/betting_engine/markets.py",
                    ],
                })

        swallowed_clusters_list = [
            {**swallowed_samples[k], "count": cnt}
            for k, cnt in swallowed_counts.most_common(15)
        ]

        report = {
            "log_tracebacks": log_tracebacks[:25],
            "guard_failure_clusters": [
                {"error_code": k, "count": v, "sample": guard_samples.get(k)}
                for k, v in guard_clusters.most_common(20)
            ],
            "forecast_errors": forecast_errors,
            "model_load_errors": model_load_errors,
            "segment_errors": segment_errors,
            "degraded_components": degraded_components,
            "learning_job_exceptions": learning_job_exceptions[:20],
            "ledger_replay_audit": ledger_replay_audit,
            "swallowed_exception_clusters": swallowed_clusters_list,
            "failed_or_slow_stages": failed_or_slow_stages[-15:],
            "shadow_capture_summary": shadow_capture_summary,
            "issue_count": (
                len(log_tracebacks)
                + len(forecast_errors)
                + len(model_load_errors)
                + len(segment_errors)
                + len(learning_job_exceptions)
                + int(ledger_replay_audit["failed"] > 0)
                + int(shadow_capture_summary.get("state") == "attention_required" and int(shadow_capture_summary.get("rejected") or 0) >= 10)
            ),
        }
        return report, findings

    def _scan_pillar2_holes(
        self,
        pub: Dict[str, Any],
        now_dt: datetime,
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        status = pub.get("status") if isinstance(pub.get("status"), dict) else {}
        league_games = dict(status.get("league_games") or {})
        eval_cands = pub.get("evaluated_candidates") or []
        cand_counts = Counter(c.get("league") for c in eval_cands if isinstance(c, dict) and c.get("league"))
        schedule_counts = dict((pub.get("opportunity_inventory") or {}).get("schedule_counts") or {})
        league_coverage = dict(status.get("league_coverage") or {})

        graduated_by_league: Counter[str] = Counter()
        graduated_keys: set[str] = set()
        try:
            from .shadow_market_incubator import load_graduated_markets
            grad = load_graduated_markets(self.data_dir)
            graduated_keys = set(grad.keys())
            for meta in grad.values():
                if isinstance(meta, dict) and meta.get("league"):
                    graduated_by_league[str(meta["league"])] += 1
        except Exception as _sw_exc:
            trace_swallowed('autonomous_rsi_engine', '_scan_pillar2_holes:L1042', _sw_exc)

        zero_candidate_leagues: List[Dict[str, Any]] = []
        findings: List[Dict[str, Any]] = []

        for lg, games_cnt in sorted(league_games.items()):
            g_n = int(games_cnt or 0)
            c_n = int(cand_counts.get(lg, 0))
            if g_n <= 0 or c_n > 0:
                continue
            lg_cov = league_coverage.get(lg) if isinstance(league_coverage.get(lg), dict) else {}
            mkts_n = int(lg_cov.get("markets") or 0)
            sched_n = schedule_counts.get(lg)
            if lg in EXPANSION_INCUBATING_LEAGUES and graduated_by_league.get(lg, 0) == 0:
                classification = "tier2_incubating_expansion_league"
            elif sched_n == 0 and mkts_n == 0:
                classification = "upstream_zero_posted_fixtures"
            else:
                classification = "unexpected_zero_candidate_drop"

            entry = {
                "league": lg,
                "upcoming_games_72h": g_n,
                "evaluated_candidates": c_n,
                "stake_schedule_count": sched_n,
                "discovered_markets": mkts_n,
                "graduated_segments": graduated_by_league.get(lg, 0),
                "classification": classification,
            }
            zero_candidate_leagues.append(entry)
            if classification == "unexpected_zero_candidate_drop":
                findings.append({
                    "pillar": "holes",
                    "code": f"unexpected_zero_candidates:{lg}",
                    "detail": entry,
                    "target_paths": ["src/betting_engine/markets.py", "src/betting_engine/stake_api.py"],
                })

        # Detect silent mid-funnel chokes where candidates exist on graduated leagues yet 0 survive guard
        exec_recs = pub.get("current_executable") or pub.get("recommendations") or []
        funded_by_lg = Counter(
            r.get("league")
            for r in exec_recs
            if isinstance(r, dict) and r.get("league") and float(r.get("stake") or r.get("amount") or 0.0) > 0.0
        )
        guard_failures = ((status.get("governance") or {}).get("guard") or {}).get("failures") or []
        guard_fail_by_lg = Counter(
            f.get("league") for f in guard_failures if isinstance(f, dict) and f.get("league")
        )
        silent_mid_funnel_chokes: List[Dict[str, Any]] = []
        for lg, c_cnt in sorted(cand_counts.items()):
            g_n = int(league_games.get(lg) or 0)
            lg_cov = league_coverage.get(lg) if isinstance(league_coverage.get(lg), dict) else {}
            mkts_n = int(lg_cov.get("markets") or 0)
            if (
                lg not in EXPANSION_INCUBATING_LEAGUES
                and graduated_by_league.get(lg, 0) > 0
                and g_n >= 4
                and mkts_n >= 12
                and int(c_cnt) >= 15
                and funded_by_lg.get(lg, 0) == 0
                and guard_fail_by_lg.get(lg, 0) >= 5
            ):
                choke_entry = {
                    "league": lg,
                    "upcoming_games_72h": g_n,
                    "discovered_markets": mkts_n,
                    "evaluated_candidates": int(c_cnt),
                    "guard_rejections": int(guard_fail_by_lg.get(lg, 0)),
                    "funded_executable_now": 0,
                }
                silent_mid_funnel_chokes.append(choke_entry)
                findings.append({
                    "pillar": "holes",
                    "code": f"silent_mid_funnel_choke:{lg}",
                    "detail": choke_entry,
                    "target_paths": [
                        "src/betting_engine/decisions.py",
                        "src/betting_engine/presentation.py",
                        "src/betting_engine/governance.py",
                    ],
                })

        # Detect in-season Tier 3 graduated segments blocked to $0.00 stake by stale quarantine aliases
        tier3_zero_stake_blocks: List[Dict[str, Any]] = []
        if eval_cands and graduated_keys:
            try:
                from .contracts import canonical_segment_aliases, split_market
                from .funding_policy import funding_basis, size_recommendation
                from .storage import Store
                live_settings = Store(self.data_dir / "engine.sqlite3").settings() if (self.data_dir / "engine.sqlite3").is_file() else {}
                checked_t3_aliases: set[Tuple[str, str, str]] = set()
                for cand in eval_cands:
                    if not isinstance(cand, dict) or not cand.get("league") or not cand.get("market"):
                        continue
                    c_lg = str(cand["league"]).upper()
                    c_sc, c_base = split_market(str(cand["market"]))
                    t3_key = (c_lg, c_sc, c_base)
                    if t3_key in checked_t3_aliases:
                        continue
                    ev_c = float(cand.get("expected_roi") or -1.0)
                    if ev_c < 0.04:
                        continue
                    al_set = canonical_segment_aliases(c_lg, c_sc, str(cand["market"]))
                    if not (al_set & graduated_keys):
                        continue
                    checked_t3_aliases.add(t3_key)
                    fb_c = funding_basis(cand, live_settings)
                    if fb_c.get("eligible"):
                        sz_c = size_recommendation(cand, live_settings, 1000.0, 0)
                        if float(sz_c.get("amount") or 0.0) <= 0.0:
                            blk = {
                                "league": c_lg,
                                "scope": c_sc,
                                "market": str(cand["market"]),
                                "expected_roi": round(ev_c, 4),
                                "amount": sz_c.get("amount"),
                            }
                            tier3_zero_stake_blocks.append(blk)
                            findings.append({
                                "pillar": "holes",
                                "code": f"regraduated_tier3_zero_stake_block:{c_lg}:{cand['market']}",
                                "detail": blk,
                                "target_paths": [
                                    "src/betting_engine/outcome_sizing.py",
                                    "src/betting_engine/autonomous_roi_governor.py",
                                    "src/betting_engine/shadow_market_incubator.py",
                                    "src/betting_engine/unified_market_universe.py",
                                    "src/betting_engine/contracts.py",
                                ],
                                "search_tokens": ["get_demoted_segments", "canonical_segment_aliases", "quarantine_list"],
                            })
            except Exception as exc_t3:
                log.debug("Tier 3 zero-stake block audit warning: %s", exc_t3)

        # Daily volume progress vs 100 picks/day (Commandment 2)
        ops_progress = (status.get("operations") or {}).get("daily_progress") or status.get("daily_progress") or {}
        today_bp = now_dt.astimezone(BUDAPEST_TZ).strftime("%Y-%m-%d")
        issued_today = int(ops_progress.get("issued", 0) or 0)
        target_daily = int(ops_progress.get("target", status.get("minimum_target", 100)) or 100)
        shortfall = max(0, target_daily - issued_today)
        daily_volume = {
            "budapest_date": ops_progress.get("date") or today_bp,
            "issued": issued_today,
            "target": target_daily,
            "shortfall": shortfall,
            "meets_floor": issued_today >= target_daily,
        }

        # 4-Tier funnel coverage + ripe Tier 2 Crucible graduation candidates + Tier 2/3 alias starvation sensors
        tier1_by_league: Counter[str] = Counter()
        tier2_by_league: Counter[str] = Counter()
        ripe_tier2_segments: List[Dict[str, Any]] = []
        tier2_starved_segments: List[Dict[str, Any]] = []
        false_dormant_alias_evictions: List[Dict[str, Any]] = []
        inc_db = self.data_dir / "shadow_incubator.sqlite3"
        eng_db = self.data_dir / "engine.sqlite3"
        if inc_db.is_file():
            try:
                from .contracts import canonical_segment_aliases, split_market
                from .shadow_market_incubator import get_demoted_segments

                eval_cand_aliases: set[str] = set()
                for cand in eval_cands:
                    if isinstance(cand, dict) and cand.get("league") and cand.get("market"):
                        c_lg = str(cand["league"]).upper()
                        c_sc, c_leaf = split_market(str(cand["market"]))
                        for al_k in canonical_segment_aliases(c_lg, c_sc, c_leaf):
                            if c_leaf in ("home_total", "away_total") and al_k.endswith(("|team_total", ":team_total")):
                                continue
                            eval_cand_aliases.add(al_k)

                open_stake_aliases: set[str] = set()
                if eng_db.is_file():
                    try:
                        with closing(sqlite3.connect(f"file:{eng_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as e_conn:
                            e_tables = {r[0] for r in e_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                            if "system_decisions" in e_tables:
                                for (p_raw,) in e_conn.execute("SELECT payload FROM system_decisions WHERE status = 'open'").fetchall():
                                    try:
                                        p_doc = json.loads(p_raw) if isinstance(p_raw, str) else (p_raw or {})
                                    except ValueError as _sw_exc:
                                        trace_swallowed('autonomous_rsi_engine', '_scan_pillar2_holes:L1224', _sw_exc)
                                        continue
                                    if float(p_doc.get("stake") or 0.0) <= 0.0:
                                        continue
                                    o_lg = str(p_doc.get("league") or "").upper()
                                    o_mkt = str(p_doc.get("market") or "")
                                    if o_lg and o_mkt:
                                        o_sc, o_leaf = split_market(o_mkt)
                                        for al_k in canonical_segment_aliases(o_lg, o_sc, o_leaf):
                                            if o_leaf in ("home_total", "away_total") and al_k.endswith(("|team_total", ":team_total")):
                                                continue
                                            open_stake_aliases.add(al_k)
                    except Exception as _sw_exc:
                        trace_swallowed('autonomous_rsi_engine', '_scan_pillar2_holes:L1236', _sw_exc)

                with closing(sqlite3.connect(f"file:{inc_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    if "demoted_markets" in tables:
                        dm_cols = {r[1] for r in conn.execute("PRAGMA table_info(demoted_markets)").fetchall()}
                        if {"league", "incubation_phase"} <= dm_cols:
                            for lg_val, phase_val, cnt_val in conn.execute(
                                "SELECT league, incubation_phase, COUNT(*) FROM demoted_markets GROUP BY league, incubation_phase"
                            ).fetchall():
                                if phase_val == "incubating_with_new_model":
                                    tier2_by_league[str(lg_val)] += int(cnt_val)
                                else:
                                    tier1_by_league[str(lg_val)] += int(cnt_val)

                        # Detect false 0-bet Dormant Market Evictions contaminating an actively traded canonical sibling
                        if {"segment_key", "league", "scope", "family", "games", "reason"} <= dm_cols and open_stake_aliases:
                            active_demoted_now = get_demoted_segments(self.data_dir)
                            sub_dm_sel = "sub_family" if "sub_family" in dm_cols else "''"
                            for d_sk, d_lg, d_sc, d_fam, d_sub, d_games, d_reason in conn.execute(
                                f"SELECT segment_key, league, scope, family, {sub_dm_sel}, games, reason FROM demoted_markets WHERE COALESCE(games, 0) = 0"
                            ).fetchall():
                                r_txt = str(d_reason or "")
                                if "Dormant Market Eviction" not in r_txt:
                                    continue
                                leaf_d = str(d_sub or d_fam or "").split(":")[-1]
                                if not (d_lg and d_sc and leaf_d):
                                    continue
                                sib_aliases = {
                                    a for a in canonical_segment_aliases(str(d_lg), str(d_sc), leaf_d)
                                    if a != str(d_sk)
                                    and not (leaf_d in ("home_total", "away_total") and a.endswith(("|team_total", ":team_total")))
                                }
                                contaminated = sorted(sib_aliases & open_stake_aliases & active_demoted_now)
                                if contaminated:
                                    ev_item = {
                                        "dormant_segment_key": str(d_sk),
                                        "contaminated_active_siblings": contaminated[:5],
                                        "reason": r_txt[:160],
                                    }
                                    false_dormant_alias_evictions.append(ev_item)
                                    findings.append({
                                        "pillar": "holes",
                                        "code": f"false_dormant_eviction_on_active_alias:{d_sk}",
                                        "detail": ev_item,
                                        "target_paths": [
                                            "src/betting_engine/unified_market_universe.py",
                                            "src/betting_engine/shadow_market_incubator.py",
                                            "src/betting_engine/polymarket_executor.py",
                                        ],
                                        "search_tokens": ["Dormant Market Eviction", "get_demoted_segments", "load_graduated_markets"],
                                    })

                        if "incubated_wagers" in tables and {"segment_key", "league", "scope", "family", "incubated_model_id"} <= dm_cols:
                            iw_cols = {r[1] for r in conn.execute("PRAGMA table_info(incubated_wagers)").fetchall()}
                            if {"league", "scope", "family", "model_id", "status", "pnl", "brier_model", "brier_market"} <= iw_cols:
                                sub_sel = "dm.sub_family" if "sub_family" in dm_cols else "''"
                                iw_sub_expr = "COALESCE(NULLIF(iw.sub_family, ''), iw.family)" if "sub_family" in iw_cols else "iw.family"
                                dm_sub_expr = "COALESCE(NULLIF(dm.sub_family, ''), dm.family)" if "sub_family" in dm_cols else "dm.family"
                                rows = conn.execute(
                                    f"""
                                    SELECT dm.segment_key, dm.league, dm.scope, dm.family, {sub_sel}, dm.incubated_model_id,
                                           COUNT(iw.id) AS n_settled,
                                           COUNT(DISTINCT COALESCE(NULLIF(iw.game_id, ''), NULLIF(iw.fixture_id, ''), iw.id)) AS n_distinct_games,
                                           COALESCE(SUM(iw.pnl), 0.0) AS net_pnl,
                                           COALESCE(AVG(iw.brier_market - iw.brier_model), 0.0) AS delta_brier
                                    FROM demoted_markets dm
                                    JOIN incubated_wagers iw
                                      ON iw.league = dm.league
                                     AND iw.scope = dm.scope
                                     AND iw.model_id = dm.incubated_model_id
                                     AND iw.status IN ('settled', 'won', 'lost')
                                     AND (
                                         iw.family = dm.family
                                         OR (CASE WHEN instr({iw_sub_expr}, ':') > 0 THEN substr({iw_sub_expr}, instr({iw_sub_expr}, ':') + 1) ELSE {iw_sub_expr} END)
                                          = (CASE WHEN instr({dm_sub_expr}, ':') > 0 THEN substr({dm_sub_expr}, instr({dm_sub_expr}, ':') + 1) ELSE {dm_sub_expr} END)
                                     )
                                    WHERE dm.incubation_phase = 'incubating_with_new_model'
                                      AND dm.incubated_model_id IS NOT NULL
                                      AND dm.incubated_model_id != ''
                                    GROUP BY dm.segment_key, dm.league, dm.scope, dm.family, {sub_sel}, dm.incubated_model_id
                                    HAVING COUNT(DISTINCT COALESCE(NULLIF(iw.game_id, ''), NULLIF(iw.fixture_id, ''), iw.id)) >= 25
                                    """
                                ).fetchall()
                                for seg_key, lg_v, sc_v, fam_v, sub_v, mid_v, n_set, n_games, net_pnl, d_brier in rows:
                                    # Virtual wagers use $1.00 unit stake when stake column is absent
                                    roi = float(net_pnl) / float(n_set) if n_set else 0.0
                                    base_tok = str(sub_v or fam_v or "").split(":")[-1]
                                    aliases = canonical_segment_aliases(str(lg_v), str(sc_v), base_tok) if base_tok else set()
                                    already_grad = str(seg_key) in graduated_keys or bool(aliases & graduated_keys)
                                    if roi >= 0.035 and float(d_brier) > 0.0 and not already_grad:
                                        ripe_tier2_segments.append({
                                            "segment_key": seg_key,
                                            "league": lg_v,
                                            "scope": sc_v,
                                            "family": fam_v,
                                            "sub_family": sub_v or None,
                                            "model_id": mid_v,
                                            "n_settled": int(n_set),
                                            "n_distinct_games": int(n_games),
                                            "roi": round(roi, 4),
                                            "delta_brier": round(float(d_brier), 6),
                                        })

                            # Detect Tier 2 capture starvation (live candidates exist in publication, >=36h tenure, yet 0 shadow captures in 36h)
                            if eval_cand_aliases and "captured_at" in iw_cols and ("admitted_to_incubator_at" in dm_cols or "demoted_at" in dm_cols):
                                cutoff_36h = now_dt - timedelta(hours=36)
                                cutoff_36h_iso = cutoff_36h.isoformat()
                                iw_leaf_expr = "COALESCE(NULLIF(sub_family, ''), family)" if "sub_family" in iw_cols else "family"
                                recent_t2_captures: set[Tuple[str, str, str]] = set()
                                for r_lg, r_sc, r_sf in conn.execute(
                                    f"SELECT DISTINCT league, scope, {iw_leaf_expr} FROM incubated_wagers WHERE captured_at >= ? OR status = 'open'",
                                    (cutoff_36h_iso,),
                                ).fetchall():
                                    if r_lg and r_sc and r_sf:
                                        r_leaf = str(r_sf).split(":")[-1]
                                        for al_k in canonical_segment_aliases(str(r_lg).upper(), str(r_sc), r_leaf):
                                            recent_t2_captures.add((str(r_lg).upper(), str(r_sc), al_k))

                                adm_expr = "COALESCE(NULLIF(admitted_to_incubator_at, ''), demoted_at)" if ("admitted_to_incubator_at" in dm_cols and "demoted_at" in dm_cols) else ("admitted_to_incubator_at" if "admitted_to_incubator_at" in dm_cols else "demoted_at")
                                sub_t2_sel = "sub_family" if "sub_family" in dm_cols else "''"
                                checked_starved: set[Tuple[str, str, str]] = set()
                                for t_sk, t_lg, t_sc, t_fam, t_sub, t_mid, t_adm in conn.execute(
                                    f"""
                                    SELECT segment_key, league, scope, family, {sub_t2_sel}, incubated_model_id, {adm_expr}
                                    FROM demoted_markets
                                    WHERE incubation_phase = 'incubating_with_new_model'
                                      AND incubated_model_id IS NOT NULL AND incubated_model_id != ''
                                    """
                                ).fetchall():
                                    if not (t_lg and t_sc and t_adm):
                                        continue
                                    try:
                                        if parse_time(str(t_adm)) > cutoff_36h:
                                            continue
                                    except Exception as _sw_exc:
                                        trace_swallowed('autonomous_rsi_engine', '_scan_pillar2_holes:L1372', _sw_exc)
                                        continue
                                    lg_u = str(t_lg).upper()
                                    sc_s = str(t_sc)
                                    leaf_t = str(t_sub or t_fam or "").split(":")[-1]
                                    if not leaf_t or (lg_u, sc_s, leaf_t) in checked_starved:
                                        continue
                                    t_aliases = {
                                        a for a in canonical_segment_aliases(lg_u, sc_s, leaf_t)
                                        if not (leaf_t in ("home_total", "away_total") and a.endswith(("|team_total", ":team_total")))
                                    }
                                    if not (t_aliases & eval_cand_aliases):
                                        continue
                                    checked_starved.add((lg_u, sc_s, leaf_t))
                                    has_recent_cap = any((lg_u, sc_s, al_k) in recent_t2_captures for al_k in t_aliases)
                                    if not has_recent_cap:
                                        st_item = {
                                            "segment_key": str(t_sk),
                                            "league": lg_u,
                                            "scope": sc_s,
                                            "leaf_market": leaf_t,
                                            "incubated_model_id": str(t_mid),
                                            "admitted_at": str(t_adm),
                                        }
                                        tier2_starved_segments.append(st_item)
                                        if len(tier2_starved_segments) <= 5:
                                            findings.append({
                                                "pillar": "holes",
                                                "code": f"tier2_shadow_capture_starvation:{lg_u}:{sc_s}:{leaf_t}",
                                                "detail": st_item,
                                                "target_paths": [
                                                    "src/betting_engine/shadow_market_incubator.py",
                                                    "src/betting_engine/contracts.py",
                                                    "src/betting_engine/engine.py",
                                                ],
                                                "search_tokens": [
                                                    "incubate_high_probability_candidates",
                                                    "core_challenger",
                                                    "_resolve_tournament_candidates",
                                                ],
                                            })
            except Exception as exc:
                log.debug("Shadow incubator funnel audit warning: %s", exc)

        tier1_starved_core_markets: List[Dict[str, Any]] = []
        if inc_db.is_file() and eng_db.is_file():
            try:
                cutoff_48h_dt = now_dt - timedelta(hours=48)
                cutoff_48h_iso = cutoff_48h_dt.isoformat()
                core_lgs = {"NBA", "NFL", "NHL", "EPL", "UCL", "MLS", "NCAAM", "NCAAW", "NCAAF", "ATP", "WTA"}
                core_subs = {"moneyline", "spreads", "totals", "home_total", "away_total"}
                with closing(sqlite3.connect(f"file:{inc_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as iconn:
                    itables = {r[0] for r in iconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    if "demoted_markets" in itables:
                        idm_cols = {r[1] for r in iconn.execute("PRAGMA table_info(demoted_markets)").fetchall()}
                        if {"segment_key", "league", "scope", "family", "incubation_phase"} <= idm_cols:
                            sub_c = "sub_family" if "sub_family" in idm_cols else "''"
                            dem_c = "demoted_at" if "demoted_at" in idm_cols else "NULL"
                            t1_rows = iconn.execute(
                                f"""
                                SELECT segment_key, league, scope, family, {sub_c}, {dem_c}
                                FROM demoted_markets
                                WHERE incubation_phase = 'research_training'
                                  AND scope = 'full_game'
                                """
                            ).fetchall()
                        else:
                            t1_rows = []
                    else:
                        t1_rows = []

                if t1_rows:
                    recent_synth_rows: List[Tuple[str, str]] = []
                    with closing(sqlite3.connect(f"file:{eng_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as econn:
                        etables = {r[0] for r in econn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                        if "learning_jobs" in etables:
                            recent_synth_rows = [
                                (str(lg or "").upper(), str(pay or "").lower())
                                for lg, pay in econn.execute(
                                    """
                                    SELECT league, payload FROM learning_jobs
                                    WHERE kind IN (
                                        'priority_model_synthesis',
                                        'market_gap_model_synthesis',
                                        'urgent_polymarket_model_repair',
                                        'autonomous_model_synthesis',
                                        'incubator_market_repair'
                                    )
                                      AND (status IN ('queued', 'running', 'retry') OR updated_at >= ?)
                                    """,
                                    (cutoff_48h_iso,),
                                ).fetchall()
                            ]

                    seen_t1_starved: set[Tuple[str, str]] = set()
                    for seg_k, lg_v, sc_v, fam_v, sub_v, dem_v in t1_rows:
                        lg_u = str(lg_v or "").upper().strip()
                        leaf = str(sub_v or fam_v or "").split(":")[-1].lower().strip()
                        if lg_u not in core_lgs or leaf not in core_subs:
                            continue
                        if league_games and int(league_games.get(lg_u) or 0) <= 0:
                            continue
                        if dem_v:
                            try:
                                if parse_time(str(dem_v)) > cutoff_48h_dt:
                                    continue
                            except Exception as _sw_exc:
                                trace_swallowed("autonomous_rsi_engine", "_scan_pillar2_holes:t1_demoted_at", _sw_exc)
                        if (lg_u, leaf) in seen_t1_starved:
                            continue
                        has_recent_job = any(
                            (j_lg == lg_u or lg_u.lower() in j_pay)
                            and (leaf in j_pay or (leaf in ("home_total", "away_total") and "team_total" in j_pay))
                            for j_lg, j_pay in recent_synth_rows
                        )
                        if not has_recent_job:
                            seen_t1_starved.add((lg_u, leaf))
                            tier1_starved_core_markets.append({
                                "segment_key": str(seg_k),
                                "league": lg_u,
                                "scope": str(sc_v),
                                "market": leaf,
                                "demoted_at": str(dem_v) if dem_v else None,
                            })
                    if tier1_starved_core_markets:
                        findings.append({
                            "pillar": "holes",
                            "code": "tier1_core_market_synthesis_starvation",
                            "count": len(tier1_starved_core_markets),
                            "samples": tier1_starved_core_markets[:8],
                            "target_paths": [
                                "src/betting_engine/funnel_proportionality_supervisor.py",
                                "src/betting_engine/demoted_market_bridge.py",
                                "src/betting_engine/bottleneck_watchdog.py",
                            ],
                            "search_tokens": [
                                "_enqueue_priority_league_synthesis",
                                "_bridge_sort_key",
                                "_enqueue_league_synthesis",
                            ],
                        })
            except Exception as _sw_exc:
                trace_swallowed("autonomous_rsi_engine", "_scan_pillar2_holes:t1_starvation", _sw_exc)

        tier4_by_league: Counter[str] = Counter()
        if eng_db.is_file():
            try:
                from .segment_scoreboard import compute_segment_scoreboard
                with closing(sqlite3.connect(f"file:{eng_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                    sb = compute_segment_scoreboard(conn)
                    for seg in sb.get("alpha_segments") or []:
                        lg_s = str(seg.get("segment", "")).split("|", 1)[0]
                        if lg_s:
                            tier4_by_league[lg_s] += 1
            except Exception as _sw_exc:
                trace_swallowed('autonomous_rsi_engine', '_scan_pillar2_holes:L1426', _sw_exc)

        all_lgs = sorted(set(league_games) | set(tier1_by_league) | set(tier2_by_league) | set(graduated_by_league) | set(tier4_by_league))
        tier_funnel_by_league = {
            lg: {
                "tier1_research": tier1_by_league.get(lg, 0),
                "tier2_incubating": tier2_by_league.get(lg, 0),
                "tier3_graduated": graduated_by_league.get(lg, 0),
                "tier4_proven_alpha": tier4_by_league.get(lg, 0),
            }
            for lg in all_lgs
        }

        report = {
            "zero_candidate_leagues": zero_candidate_leagues,
            "silent_mid_funnel_chokes": silent_mid_funnel_chokes,
            "tier3_zero_stake_blocks": tier3_zero_stake_blocks,
            "false_dormant_alias_evictions": false_dormant_alias_evictions,
            "tier2_starved_segments": tier2_starved_segments,
            "tier1_starved_core_markets": tier1_starved_core_markets,
            "unexpected_hole_count": (
                sum(1 for x in zero_candidate_leagues if x["classification"] == "unexpected_zero_candidate_drop")
                + len(silent_mid_funnel_chokes)
                + len(tier3_zero_stake_blocks)
                + len(false_dormant_alias_evictions)
                + len(tier2_starved_segments)
                + int(bool(tier1_starved_core_markets))
            ),
            "daily_volume": daily_volume,
            "tier_funnel_by_league": tier_funnel_by_league,
            "ripe_ungraduated_tier2_segments": ripe_tier2_segments,
        }
        return report, findings

    def _scan_pillar3_congestions(
        self,
        pub: Dict[str, Any],
        ripe_tier2_segments: List[Dict[str, Any]],
        now_dt: datetime,
        *,
        execute_remediations: bool = True,
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
        remediations: List[Dict[str, Any]] = []
        findings: List[Dict[str, Any]] = []

        gen_at = pub.get("generated_at")
        pub_age_seconds: Optional[float] = None
        pub_stale = False
        if isinstance(gen_at, str) and gen_at.strip():
            try:
                pub_age_seconds = round((now_dt - parse_time(gen_at)).total_seconds(), 2)
                pub_stale = pub_age_seconds > 300.0
            except (ValueError, TypeError):
                pub_stale = True

        queue_counts: Dict[str, int] = {}
        queued_by_kind: Dict[str, int] = {}
        eng_db = self.data_dir / "engine.sqlite3"
        if eng_db.is_file():
            try:
                with closing(sqlite3.connect(f"file:{eng_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    if "learning_jobs" in tables:
                        for st_val, cnt_val in conn.execute(
                            "SELECT status, COUNT(*) FROM learning_jobs GROUP BY status"
                        ).fetchall():
                            queue_counts[str(st_val)] = int(cnt_val)
                        for k_val, k_cnt in conn.execute(
                            """
                            SELECT kind, COUNT(*) FROM learning_jobs
                            WHERE status IN ('queued', 'retry')
                            GROUP BY kind ORDER BY COUNT(*) DESC LIMIT 10
                            """
                        ).fetchall():
                            queued_by_kind[str(k_val)] = int(k_cnt)
            except Exception as exc:
                log.debug("Queue depth check warning: %s", exc)

        for flood_kind, flood_cnt in queued_by_kind.items():
            if flood_cnt >= 100:
                findings.append({
                    "pillar": "congestions",
                    "code": f"learning_jobs_queue_flood:{flood_kind}",
                    "job_kind": flood_kind,
                    "queued_count": flood_cnt,
                    "queued_by_kind": queued_by_kind,
                    "target_paths": [
                        "src/betting_engine/funnel_proportionality_supervisor.py",
                        "src/betting_engine/bottleneck_watchdog.py",
                        "src/betting_engine/learning.py",
                    ],
                    "search_tokens": [flood_kind, "_enqueue_priority_league_synthesis", "_enqueue_league_synthesis"],
                })
                if execute_remediations and flood_kind in ("priority_model_synthesis", "market_gap_model_synthesis") and eng_db.is_file():
                    try:
                        with closing(sqlite3.connect(str(eng_db), timeout=15.0)) as wconn:
                            wconn.execute("PRAGMA busy_timeout = 15000")
                            q_rows = wconn.execute(
                                "SELECT id, league, payload FROM learning_jobs WHERE kind = ? AND status = 'queued' ORDER BY updated_at DESC",
                                (flood_kind,),
                            ).fetchall()
                            keep_ids: set[str] = set()
                            per_lg: Dict[str, int] = {}
                            for q_id, q_lg, _ in q_rows:
                                lg_u = str(q_lg or "").upper()
                                if lg_u in ("MLB", "WNBA", "WTA"):
                                    continue
                                if len(keep_ids) < 15 and per_lg.get(lg_u, 0) < 3:
                                    keep_ids.add(str(q_id))
                                    per_lg[lg_u] = per_lg.get(lg_u, 0) + 1
                            trim_ids = [str(q_id) for q_id, _, _ in q_rows if str(q_id) not in keep_ids]
                            if trim_ids:
                                r_json = json.dumps({"state": "superseded", "reason": f"RSI auto-remediation trimmed flooded {flood_kind} queue to 15."})
                                wconn.executemany(
                                    "UPDATE learning_jobs SET status='superseded', result=?, updated_at=? WHERE id=? AND status='queued'",
                                    [(r_json, now_dt.isoformat(), tid) for tid in trim_ids],
                                )
                                wconn.commit()
                                remediations.append({
                                    "action": "trim_flooded_learning_queue",
                                    "job_kind": flood_kind,
                                    "trimmed_count": len(trim_ids),
                                    "kept_count": len(keep_ids),
                                })
                    except Exception as _sw_exc:
                        trace_swallowed("autonomous_rsi_engine", "_scan_pillar3_congestions:trim_flood", _sw_exc)

        wal_files: Dict[str, Dict[str, Any]] = {}
        for db_name in ("engine.sqlite3", "shadow_incubator.sqlite3", "shadow_evidence.sqlite3"):
            db_path = self.data_dir / db_name
            wal_path = self.data_dir / f"{db_name}-wal"
            wal_size = wal_path.stat().st_size if wal_path.is_file() else 0
            exceeded = wal_size > WAL_CHECKPOINT_THRESHOLD_BYTES
            entry: Dict[str, Any] = {
                "wal_bytes": wal_size,
                "threshold_bytes": WAL_CHECKPOINT_THRESHOLD_BYTES,
                "exceeds_threshold": exceeded,
            }
            if exceeded and execute_remediations and db_path.is_file():
                try:
                    with closing(sqlite3.connect(str(db_path), timeout=10.0)) as conn:
                        chk = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
                    after_size = wal_path.stat().st_size if wal_path.is_file() else 0
                    entry["checkpoint_result"] = list(chk) if chk else None
                    entry["wal_bytes_after"] = after_size
                    remediations.append({
                        "action": "sqlite_wal_passive_checkpoint",
                        "database": db_name,
                        "wal_bytes_before": wal_size,
                        "wal_bytes_after": after_size,
                        "pragma_result": list(chk) if chk else None,
                    })
                except Exception as exc:
                    entry["checkpoint_error"] = str(exc)[:240]
            wal_files[db_name] = entry

        if ripe_tier2_segments and execute_remediations:
            inc_db = self.data_dir / "shadow_incubator.sqlite3"
            if inc_db.is_file():
                try:
                    from .shadow_market_incubator import ShadowMarketIncubator
                    incubator = ShadowMarketIncubator(data_dir=self.data_dir, db_path=inc_db)
                    grad_list = incubator.evaluate_graduation()
                    eval_res = incubator.evaluate_demotions_and_substitutions(
                        engine_db_path=eng_db if eng_db.is_file() else None
                    )
                    remediations.append({
                        "action": "trigger_tier2_graduation_evaluation",
                        "ripe_segment_count": len(ripe_tier2_segments),
                        "graduations_triggered": len(grad_list or []),
                        "result_summary": {
                            k: (len(v) if isinstance(v, list) else v)
                            for k, v in (eval_res or {}).items()
                            if k in ("substitutions", "demotions", "graduations", "status")
                        },
                    })
                except Exception as exc:
                    log.warning("Tier 2 graduation trigger warning: %s", exc)
                    remediations.append({
                        "action": "trigger_tier2_graduation_evaluation",
                        "ripe_segment_count": len(ripe_tier2_segments),
                        "error": str(exc)[:240],
                    })

        congestion_count = (
            int(pub_stale)
            + sum(1 for v in wal_files.values() if v["exceeds_threshold"])
            + int((queue_counts.get("queued", 0) + queue_counts.get("retry", 0)) > 100)
        )
        report = {
            "publication_age_seconds": pub_age_seconds,
            "publication_stale": pub_stale,
            "learning_jobs_queue": queue_counts,
            "queued_by_kind": queued_by_kind,
            "sqlite_wal_files": wal_files,
            "congestion_count": congestion_count,
        }
        return report, remediations, findings

    def _is_spinning_retry_task(self, row: Dict[str, Any]) -> bool:
        if not isinstance(row, dict):
            return False
        if row.get("state") != "retry":
            return False
        if int(row.get("attempts") or 0) < 3:
            return False
        run_id = row.get("run_id")
        if not isinstance(run_id, str) or not run_id.strip():
            return False
        gate = row.get("runtime_failure_gate")
        if isinstance(gate, dict) and gate.get("source_run_id") == run_id and gate.get("state") in (
            "awaiting_changed_evidence",
            "evidence_invalid",
        ):
            return False
        err = str(row.get("last_error") or "").lower()
        ev_req = row.get("evidence_request") if isinstance(row.get("evidence_request"), dict) else {}
        if (
            "task remains incomplete" in err
            or "bounded prompt exceeds transport limit" in err
            or "must review every received advisory output" in err
            or "undeclared candidate input" in err
            or row.get("failure_class") in ("evidence_required", "controller_failure")
            or ev_req.get("state") == "source_evidence_required"
        ):
            return True
        return False

    def _scan_pillar4_stalls(
        self,
        now_dt: datetime,
        *,
        execute_remediations: bool = True,
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
        remediations: List[Dict[str, Any]] = []
        findings: List[Dict[str, Any]] = []
        now_iso = now_dt.isoformat()

        dev_dir = self.data_dir / "development"
        state_path = dev_dir / "state.json"
        spinning_tasks: List[Dict[str, Any]] = []
        parked_task_ids: List[str] = []

        if state_path.is_file():
            try:
                st_snapshot = json.loads(state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                st_snapshot = {}
            tasks_map = st_snapshot.get("tasks") if isinstance(st_snapshot, dict) else {}
            if isinstance(tasks_map, dict):
                for tid, row in sorted(tasks_map.items()):
                    if self._is_spinning_retry_task(row):
                        spinning_tasks.append({
                            "task_id": tid,
                            "attempts": int(row.get("attempts") or 0),
                            "run_id": row.get("run_id"),
                            "last_error": str(row.get("last_error") or "")[:200],
                        })

            if spinning_tasks and execute_remediations:
                with file_lock(dev_dir / "state.lock", timeout=10.0) as acquired:
                    if acquired:
                        try:
                            live_state = json.loads(state_path.read_text(encoding="utf-8"))
                            live_tasks = live_state.get("tasks") if isinstance(live_state, dict) else None
                            if isinstance(live_tasks, dict):
                                due_iso = (now_dt + timedelta(hours=24)).isoformat()
                                for tid, row in sorted(live_tasks.items()):
                                    if self._is_spinning_retry_task(row):
                                        prior_gate = row.get("runtime_failure_gate")
                                        prior_gate = prior_gate if isinstance(prior_gate, dict) else {}
                                        row["runtime_failure_gate"] = {
                                            "state": "awaiting_changed_evidence",
                                            "source_run_id": row.get("run_id"),
                                            "gated_by": "autonomous_rsi_engine",
                                            "gated_at": now_iso,
                                            "first_seen": prior_gate.get("first_seen") or now_iso,
                                            "due_at": prior_gate.get("due_at") or due_iso,
                                            "next_action": "Awaiting changed source or input evidence before re-dispatching.",
                                        }
                                        parked_task_ids.append(tid)
                                if parked_task_ids:
                                    atomic_json(state_path, live_state)
                                    remediations.append({
                                        "action": "park_spinning_development_tasks",
                                        "parked_count": len(parked_task_ids),
                                        "task_ids": parked_task_ids,
                                    })
                        except Exception as exc:
                            log.warning("Failed parking spinning development tasks: %s", exc)

        # Overdue (> 6h past start) unsettled bets, system_decisions, and incubated_wagers
        overdue_cutoff = now_dt - timedelta(hours=6)
        overdue_bets = 0
        overdue_decisions = 0
        overdue_incubated_wagers = 0

        eng_db = self.data_dir / "engine.sqlite3"
        if eng_db.is_file():
            try:
                with closing(sqlite3.connect(f"file:{eng_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    if "bets" in tables:
                        for (p_str,) in conn.execute("SELECT payload FROM bets WHERE status = 'open'").fetchall():
                            try:
                                p = json.loads(p_str) if p_str else {}
                                if p.get("start") and parse_time(str(p["start"])) < overdue_cutoff:
                                    overdue_bets += 1
                            except Exception as _sw_exc:
                                trace_swallowed('autonomous_rsi_engine', '_scan_pillar4_stalls:L1674', _sw_exc)
                                continue
                    if "system_decisions" in tables:
                        sd_cols = {r[1] for r in conn.execute("PRAGMA table_info(system_decisions)").fetchall()}
                        if {"status", "payload"} <= sd_cols:
                            for (p_str,) in conn.execute(
                                "SELECT payload FROM system_decisions WHERE status = 'open'"
                            ).fetchall():
                                try:
                                    p = json.loads(p_str) if p_str else {}
                                    if p.get("start") and parse_time(str(p["start"])) < overdue_cutoff:
                                        overdue_decisions += 1
                                except Exception as _sw_exc:
                                    trace_swallowed('autonomous_rsi_engine', '_scan_pillar4_stalls:L1686', _sw_exc)
                                    continue
            except Exception as exc:
                log.debug("Overdue ledger check warning: %s", exc)

        overdue_incubated_78h = 0
        inc_db = self.data_dir / "shadow_incubator.sqlite3"
        if inc_db.is_file():
            def _count_overdue_incubated() -> Tuple[int, int]:
                over_6 = 0
                over_78 = 0
                game_starts: Dict[str, datetime] = {}
                games_json = self.data_dir / "games.json"
                if games_json.is_file():
                    raw_games = read_json_safe(games_json, [])
                    if isinstance(raw_games, list):
                        for g in raw_games:
                            if isinstance(g, dict) and g.get("id") and g.get("start"):
                                try:
                                    game_starts[str(g["id"])] = parse_time(str(g["start"]))
                                except Exception as _sw_exc:
                                    trace_swallowed('autonomous_rsi_engine', '_count_overdue_incubated:L1706', _sw_exc)
                                    continue
                with closing(sqlite3.connect(f"file:{inc_db.resolve()}?mode=ro", uri=True, timeout=5.0)) as conn:
                    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    if "incubated_wagers" in tables:
                        iw_cols = {r[1] for r in conn.execute("PRAGMA table_info(incubated_wagers)").fetchall()}
                        if {"status", "captured_at"} <= iw_cols:
                            cutoff_capture = now_dt - timedelta(hours=78)
                            gid_sel = "game_id" if "game_id" in iw_cols else "NULL"
                            for gid_v, cap_v in conn.execute(
                                f"SELECT {gid_sel}, captured_at FROM incubated_wagers WHERE status = 'open'"
                            ).fetchall():
                                g_start = game_starts.get(str(gid_v)) if gid_v else None
                                if g_start is not None:
                                    if g_start < overdue_cutoff:
                                        over_6 += 1
                                    if g_start < cutoff_capture:
                                        over_78 += 1
                                elif cap_v:
                                    try:
                                        if parse_time(str(cap_v)) < cutoff_capture:
                                            over_6 += 1
                                            over_78 += 1
                                    except Exception as _sw_exc:
                                        trace_swallowed('autonomous_rsi_engine', '_count_overdue_incubated:L1729', _sw_exc)
                                        continue
                return over_6, over_78

            try:
                overdue_incubated_wagers, overdue_incubated_78h = _count_overdue_incubated()
                if overdue_incubated_wagers > 0 and execute_remediations and "PYTEST_CURRENT_TEST" not in os.environ:
                    try:
                        from .domain import Game
                        from .tennis_results import recover_pending_tennis
                        from .shadow_market_incubator import ShadowMarketIncubator
                        games_path = self.data_dir / "games.json"
                        game_objs: List[Game] = []
                        if games_path.is_file():
                            raw_list = read_json_safe(games_path, [])
                            if isinstance(raw_list, list):
                                game_objs = [Game.from_dict(r) for r in raw_list if isinstance(r, dict) and r.get("id")]
                        if game_objs:
                            updated_games, t_stat = recover_pending_tennis(game_objs, [], [], data_dir=self.data_dir)
                        else:
                            updated_games, t_stat = [], {"recovered_games": 0}
                        rec_res = ShadowMarketIncubator(data_dir=self.data_dir, db_path=inc_db).reconcile_aged_and_completed_wagers(
                            games=updated_games or None,
                            as_of=now_iso,
                        )
                        before_6 = overdue_incubated_wagers
                        overdue_incubated_wagers, overdue_incubated_78h = _count_overdue_incubated()
                        remediations.append({
                            "action": "reconcile_overdue_incubated_wagers",
                            "overdue_before": before_6,
                            "overdue_after": overdue_incubated_wagers,
                            "tennis_recovered": t_stat.get("recovered_games", 0),
                            "reconcile_summary": rec_res,
                        })
                    except Exception as rem_exc:
                        log.debug("Overdue incubated_wagers remediation warning: %s", rem_exc)
            except Exception as exc:
                log.debug("Overdue incubated_wagers check warning: %s", exc)

        if overdue_bets > 0 or overdue_decisions > 0 or overdue_incubated_78h > 0 or overdue_incubated_wagers >= 25:
            findings.append({
                "pillar": "stalls",
                "code": "overdue_unsettled_wagers",
                "detail": {
                    "bets_over_6h": overdue_bets,
                    "system_decisions_over_6h": overdue_decisions,
                    "incubated_wagers_over_6h": overdue_incubated_wagers,
                    "incubated_wagers_over_78h": overdue_incubated_78h,
                },
                "target_paths": [
                    "src/betting_engine/tennis_results.py",
                    "src/betting_engine/shadow_market_incubator.py",
                    "src/betting_engine/engine.py",
                ],
                "search_tokens": ["recover_pending_tennis", "reconcile_aged_and_completed_wagers", "settle"],
            })

        stall_count = (
            len(spinning_tasks)
            + int(overdue_bets > 0)
            + int(overdue_decisions > 0)
            + int(overdue_incubated_wagers > 0)
        )
        report = {
            "spinning_development_tasks": spinning_tasks,
            "parked_task_ids": parked_task_ids,
            "overdue_unsettled": {
                "bets_over_6h": overdue_bets,
                "system_decisions_over_6h": overdue_decisions,
                "incubated_wagers_over_6h": overdue_incubated_wagers,
                "incubated_wagers_over_78h": overdue_incubated_78h,
            },
            "stall_count": stall_count,
        }
        return report, remediations, findings

    def discover_system_anomalies(
        self,
        now: Optional[datetime] = None,
        *,
        execute_remediations: bool = True,
        allow_http_fallback: bool = False,
    ) -> Dict[str, Any]:
        """Executes the 4-Pillar empirical system sweep and deterministic safe remediations."""
        now_dt = now or utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        today_bp = now_dt.astimezone(BUDAPEST_TZ).strftime("%Y-%m-%d")

        pub = self._load_latest_publication_offline(allow_http_fallback=allow_http_fallback)

        errors_rep, err_findings = self._scan_pillar1_errors(pub, now_dt, allow_http_fallback=allow_http_fallback)
        holes_rep, hole_findings = self._scan_pillar2_holes(pub, now_dt)
        cong_rep, cong_rems, cong_findings = self._scan_pillar3_congestions(
            pub,
            holes_rep.get("ripe_ungraduated_tier2_segments") or [],
            now_dt,
            execute_remediations=execute_remediations,
        )
        stalls_rep, stall_rems, stall_findings = self._scan_pillar4_stalls(
            now_dt,
            execute_remediations=execute_remediations,
        )

        remediations = [*cong_rems, *stall_rems]
        actionable_findings = [*err_findings, *hole_findings, *cong_findings, *stall_findings]

        return {
            "checked_at": now_dt.isoformat(),
            "budapest_date": today_bp,
            "pillars": {
                "errors": errors_rep,
                "holes": holes_rep,
                "congestions": cong_rep,
                "stalls": stalls_rep,
            },
            "remediations_executed": remediations,
            "actionable_findings": actionable_findings,
            "summary": {
                "error_count": errors_rep["issue_count"],
                "hole_count": holes_rep["unexpected_hole_count"],
                "congestion_count": cong_rep["congestion_count"],
                "stall_count": stalls_rep["stall_count"],
                "remediation_count": len(remediations),
                "actionable_finding_count": len(actionable_findings),
            },
        }

    def _collect_source_windows(
        self,
        paths: List[str],
        max_lines_per_file: int = 320,
        *,
        finding: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        windows: List[Dict[str, Any]] = []
        target_lines_map = (finding or {}).get("target_lines") or {}
        search_tokens: List[str] = []
        if isinstance(finding, dict):
            for key in ("func", "error_code"):
                val = finding.get(key)
                if isinstance(val, str) and len(val.strip()) >= 3:
                    search_tokens.append(val.strip())
            detail = finding.get("detail")
            if isinstance(detail, dict) and isinstance(detail.get("league"), str) and len(detail["league"]) >= 3:
                search_tokens.append(detail["league"])
            code_v = str(finding.get("code") or "")
            if ":" in code_v:
                tok = code_v.split(":", 1)[1].strip()
                if len(tok) >= 3:
                    search_tokens.append(tok)
            extra_tokens = finding.get("search_tokens")
            if isinstance(extra_tokens, list):
                for tok in extra_tokens:
                    if isinstance(tok, str) and len(tok.strip()) >= 3:
                        search_tokens.append(tok.strip())

        for rel in paths[:4]:
            if rel in OFF_LIMITS_PATHS:
                continue
            full = (self.root / rel).resolve()
            if not full.is_relative_to(self.root) or not full.is_file():
                continue
            try:
                raw_text = full.read_text(encoding="utf-8")
                lines = raw_text.splitlines()
                total = len(lines)
                if total <= max_lines_per_file:
                    windows.append({
                        "path": rel,
                        "start_line": 1,
                        "end_line": total,
                        "total_lines": total,
                        "content": "\n".join(lines),
                    })
                    continue

                center_line: Optional[int] = None
                explicit_lines = target_lines_map.get(rel) if isinstance(target_lines_map, dict) else None
                if isinstance(explicit_lines, list) and explicit_lines:
                    try:
                        center_line = int(explicit_lines[0])
                    except (TypeError, ValueError):
                        center_line = None

                if center_line is None and search_tokens:
                    # Prefer def/class definition matching search_tokens before arbitrary mention
                    for idx_ln, raw_ln in enumerate(lines, start=1):
                        s_ln = raw_ln.lstrip()
                        if s_ln.startswith(("def ", "async def ", "class ")) and any(tok in s_ln for tok in search_tokens):
                            center_line = idx_ln
                            break
                    if center_line is None:
                        for idx_ln, raw_ln in enumerate(lines, start=1):
                            if any(tok in raw_ln for tok in search_tokens):
                                center_line = idx_ln
                                break

                imports_header = ""
                ast_span: Optional[Tuple[int, int]] = None
                if rel.endswith(".py"):
                    try:
                        mod_tree = ast.parse(raw_text)
                        imp_end = 0
                        for top_node in mod_tree.body:
                            if isinstance(top_node, (ast.Import, ast.ImportFrom)) or (
                                isinstance(top_node, ast.Expr)
                                and isinstance(getattr(top_node, "value", None), ast.Constant)
                            ):
                                imp_end = max(imp_end, getattr(top_node, "end_lineno", top_node.lineno))
                            elif imp_end > 0:
                                break
                        if imp_end > 0:
                            imports_header = "\n".join(lines[: min(imp_end, 45)])

                        if center_line is not None and center_line > 0:
                            enclosing_funcs: List[Tuple[int, int, int]] = []
                            for node in ast.walk(mod_tree):
                                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                                    n_start = getattr(node, "lineno", 0)
                                    n_end = getattr(node, "end_lineno", 0)
                                    if n_start <= center_line <= n_end:
                                        enclosing_funcs.append((n_end - n_start, n_start, n_end))
                            if enclosing_funcs:
                                # Pick innermost enclosing function/method/class that fits, else tightest span
                                fitting = [sp for sp in enclosing_funcs if sp[0] + 1 <= max_lines_per_file]
                                chosen = max(fitting, key=lambda x: x[0]) if fitting else min(enclosing_funcs, key=lambda x: x[0])
                                ast_span = (chosen[1], chosen[2])
                    except SyntaxError as _sw_exc:
                        trace_swallowed('autonomous_rsi_engine', '_collect_source_windows:L1957', _sw_exc)

                if center_line is not None and center_line > 0:
                    if ast_span is not None:
                        fn_start, fn_end = ast_span
                        fn_len = fn_end - fn_start + 1
                        if fn_len <= max_lines_per_file:
                            pad = (max_lines_per_file - fn_len) // 2
                            start_idx = max(0, min(fn_start - 1 - pad, total - max_lines_per_file))
                            end_idx = min(total, start_idx + max_lines_per_file)
                        else:
                            # Function exceeds max_lines_per_file: include signature + region around center_line
                            half = max_lines_per_file // 2
                            start_idx = max(fn_start - 1, min(center_line - 1 - half, total - max_lines_per_file))
                            end_idx = min(total, start_idx + max_lines_per_file)
                    else:
                        half = max_lines_per_file // 2
                        start_idx = max(0, min(center_line - 1 - half, total - max_lines_per_file))
                        end_idx = min(total, start_idx + max_lines_per_file)
                else:
                    start_idx = 0
                    end_idx = min(total, max_lines_per_file)

                win_entry: Dict[str, Any] = {
                    "path": rel,
                    "start_line": start_idx + 1,
                    "end_line": end_idx,
                    "total_lines": total,
                    "content": "\n".join(lines[start_idx:end_idx]),
                }
                if imports_header and start_idx > 0:
                    win_entry["module_imports_header"] = imports_header
                windows.append(win_entry)
            except OSError as _sw_exc:
                trace_swallowed('autonomous_rsi_engine', '_collect_source_windows:L1991', _sw_exc)
                continue
        return windows

    def _ai_calls_allowed(self) -> bool:
        if self.ai_runner is not None:
            return True
        if invoke is not _ORIGINAL_INVOKE or _ai_delegation_mod.invoke is not _ORIGINAL_INVOKE:
            return True
        return "PYTEST_CURRENT_TEST" not in os.environ

    def _build_editable_module_catalog(self) -> List[Dict[str, Any]]:
        """Builds a compact inventory of editable repository Python modules (excluding OFF_LIMITS_PATHS)."""
        catalog: List[Dict[str, Any]] = []
        for sub_dir in ("src/betting_engine", "scripts"):
            base = self.root / sub_dir
            if not base.is_dir():
                continue
            for py_file in sorted(base.glob("*.py")):
                rel = py_file.relative_to(self.root).as_posix()
                if rel in OFF_LIMITS_PATHS:
                    continue
                try:
                    src = py_file.read_text(encoding="utf-8")
                    lines_cnt = len(src.splitlines())
                    doc_head = ""
                    try:
                        mod_ast = ast.parse(src)
                        doc = ast.get_docstring(mod_ast)
                        if doc:
                            doc_head = doc.strip().splitlines()[0][:140]
                    except SyntaxError:
                        doc_head = "syntax_error_present"
                    catalog.append({"path": rel, "lines": lines_cnt, "docstring_head": doc_head})
                except OSError as _sw_exc:
                    trace_swallowed('autonomous_rsi_engine', '_build_editable_module_catalog:L2025', _sw_exc)
                    continue
        return catalog

    def _build_holistic_telemetry_snapshot(
        self,
        pub: Dict[str, Any],
        sweep: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Constructs an end-to-end empirical telemetry matrix across all leagues, tiers, and queues."""
        status = pub.get("status") if isinstance(pub.get("status"), dict) else {}
        league_games = dict(status.get("league_games") or {})
        league_cov = dict(status.get("league_coverage") or {})
        sched_counts = dict((pub.get("opportunity_inventory") or {}).get("schedule_counts") or {})
        eval_cands = pub.get("evaluated_candidates") or []
        cand_by_lg = Counter(c.get("league") for c in eval_cands if isinstance(c, dict) and c.get("league"))
        exec_recs = pub.get("current_executable") or pub.get("recommendations") or []
        exec_by_lg = Counter(
            r.get("league")
            for r in exec_recs
            if isinstance(r, dict) and r.get("league") and float(r.get("stake") or r.get("amount") or 0.0) > 0.0
        )

        tier_funnel = ((sweep.get("pillars") or {}).get("holes") or {}).get("tier_funnel_by_league") or {}
        all_leagues = sorted(set(league_games) | set(league_cov) | set(cand_by_lg) | set(tier_funnel))
        funnel_by_league: Dict[str, Dict[str, Any]] = {}
        for lg in all_leagues:
            cov_row = league_cov.get(lg) if isinstance(league_cov.get(lg), dict) else {}
            tf_row = tier_funnel.get(lg) if isinstance(tier_funnel.get(lg), dict) else {}
            funnel_by_league[lg] = {
                "upcoming_games_72h": int(league_games.get(lg) or 0),
                "stake_schedule_count": sched_counts.get(lg),
                "discovered_markets": int(cov_row.get("markets") or 0),
                "evaluated_candidates": int(cand_by_lg.get(lg, 0)),
                "funded_executable_now": int(exec_by_lg.get(lg, 0)),
                "tier1_research": int(tf_row.get("tier1_research") or 0),
                "tier2_incubating": int(tf_row.get("tier2_incubating") or 0),
                "tier3_graduated": int(tf_row.get("tier3_graduated") or 0),
                "tier4_proven_alpha": int(tf_row.get("tier4_proven_alpha") or 0),
            }

        pillars = sweep.get("pillars") or {}
        err_p = pillars.get("errors") or {}
        hole_p = pillars.get("holes") or {}
        cong_p = pillars.get("congestions") or {}
        stall_p = pillars.get("stalls") or {}

        return {
            "funnel_by_league": funnel_by_league,
            "daily_volume": hole_p.get("daily_volume") or {},
            "publication_age_seconds": cong_p.get("publication_age_seconds"),
            "learning_jobs_queue": cong_p.get("learning_jobs_queue") or {},
            "overdue_unsettled": stall_p.get("overdue_unsettled") or {},
            "degraded_components": err_p.get("degraded_components") or [],
            "guard_failure_clusters": (err_p.get("guard_failure_clusters") or [])[:10],
            "ledger_replay_audit": err_p.get("ledger_replay_audit") or {},
            "swallowed_exception_clusters": (err_p.get("swallowed_exception_clusters") or [])[:10],
            "failed_or_slow_stages": (err_p.get("failed_or_slow_stages") or [])[:10],
            "shadow_capture_summary": err_p.get("shadow_capture_summary") or {},
            "tier1_starved_core_markets": (hole_p.get("tier1_starved_core_markets") or [])[:10],
            "already_detected_codes": [
                str(f.get("code"))
                for f in (sweep.get("actionable_findings") or [])
                if isinstance(f, dict) and f.get("code")
            ],
        }

    def _invoke_waterfall_json(
        self,
        prompt: str,
        *,
        attempt_budget_remaining: int,
        schema_validator: Callable[[Dict[str, Any]], bool],
        invalid_schema_tag: str,
    ) -> Dict[str, Any]:
        """Executes provider waterfall, recording CLI health outcomes and counting only answered evaluations."""
        policy = read_json_safe(self.root / "config/ai_delegation.json", {})
        providers_cfg = (policy.get("providers") or {}) if isinstance(policy, dict) else {}
        locks_dir = self.data_dir / "development" / "ai-locks"
        runner = self.ai_runner or invoke
        track_real_cb = self.ai_runner is None and invoke is _ORIGINAL_INVOKE

        attempts_used = 0
        provider_trace: List[Dict[str, Any]] = []

        for provider in PROVIDER_WATERFALL:
            if attempts_used >= attempt_budget_remaining:
                break
            cfg = providers_cfg.get(provider)
            if providers_cfg:
                if not isinstance(cfg, dict) or not cfg.get("enabled"):
                    provider_trace.append({"provider": provider, "state": "disabled"})
                    continue
            elif not isinstance(cfg, dict) or not cfg.get("enabled", True):
                if track_real_cb:
                    provider_trace.append({"provider": provider, "state": "disabled"})
                    continue
                cfg = {"binary": provider, "enabled": True}

            if is_provider_circuit_open(provider, data_dir=self.data_dir):
                provider_trace.append({"provider": provider, "state": "circuit_open"})
                continue

            with file_lock(locks_dir / f"{provider}.lock", blocking=False) as acquired:
                if not acquired:
                    provider_trace.append({"provider": provider, "state": "lock_busy"})
                    continue

                try:
                    invoke_cfg = {
                        **cfg,
                        "_protected_root": str(self.root),
                        "idle_timeout": float(cfg.get("idle_timeout", 240.0)),
                        "max_hard_ceiling": float(cfg.get("max_hard_ceiling", 300.0)),
                    }
                    raw = runner(provider, invoke_cfg, prompt, timeout=240)
                    state, answer = decode(provider, raw, cfg.get("reported_model", cfg.get("model")))
                except Exception as exc:
                    if track_real_cb:
                        record_provider_cli_outcome(provider, f"exception:{type(exc).__name__}", None, data_dir=self.data_dir)
                    provider_trace.append({"provider": provider, "state": f"exception:{type(exc).__name__}"})
                    continue

                rc = raw.get("returncode") if isinstance(raw, dict) else None
                if not answer:
                    if track_real_cb:
                        record_provider_cli_outcome(provider, str(state or "cli_empty"), rc, data_dir=self.data_dir)
                    provider_trace.append({"provider": provider, "state": state})
                    continue

                if track_real_cb:
                    record_provider_cli_outcome(provider, "received_unreviewed", rc, data_dir=self.data_dir)
                attempts_used += 1

                parsed = _extract_json_object(answer)
                if not isinstance(parsed, dict) or not schema_validator(parsed):
                    provider_trace.append({"provider": provider, "state": invalid_schema_tag})
                    continue

                return {
                    "ok": True,
                    "provider": provider,
                    "attempts_used": attempts_used,
                    "prompt_sha256": _ai_delegation_mod.digest(prompt),
                    "parsed": parsed,
                    "provider_trace": provider_trace,
                }

        return {
            "ok": False,
            "attempts_used": attempts_used,
            "provider_trace": provider_trace,
        }

    def discover_open_ended_anomalies_via_ai(
        self,
        sweep: Dict[str, Any],
        *,
        pub: Optional[Dict[str, Any]] = None,
        attempt_budget_remaining: int = 1,
    ) -> Dict[str, Any]:
        """Phase 1.5: Unanchored first-principles AI anomaly discovery across telemetry & full module catalog."""
        if attempt_budget_remaining <= 0:
            return {"discovered": [], "reason": "attempt_budget_exhausted", "attempts_used": 0}
        if not self._ai_calls_allowed():
            return {"discovered": [], "reason": "skipped_unmocked_cli_in_pytest", "attempts_used": 0}

        pub_doc = pub if isinstance(pub, dict) else self._load_latest_publication_offline(allow_http_fallback=False)
        catalog = self._build_editable_module_catalog()
        if not catalog:
            return {"discovered": [], "reason": "empty_editable_catalog", "attempts_used": 0}

        editable_set = {item["path"] for item in catalog}
        holistic = self._build_holistic_telemetry_snapshot(pub_doc, sweep)
        prompt = build_open_ended_discovery_prompt(holistic, catalog)
        ok, violations = verify_zero_prompt_anchoring(prompt)
        if not ok:
            return {"discovered": [], "reason": f"prompt_anchoring_rejected:{violations}", "attempts_used": 0}

        res = self._invoke_waterfall_json(
            prompt,
            attempt_budget_remaining=min(1, attempt_budget_remaining),
            schema_validator=lambda d: isinstance(d.get("anomalies"), list),
            invalid_schema_tag="invalid_discovery_schema",
        )
        if not res.get("ok"):
            return {
                "discovered": [],
                "reason": "no_provider_returned_valid_discovery",
                "attempts_used": res.get("attempts_used", 0),
                "provider_trace": res.get("provider_trace", []),
            }

        already = set(holistic.get("already_detected_codes") or [])
        discovered_findings: List[Dict[str, Any]] = []
        for raw_item in (res["parsed"].get("anomalies") or [])[:2]:
            if not isinstance(raw_item, dict):
                continue
            raw_code = str(raw_item.get("code") or "").strip()
            raw_paths = raw_item.get("target_paths")
            if not raw_code or not isinstance(raw_paths, list):
                continue
            valid_paths = [
                Path(str(p).strip().lstrip("/")).as_posix()
                for p in raw_paths
                if isinstance(p, str) and Path(str(p).strip().lstrip("/")).as_posix() in editable_set
            ]
            if not valid_paths:
                continue
            norm_code = raw_code if raw_code.startswith("open_discovery:") else f"open_discovery:{raw_code}"
            if norm_code in already or raw_code in already:
                continue
            tokens = [
                str(t).strip()
                for t in (raw_item.get("search_tokens") or [])
                if isinstance(t, str) and len(str(t).strip()) >= 3
            ][:6]
            discovered_findings.append({
                "pillar": "open_discovery",
                "code": norm_code,
                "detail": {
                    "observed_evidence": str(raw_item.get("observed_evidence") or "")[:400],
                    "hypothesis": str(raw_item.get("hypothesis") or "")[:400],
                },
                "target_paths": valid_paths[:3],
                "search_tokens": tokens,
                "discovered_by_provider": res.get("provider"),
            })
            already.add(norm_code)

        return {
            "discovered": discovered_findings,
            "provider": res.get("provider"),
            "attempts_used": res.get("attempts_used", 0),
            "provider_trace": res.get("provider_trace", []),
        }

    def _summarize_recent_journal_memory(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Extracts compact episodic memory of recent RSI promotions and rollback reasons."""
        entries = _read_tail_jsonl(self.journal_path, limit=limit)
        memory: List[Dict[str, Any]] = []
        for entry in entries:
            for srec in entry.get("synthesis_results") or []:
                if not isinstance(srec, dict) or not srec.get("synthesized"):
                    continue
                promo = srec.get("promotion") or {}
                memory.append({
                    "cycle_id": entry.get("cycle_id"),
                    "finding_code": srec.get("finding_code"),
                    "promoted": bool(promo.get("promoted")),
                    "rolled_back": bool(promo.get("rolled_back")),
                    "reason": str(promo.get("reason") or "")[:220] if not promo.get("promoted") else None,
                })
        return memory[-8:]

    def synthesize_patch_for_finding(
        self,
        finding: Dict[str, Any],
        *,
        attempt_budget_remaining: int = MAX_SYNTHESIS_ATTEMPTS_PER_RUN,
        prior_attempt_feedback: Optional[Dict[str, Any]] = None,
        recent_rsi_history: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Invokes configured AI waterfall (agy -> codex -> claude -> grok) using a zero-anchoring prompt."""
        if attempt_budget_remaining <= 0:
            return {"synthesized": False, "reason": "attempt_budget_exhausted", "attempts_used": 0}
        if not self._ai_calls_allowed():
            return {"synthesized": False, "reason": "skipped_unmocked_cli_in_pytest", "attempts_used": 0}

        windows = self._collect_source_windows(finding.get("target_paths") or [], finding=finding)
        history = recent_rsi_history if recent_rsi_history is not None else self._summarize_recent_journal_memory()
        effective_feedback = prior_attempt_feedback
        if effective_feedback is None:
            wip_doc = self._load_wip_dossier(str(finding.get("code") or ""))
            if wip_doc is not None:
                effective_feedback = {"retained_wip_dossier": wip_doc}
        prompt = build_first_principles_rsi_prompt(
            finding,
            windows,
            prior_attempt_feedback=effective_feedback,
            recent_rsi_history=history or None,
        )
        ok, violations = verify_zero_prompt_anchoring(prompt)
        if not ok:
            return {"synthesized": False, "reason": f"prompt_anchoring_rejected:{violations}", "attempts_used": 0}

        res = self._invoke_waterfall_json(
            prompt,
            attempt_budget_remaining=attempt_budget_remaining,
            schema_validator=lambda parsed: (
                isinstance(parsed.get("root_cause"), str)
                and isinstance(parsed.get("edits"), list)
                and bool(parsed["edits"])
                and isinstance(parsed.get("target_tests"), list)
            ),
            invalid_schema_tag="invalid_patch_schema",
        )
        if res.get("ok"):
            return {
                "synthesized": True,
                "provider": res["provider"],
                "attempts_used": res["attempts_used"],
                "prompt_sha256": res["prompt_sha256"],
                "patch": res["parsed"],
                "provider_trace": res["provider_trace"],
            }

        return {
            "synthesized": False,
            "reason": "no_provider_returned_valid_patch",
            "attempts_used": res.get("attempts_used", 0),
            "provider_trace": res.get("provider_trace", []),
        }

    def _validate_edit_boundaries(self, edits: List[Dict[str, Any]]) -> Tuple[bool, Optional[str], List[Dict[str, Any]]]:
        if not isinstance(edits, list) or not edits:
            return False, "empty_edits", []

        normalized: List[Dict[str, Any]] = []
        for idx, edit in enumerate(edits):
            if not isinstance(edit, dict):
                return False, f"invalid_edit_item:{idx}", []
            raw_path = edit.get("path")
            target_code = edit.get("target_code")
            replacement_code = edit.get("replacement_code")
            if not isinstance(raw_path, str) or not raw_path.strip():
                return False, f"missing_edit_path:{idx}", []
            if not isinstance(target_code, str) or not isinstance(replacement_code, str):
                return False, f"non_string_edit_content:{raw_path}", []

            rel_str = raw_path.strip().lstrip("/")
            if ".." in Path(rel_str).parts:
                return False, f"path_traversal_forbidden:{raw_path}", []

            candidate_path = self.root / rel_str
            if candidate_path.is_symlink() or any(
                p.is_symlink() for p in candidate_path.parents if p.is_relative_to(self.root)
            ):
                return False, f"symlink_target_forbidden:{rel_str}", []
            resolved_parent = candidate_path.parent.resolve()
            if not (resolved_parent == self.root or resolved_parent.is_relative_to(self.root)):
                return False, f"outside_repo_root:{rel_str}", []

            rel_posix = Path(rel_str).as_posix()
            if rel_posix in OFF_LIMITS_PATHS:
                return False, f"protected_file_forbidden:{rel_posix}", []
            if Path(rel_posix).name in ("conftest.py", "sitecustomize.py", "usercustomize.py"):
                return False, f"environment_hook_forbidden:{rel_posix}", []

            lower_p = rel_posix.lower()
            if lower_p.startswith("data/") or any(
                lower_p.endswith(ext) for ext in (".sqlite3", ".sqlite", ".db", ".wal", ".shm")
            ):
                return False, f"database_or_data_mutation_forbidden:{rel_posix}", []

            if rel_posix.startswith("tests/"):
                if candidate_path.exists():
                    return False, f"existing_test_modification_forbidden:{rel_posix}", []
                if not re.fullmatch(r"tests/test_rsi_auto_[a-zA-Z0-9_]+\.py", rel_posix):
                    return False, f"new_test_must_match_test_rsi_auto_glob:{rel_posix}", []
                if target_code != "" or not replacement_code.strip():
                    return False, f"new_test_requires_empty_target_and_nonempty_body:{rel_posix}", []
            elif rel_posix.startswith(("src/", "scripts/")):
                if candidate_path.exists():
                    if not target_code:
                        return False, f"existing_file_requires_nonempty_target_code:{rel_posix}", []
                else:
                    if target_code != "" or not replacement_code.strip():
                        return False, f"new_source_requires_empty_target_and_nonempty_body:{rel_posix}", []
            else:
                return False, f"disallowed_top_level_tree:{rel_posix}", []

            normalized.append({
                "path": rel_posix,
                "target_code": target_code,
                "replacement_code": replacement_code,
            })

        return True, None, normalized

    def _restore_tree_from_backup(
        self,
        backup_folder: Path,
        manifest: Dict[str, Any],
        trees: List[Path],
    ) -> None:
        for base in trees:
            if not base.is_dir():
                continue
            for rel_posix, info in (manifest.get("files") or {}).items():
                target = base / rel_posix
                existed_key = "existed_in_root" if base == self.root else f"existed_in_{base.name}"
                existed = info.get(existed_key, info.get("existed_in_root", False))
                backup_copy = backup_folder / "files" / base.name / rel_posix
                if not backup_copy.is_file():
                    backup_copy = backup_folder / "files" / "root" / rel_posix
                if existed and backup_copy.is_file():
                    atomic_bytes(target, backup_copy.read_bytes())
                elif not existed and target.exists():
                    try:
                        target.unlink()
                    except OSError as _sw_exc:
                        trace_swallowed('autonomous_rsi_engine', '_restore_tree_from_backup:L2422', _sw_exc)
                if target.suffix == ".py":
                    pycache = target.parent / "__pycache__"
                    if pycache.is_dir():
                        for pyc in pycache.glob(f"{target.stem}.*.pyc"):
                            pyc.unlink(missing_ok=True)

    def validate_and_promote_patch(
        self,
        cycle_id: str,
        patch: Dict[str, Any],
        *,
        allow_service_reload: Optional[bool] = None,
        health_checker: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, Any]:
        """Fail-closed validation, 3-way mirror promotion, _bindings check, and live health verification."""
        edits = patch.get("edits") or []
        target_tests = [str(t).strip() for t in (patch.get("target_tests") or []) if str(t).strip()]

        ok, err_reason, clean_edits = self._validate_edit_boundaries(edits)
        if not ok:
            return {"promoted": False, "rolled_back": False, "reason": err_reason}

        # Build proposed contents in memory and AST/compile-check before writing any bytes
        current_contents: Dict[str, Optional[bytes]] = {}
        proposed_contents: Dict[str, bytes] = {}

        for edit in clean_edits:
            rel_posix = edit["path"]
            full_path = self.root / rel_posix
            if rel_posix not in current_contents:
                current_contents[rel_posix] = full_path.read_bytes() if full_path.exists() else None
            working_bytes = proposed_contents.get(rel_posix, current_contents[rel_posix])
            if working_bytes is None:
                proposed_text = edit["replacement_code"]
            else:
                working_text = working_bytes.decode("utf-8")
                if edit["target_code"] not in working_text:
                    return {
                        "promoted": False,
                        "rolled_back": False,
                        "reason": f"target_code_not_found:{rel_posix}",
                    }
                proposed_text = working_text.replace(edit["target_code"], edit["replacement_code"])
                if proposed_text == working_text:
                    return {
                        "promoted": False,
                        "rolled_back": False,
                        "reason": f"noop_edit:{rel_posix}",
                    }
            if rel_posix.endswith(".py"):
                try:
                    ast.parse(proposed_text, filename=rel_posix)
                    compile(proposed_text, rel_posix, "exec")
                except SyntaxError as syn_exc:
                    return {
                        "promoted": False,
                        "rolled_back": False,
                        "reason": f"syntax_or_compile_error:{rel_posix}:{syn_exc}",
                    }
            proposed_contents[rel_posix] = proposed_text.encode("utf-8")

        # Backup original bytes across root, accepted, and workspace
        backup_folder = self.backups_dir / cycle_id
        backup_folder.mkdir(parents=True, exist_ok=True)
        accepted_dir = self.data_dir / "development" / "accepted"
        workspace_dir = self.data_dir / "development" / "workspace"

        manifest: Dict[str, Any] = {"cycle_id": cycle_id, "created_at": utcnow().isoformat(), "files": {}}
        for rel_posix, orig_bytes in current_contents.items():
            file_info: Dict[str, Any] = {"existed_in_root": orig_bytes is not None}
            if orig_bytes is not None:
                b_root = backup_folder / "files" / "root" / rel_posix
                atomic_bytes(b_root, orig_bytes)
            for mirror_dir in (accepted_dir, workspace_dir):
                if mirror_dir.is_dir():
                    m_file = mirror_dir / rel_posix
                    existed_m = m_file.exists()
                    file_info[f"existed_in_{mirror_dir.name}"] = existed_m
                    if existed_m:
                        b_m = backup_folder / "files" / mirror_dir.name / rel_posix
                        atomic_bytes(b_m, m_file.read_bytes())
            manifest["files"][rel_posix] = file_info
        atomic_json(backup_folder / "manifest.json", manifest)

        touched_trees: List[Path] = [self.root]
        try:
            for rel_posix, new_bytes in proposed_contents.items():
                dst_p = self.root / rel_posix
                atomic_bytes(dst_p, new_bytes)
                if dst_p.suffix == ".py" and (dst_p.parent / "__pycache__").is_dir():
                    for pyc in (dst_p.parent / "__pycache__").glob(f"{dst_p.stem}.*.pyc"):
                        pyc.unlink(missing_ok=True)

            # Assemble pytest suite: target_tests + new auto tests + mandatory regression gates
            tests_root = (self.root / "tests").resolve()
            candidate_test_paths: List[str] = []
            for t_path in [
                *target_tests,
                *[p for p in proposed_contents if p.startswith("tests/test_rsi_auto_")],
                *MANDATORY_REGRESSION_TESTS,
            ]:
                norm_t = Path(t_path.strip().lstrip("/")).as_posix()
                t_full = (self.root / norm_t).resolve()
                if (
                    norm_t.endswith(".py")
                    and norm_t not in candidate_test_paths
                    and t_full.is_relative_to(tests_root)
                    and t_full.is_file()
                ):
                    candidate_test_paths.append(norm_t)

            if not candidate_test_paths:
                raise RuntimeError("no_resolvable_pytest_targets")

            venv_py = self.root / ".venv" / "bin" / "python"
            python_bin = str(venv_py) if venv_py.is_file() else sys.executable
            env = {**os.environ, "PYTHONPATH": str(self.root / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
            proc = subprocess.run(
                [python_bin, "-m", "pytest", "-q", *candidate_test_paths],
                cwd=str(self.root),
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
            if proc.returncode != 0:
                tail_out = (proc.stdout + "\n" + proc.stderr)[-600:].strip()
                raise RuntimeError(f"pytest_failed(rc={proc.returncode}): {tail_out}")

            if any(p.startswith("src/betting_engine/web/") for p in proposed_contents):
                npm_proc = subprocess.run(
                    ["npm", "test"],
                    cwd=str(self.root),
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                if npm_proc.returncode != 0:
                    raise RuntimeError(f"npm_test_failed(rc={npm_proc.returncode})")

            # 3-Way Mirror Promotion (root -> accepted -> workspace)
            mirrors_synced: List[str] = []
            for mirror_dir in (accepted_dir, workspace_dir):
                if mirror_dir.is_dir():
                    touched_trees.append(mirror_dir)
                    for rel_posix, new_bytes in proposed_contents.items():
                        atomic_bytes(mirror_dir / rel_posix, new_bytes)
                    mirrors_synced.append(mirror_dir.name)
                    if (mirror_dir / "src/betting_engine/development.py").is_file() and (
                        self.root / "src/betting_engine/development.py"
                    ).is_file():
                        _bindings(self.root, mirror_dir)

            # Service reload + /api/health verification when outside pytest
            do_reload = (
                ("PYTEST_CURRENT_TEST" not in os.environ)
                if allow_service_reload is None
                else bool(allow_service_reload)
            )
            reloaded_services: List[str] = []
            if do_reload:
                labels = ["hu.belavarga.betting-quant-engine"]
                if "src/betting_engine/supervisor.py" in proposed_contents:
                    labels.append("hu.belavarga.betting-quant-supervisor")
                for label in labels:
                    ks = subprocess.run(
                        ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{label}"],
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    if ks.returncode == 0:
                        reloaded_services.append(label)

            if health_checker is not None:
                if not health_checker():
                    raise RuntimeError("live_health_verification_failed")
            elif do_reload:
                healthy = False
                for _ in range(15):
                    try:
                        with urlopen("http://127.0.0.1:8765/api/health", timeout=2) as resp:
                            h_doc = json.load(resp)
                            if isinstance(h_doc, dict) and h_doc.get("ok") is True:
                                healthy = True
                                break
                    except Exception as _sw_exc:
                        trace_swallowed('autonomous_rsi_engine', 'validate_and_promote_patch:L2610', _sw_exc)
                    time.sleep(1.0)
                if not healthy:
                    raise RuntimeError("live_health_endpoint_failed_after_reload")

            return {
                "promoted": True,
                "rolled_back": False,
                "modified_files": sorted(proposed_contents.keys()),
                "tests_executed": candidate_test_paths,
                "mirrors_synced": mirrors_synced,
                "reloaded_services": reloaded_services,
                "backup_dir": str(backup_folder),
            }
        except BaseException as exc:
            self._restore_tree_from_backup(backup_folder, manifest, touched_trees)
            do_reload = (
                ("PYTEST_CURRENT_TEST" not in os.environ)
                if allow_service_reload is None
                else bool(allow_service_reload)
            )
            if do_reload and len(touched_trees) > 1:
                try:
                    subprocess.run(
                        ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/hu.belavarga.betting-quant-engine"],
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                except Exception as _sw_exc:
                    trace_swallowed('autonomous_rsi_engine', 'validate_and_promote_patch:L2640', _sw_exc)
            return {
                "promoted": False,
                "rolled_back": True,
                "reason": f"{type(exc).__name__}: {str(exc)[:500]}",
                "backup_dir": str(backup_folder),
            }

    def run_daily_cycle(
        self,
        *,
        force: bool = False,
        audit_only: bool = False,
        remediate_only: bool = False,
        open_ai_discovery: Optional[bool] = None,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Executes the daily RSI cycle under non-blocking flock concurrency protection."""
        now_dt = now or utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        now_bp = now_dt.astimezone(BUDAPEST_TZ)
        today_bp = now_bp.strftime("%Y-%m-%d")

        if audit_only:
            sweep = self.discover_system_anomalies(now=now_dt, execute_remediations=False)
            return {
                "state": "audit_only",
                "budapest_date": today_bp,
                "checked_at": now_dt.isoformat(),
                "sweep": sweep,
            }

        if not force and not remediate_only and not self.is_due_today(now=now_dt):
            return {
                "state": "skipped_not_due",
                "budapest_date": today_bp,
                "checked_at": now_dt.isoformat(),
                "last_completed_budapest_date": self._read_status().get("last_completed_budapest_date"),
            }

        with self._acquire_daily_lock() as acquired:
            if not acquired:
                return {
                    "state": "busy",
                    "busy": True,
                    "budapest_date": today_bp,
                    "checked_at": now_dt.isoformat(),
                }

            if not force and not remediate_only and not self.is_due_today(now=now_dt):
                return {
                    "state": "skipped_not_due",
                    "budapest_date": today_bp,
                    "checked_at": now_dt.isoformat(),
                    "last_completed_budapest_date": self._read_status().get("last_completed_budapest_date"),
                }

            prev_status = self._read_status()
            cycle_id = f"rsi-{now_dt.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
            sweep = self.discover_system_anomalies(now=now_dt, execute_remediations=True)

            synthesis_results: List[Dict[str, Any]] = []
            promotions: List[Dict[str, Any]] = []
            rollbacks: List[Dict[str, Any]] = []
            open_discovery_result: Dict[str, Any] = {"discovered": [], "attempts_used": 0}
            attempts_remaining = 0 if remediate_only else MAX_SYNTHESIS_ATTEMPTS_PER_RUN

            def _is_boundary_block(reason_txt: str) -> bool:
                return reason_txt.startswith((
                    "protected_file_forbidden",
                    "database_or_data_mutation_forbidden",
                    "existing_test_modification_forbidden",
                    "path_traversal_forbidden",
                    "outside_repo_root",
                    "symlink_target_forbidden",
                    "environment_hook_forbidden",
                ))

            def _execute_findings_queue(findings_list: List[Dict[str, Any]]) -> None:
                nonlocal attempts_remaining
                min_needed = 1 + MIN_SELF_CORRECTION_ROUNDS_PER_FINDING
                for finding in findings_list:
                    if attempts_remaining < min_needed:
                        break
                    try:
                        syn = self.synthesize_patch_for_finding(
                            finding,
                            attempt_budget_remaining=attempts_remaining,
                        )
                    except Exception as syn_exc:
                        synthesis_results.append({
                            "finding_code": finding.get("code"),
                            "synthesized": False,
                            "reason": f"synthesis_exception:{type(syn_exc).__name__}:{str(syn_exc)[:200]}",
                            "attempts_used": 0,
                        })
                        continue
                    attempts_remaining -= int(syn.get("attempts_used") or 0)
                    if not syn.get("synthesized"):
                        synthesis_results.append({
                            "finding_code": finding.get("code"),
                            "synthesized": False,
                            "reason": syn.get("reason"),
                            "attempts_used": syn.get("attempts_used", 0),
                        })
                        continue

                    f_code = str(finding.get("code") or "finding")
                    promo = self.validate_and_promote_patch(f"{cycle_id}-a1", syn["patch"])
                    rec: Dict[str, Any] = {
                        "finding_code": f_code,
                        "synthesized": True,
                        "provider": syn.get("provider"),
                        "root_cause": syn["patch"].get("root_cause"),
                        "promotion": promo,
                    }

                    fail_reason = str(promo.get("reason") or "")
                    boundary_violation = _is_boundary_block(fail_reason)
                    if promo.get("promoted"):
                        self._mark_wip_resolved(f_code, f"{cycle_id}-a1", promo.get("modified_files") or [])
                    elif not boundary_violation:
                        rec["retained_wip_path"] = self._save_wip_attempt(
                            f_code,
                            f"{cycle_id}-a1",
                            syn.get("provider"),
                            syn["patch"],
                            fail_reason,
                        )

                    # Guaranteed >= 2 closed-loop self-correction rounds (-a2, -a3) feeding saved WIP + pytest errors
                    correction_rounds: List[Dict[str, Any]] = []
                    for corr_idx in range(1, MIN_SELF_CORRECTION_ROUNDS_PER_FINDING + 1):
                        if promo.get("promoted") or boundary_violation or attempts_remaining <= 0:
                            break
                        attempt_tag = f"{cycle_id}-a{corr_idx + 1}"
                        syn_retry = self.synthesize_patch_for_finding(
                            finding,
                            attempt_budget_remaining=attempts_remaining,
                        )
                        attempts_remaining -= int(syn_retry.get("attempts_used") or 0)
                        if not syn_retry.get("synthesized"):
                            break
                        promo_retry = self.validate_and_promote_patch(attempt_tag, syn_retry["patch"])
                        round_rec = {
                            "round": corr_idx,
                            "provider": syn_retry.get("provider"),
                            "root_cause": syn_retry["patch"].get("root_cause"),
                            "promotion": promo_retry,
                        }
                        correction_rounds.append(round_rec)
                        rec["self_correction_retry"] = round_rec
                        if promo_retry.get("promoted"):
                            promo = promo_retry
                            rec["promotion"] = promo_retry
                            rec["root_cause"] = syn_retry["patch"].get("root_cause")
                            self._mark_wip_resolved(f_code, attempt_tag, promo_retry.get("modified_files") or [])
                            break
                        retry_reason = str(promo_retry.get("reason") or "")
                        if _is_boundary_block(retry_reason):
                            boundary_violation = True
                            break
                        rec["retained_wip_path"] = self._save_wip_attempt(
                            f_code,
                            attempt_tag,
                            syn_retry.get("provider"),
                            syn_retry["patch"],
                            retry_reason,
                        )
                    if correction_rounds:
                        rec["self_correction_rounds"] = correction_rounds

                    synthesis_results.append(rec)
                    if promo.get("promoted"):
                        promotions.append(rec)
                    elif promo.get("rolled_back"):
                        rollbacks.append(rec)

            det_findings = list(sweep.get("actionable_findings") or [])
            _execute_findings_queue(det_findings)

            # Phase 1.5: Open-Ended Zero-Anchoring AI Anomaly Explorer (requires 1 discovery + 3 solve/retry budget)
            if not remediate_only and attempts_remaining >= (2 + MIN_SELF_CORRECTION_ROUNDS_PER_FINDING):
                should_open_discover = (
                    open_ai_discovery
                    if open_ai_discovery is not None
                    else (not det_findings or len(self._build_editable_module_catalog()) >= 5)
                )
                if should_open_discover:
                    open_discovery_result = self.discover_open_ended_anomalies_via_ai(
                        sweep,
                        attempt_budget_remaining=1,
                    )
                    attempts_remaining -= int(open_discovery_result.get("attempts_used") or 0)
                    ai_findings = list(open_discovery_result.get("discovered") or [])
                    if ai_findings:
                        sweep["actionable_findings"] = [*det_findings, *ai_findings]
                        sweep["summary"]["actionable_finding_count"] = len(sweep["actionable_findings"])
                        _execute_findings_queue(ai_findings)

            finished_dt = now_dt if now is not None else utcnow()
            completed_bp_date = (
                prev_status.get("last_completed_budapest_date")
                if remediate_only
                else today_bp
            )

            unresolved_codes = [
                str(r.get("finding_code"))
                for r in synthesis_results
                if isinstance(r, dict)
                and r.get("finding_code")
                and not ((r.get("promotion") or {}).get("promoted"))
                and str(r.get("reason") or "") != "skipped_unmocked_cli_in_pytest"
                and not str(((r.get("promotion") or {}).get("reason") or "")).startswith((
                    "protected_file_forbidden",
                    "database_or_data_mutation_forbidden",
                    "existing_test_modification_forbidden",
                    "path_traversal_forbidden",
                ))
            ]

            prev_cont = prev_status.get("pending_continuation") if isinstance(prev_status.get("pending_continuation"), dict) else {}
            was_same_day_cont = (
                not force
                and not remediate_only
                and prev_status.get("last_completed_budapest_date") == today_bp
                and prev_cont.get("budapest_date") == today_bp
            )
            cont_count_today = (
                int(prev_cont.get("continuation_count_today") or 0) + (1 if was_same_day_cont else 0)
                if prev_cont.get("budapest_date") == today_bp
                else 0
            )
            pending_continuation: Optional[Dict[str, Any]] = None
            if not remediate_only and unresolved_codes:
                if cont_count_today < MAX_INTRADAY_CONTINUATIONS:
                    backoff_hours = 4 * (2 ** cont_count_today)  # 4h, then 8h
                    pending_continuation = {
                        "budapest_date": today_bp,
                        "unresolved_codes": unresolved_codes,
                        "continuation_count_today": cont_count_today,
                        "next_continuation_at": (finished_dt + timedelta(hours=backoff_hours)).isoformat(),
                    }
                else:
                    pending_continuation = {
                        "budapest_date": today_bp,
                        "unresolved_codes": unresolved_codes,
                        "continuation_count_today": cont_count_today,
                        "next_continuation_at": None,
                    }

            mode_label = (
                "remediate_only"
                if remediate_only
                else ("forced" if force else ("continuation_retry" if was_same_day_cont else "scheduled_daily"))
            )
            receipt = {
                "state": "completed",
                "mode": mode_label,
                "cycle_id": cycle_id,
                "started_at": now_dt.isoformat(),
                "last_run_at": finished_dt.isoformat(),
                "last_completed_budapest_date": completed_bp_date,
                "target_hour_bp": self.target_hour_bp,
                "target_minute_bp": self.target_minute_bp,
                "summary": sweep["summary"],
                "remediations_executed": sweep["remediations_executed"],
                "open_ended_ai_discovery": {
                    "discovered_count": len(open_discovery_result.get("discovered") or []),
                    "provider": open_discovery_result.get("provider"),
                    "attempts_used": int(open_discovery_result.get("attempts_used") or 0),
                    "codes": [f.get("code") for f in (open_discovery_result.get("discovered") or [])],
                },
                "pending_continuation": pending_continuation,
                "synthesis_attempts_used": (0 if remediate_only else MAX_SYNTHESIS_ATTEMPTS_PER_RUN - attempts_remaining),
                "promoted_patch_count": len(promotions),
                "rolled_back_patch_count": len(rollbacks),
                "synthesis_results": synthesis_results,
                "pillars": sweep["pillars"],
            }
            self.rsi_dir.mkdir(parents=True, exist_ok=True)
            atomic_json(self.status_path, {
                "state": "completed",
                "last_cycle_id": cycle_id,
                "last_run_at": receipt["last_run_at"],
                "last_completed_budapest_date": completed_bp_date,
                "target_hour_bp": self.target_hour_bp,
                "target_minute_bp": self.target_minute_bp,
                "last_mode": receipt["mode"],
                "summary": sweep["summary"],
                "remediations_executed": sweep["remediations_executed"],
                "promoted_patch_count": len(promotions),
                "rolled_back_patch_count": len(rollbacks),
                "pending_continuation": pending_continuation,
            })
            self._append_journal(receipt)
            return receipt


def spawn_detached_rsi_run(root: Optional[Path] = None, *, force: bool = False) -> Dict[str, Any]:
    """Spawns a non-blocking detached background subprocess for AutonomousRSIEngine."""
    engine = AutonomousRSIEngine(root)
    if engine.is_locked():
        return {"started": False, "busy": True, "reason": "daily_rsi_lock_held"}
    if not force and not engine.is_due_today():
        return {"started": False, "busy": False, "reason": "already_completed_or_before_target_hour"}

    logs_dir = engine.data_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / "rsi-daily.log"
    venv_py = engine.root / ".venv" / "bin" / "python"
    python_bin = str(venv_py) if venv_py.is_file() else sys.executable
    flag = "--force" if force else "--run-if-due"
    default_path = "/Users/belavarga/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    cur_path = os.environ.get("PATH", "")
    merged_path = f"{default_path}:{cur_path}" if cur_path else default_path
    env = {**os.environ, "PYTHONPATH": str(engine.root / "src"), "PATH": merged_path}

    fd = os.open(str(log_path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        proc = subprocess.Popen(
            [python_bin, "-m", "betting_engine.autonomous_rsi_engine", flag],
            cwd=str(engine.root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=fd,
            stderr=fd,
            start_new_session=True,
        )
    finally:
        os.close(fd)

    return {
        "started": True,
        "busy": False,
        "pid": proc.pid,
        "flag": flag,
        "log_path": str(log_path),
    }


def main(argv: Optional[List[str]] = None) -> int:
    setup_verbose_logging()
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--force", action="store_true", help="Force immediate daily RSI execution.")
    group.add_argument("--run-if-due", action="store_true", help="Run only if today's Budapest sweep is due.")
    group.add_argument("--audit-only", action="store_true", help="Read-only 4-pillar sweep with zero mutations.")
    group.add_argument(
        "--remediate-only",
        action="store_true",
        help="Execute 4-pillar sweep + deterministic safe remediations and record receipt without AI CLI calls.",
    )
    parser.add_argument("--root", type=Path, default=None, help="Optional project root override.")
    args = parser.parse_args(argv)

    engine = AutonomousRSIEngine(args.root)
    t0 = time.monotonic()
    with trace_scope(component="autonomous_rsi_engine", stage="daily_cycle"):
        if args.audit_only:
            res = engine.run_daily_cycle(audit_only=True)
        elif args.remediate_only:
            res = engine.run_daily_cycle(force=True, remediate_only=True)
        elif args.force:
            res = engine.run_daily_cycle(force=True)
        else:
            res = engine.run_daily_cycle(force=False)
        get_verbose_logger().trace_stage(
            "autonomous_rsi_engine",
            "daily_cycle",
            status=str(res.get("status", "completed")) if isinstance(res, dict) else "completed",
            duration_ms=(time.monotonic() - t0) * 1000.0,
            metrics={"anomalies": len(res.get("anomalies", [])) if isinstance(res, dict) else 0},
        )
    print(json.dumps(res, indent=2, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
