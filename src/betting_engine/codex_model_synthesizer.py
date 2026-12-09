"""Autonomous Codex (GPT-6-Astra) Model Synthesizer & Code Generator.

Generates, validates, and screens real executable Python candidate models
derived from quantitative literature and mathematical formulations for demoted
and high-priority market segments.

Enforces:
- Strict AST safety sandbox (no dangerous imports, pure mathematical code).
- Pre-flight mathematical axioms & latency checks (validate_candidate_model).
- Leak-free Walk-Forward Crucible out-of-sample backtesting on 97k+ historical wagers.
- Automatic registration into the Shadow Incubator ($0.00 virtual stakes) for proven candidates.
"""
from __future__ import annotations
import ast
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import selectors
import signal
import sqlite3
import subprocess
import tempfile
import textwrap
import time
from typing import Any, Dict, List, Optional, Tuple, Type

from . import ai_delegation as _ai_delegation_mod
from .ai_delegation import invoke, decode, read, file_lock
from .verbose_logger import trace_swallowed

_REAL_INVOKE = _ai_delegation_mod.invoke
_REAL_FILE_LOCK = _ai_delegation_mod.file_lock
_REAL_POPEN = subprocess.Popen
_CIRCUIT_BREAKER_MEM_CACHE: Dict[str, Tuple[int, Dict[str, Any]]] = {}


def _parse_utc_timestamp(ts_val: Any) -> Optional[datetime]:
    """Parses ISO-8601 or SQLite UTC timestamp strings into timezone-aware UTC datetime."""
    if not ts_val or not isinstance(ts_val, str):
        return None
    s = ts_val.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None
from .ai_feedback_loop import AIFeedbackLoopManager, AIFeedbackRecord
from .dynamic_model_registry import DynamicArchetypeRegistry
from .historical_trainer import (
    HistoricalCandidateTrainer,
    compute_game_aggregated_oos_metrics,
    count_distinct_wager_games,
    enrich_wager_context,
    extract_wager_game_id,
    get_default_segment_context,
    split_wagers_chronologically_by_game,
)
from .market_autopsy import MarketAutopsy, MarketAutopsyAnalyzer, TargetedSynthesisBriefBuilder
from .providers import DATA
from .sandbox_models.base import (
    BaseCandidateModel,
    DiscreteDistribution,
    build_universal_score_lattice,
    ClaytonCopula,
    GumbelCopula,
    FrankCopula,
    GaussianCopula,
    build_copula_score_lattice,
    WeibullRenewalHazard,
    ZeroInflatedPoisson,
    ZeroInflatedNegativeBinomial,
    JamesSteinShrinkage,
    EmpiricalBayesPoissonRate,
    KalmanRatingTracker,
    TemperatureScaler,
    continuous_fractional_kelly,
)
from .sandbox_models.validator import validate_candidate_model
from .tournament_engine import TournamentEngine, normalize_segment_key

log = logging.getLogger(__name__)


SYNTHESIS_LOG_FILE = DATA / "research" / "codex_model_syntheses.jsonl"
GENERATED_MODELS_DIR = Path(__file__).resolve().parent / "sandbox_models" / "generated"
DELEGATION_CONFIG = Path("config/ai_delegation.json")

DISALLOWED_MODULES = {
    'os', 'sys', 'subprocess', 'shutil', 'socket', 'urllib', 'requests',
    'http', 'asyncio', 'multiprocessing', 'ctypes', 'pickle', 'pty', 'builtins'
}


@dataclass
class SynthesizedModelRecord:
    model_id: str
    segment_key: str
    class_name: str
    source_code: str
    generator_provider: str
    rationale: str
    syntax_valid: bool
    safety_valid: bool
    validation_passed: bool
    validation_errors: List[str]
    oos_sample_size: int = 0
    oos_win_rate: float = 0.0
    oos_simulated_roi: float = 0.0
    oos_delta_brier: float = 0.0
    oos_max_drawdown: float = 0.0
    crucible_passed: bool = False
    is_admitted_to_incubator: bool = False
    synthesized_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    failure_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _fix_indentation(code: str) -> str:
    """Attempts to recover from mixed or unexpected indentation in LLM-generated code."""
    try:
        ast.parse(code)
        return code
    except SyntaxError as e:
        if 'unexpected indent' not in str(e):
            return code

    lines = code.splitlines()
    in_doc = False
    q_char = None
    code_lines_indices = []
    for i, line in enumerate(lines):
        s = line.strip()
        if not s:
            continue
        if not in_doc and (s.startswith('"""') or s.startswith("'''")):
            q_char = '"""' if s.startswith('"""') else "'''"
            if s.count(q_char) < 2:
                in_doc = True
            continue
        if in_doc:
            if q_char in line:
                in_doc = False
            continue
        code_lines_indices.append(i)

    if not code_lines_indices:
        return code

    first_idx = code_lines_indices[0]
    first_line = lines[first_idx]
    first_indent = len(first_line) - len(first_line.lstrip())
    if first_indent > 0:
        new_lines = list(lines[:first_idx])
        for l in lines[first_idx:]:
            if len(l) >= first_indent and l[:first_indent] == ' ' * first_indent:
                new_lines.append(l[first_indent:])
            elif not l.strip():
                new_lines.append('')
            else:
                new_lines.append(l)
        cand = '\n'.join(new_lines)
        try:
            ast.parse(cand)
            return cand
        except Exception as _sw_exc:
            trace_swallowed('codex_model_synthesizer', '_fix_indentation:L178', _sw_exc)
    return code


def _inject_imports_safely(code: str, new_imports: List[str]) -> str:
    """Injects imports after any __future__ statements and module docstrings, preserving syntax validity."""
    if not new_imports:
        return code

    import_block = "\n".join(new_imports) + "\n"
    lines = code.splitlines()
    insert_idx = 0

    in_triple_quotes = False
    quote_char = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            if not in_triple_quotes:
                insert_idx = i + 1
            continue
        if not in_triple_quotes and (stripped.startswith('"""') or stripped.startswith("'''")):
            quote_char = '"""' if stripped.startswith('"""') else "'''"
            if stripped.count(quote_char) >= 2:
                insert_idx = i + 1
                continue
            else:
                in_triple_quotes = True
                continue
        if in_triple_quotes:
            if quote_char in line:
                in_triple_quotes = False
                insert_idx = i + 1
            continue
        if stripped.startswith("from __future__"):
            insert_idx = i + 1
            continue
        break

    prefix = "\n".join(lines[:insert_idx])
    suffix = "\n".join(lines[insert_idx:])
    return (prefix + "\n" if prefix else "") + import_block + suffix


def extract_clean_code(answer: str) -> str:
    """Robustly extracts executable Python source code from LLM response text."""
    if not answer or not answer.strip():
        return ""
    text = answer.strip()

    # Strip XML/HTML tool invocation tags (such as <invoke...>, <thinking...>, <antThinking...>)
    text = re.sub(r'<invoke\b[^>]*>.*?</invoke>', '', text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'<invoke\b[^>]*>.*', '', text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'<thinking\b[^>]*>.*?</thinking>', '', text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'<antThinking\b[^>]*>.*?</antThinking>', '', text, flags=re.DOTALL | re.IGNORECASE)
    text = text.strip()

    import textwrap
    code = ""
    # 1. Closed code blocks: prioritize block containing 'class '
    blocks = re.findall(r'```(?:python)?\s*\n(.*?)\n```', text, re.DOTALL | re.IGNORECASE)
    for b in blocks:
        if 'class ' in b:
            code = textwrap.dedent(b).strip()
            break
    if not code and blocks:
        for b in blocks:
            if b.strip():
                code = textwrap.dedent(b).strip()
                break

    if not code:
        inline_blocks = re.findall(r'```(?:python)?\s*(.*?)\s*```', text, re.DOTALL | re.IGNORECASE)
        for b in inline_blocks:
            if 'class ' in b:
                code = textwrap.dedent(b).strip()
                break

    # 2. Unclosed code block: starts with ```python or ``` but never closed
    if not code:
        unclosed = re.search(r'```(?:python)?\s*\n(.*)', text, re.DOTALL | re.IGNORECASE)
        if unclosed and 'class ' in unclosed.group(1):
            code = textwrap.dedent(unclosed.group(1)).strip()

    # 3. No fences: check if full text is already valid Python or find first top-level statement outside docstrings
    if not code:
        try:
            ast.parse(text)
            if 'class ' in text:
                code = text
        except SyntaxError as _sw_exc:
            trace_swallowed('codex_model_synthesizer', 'extract_clean_code:L269', _sw_exc)
    if not code:
        lines = text.splitlines()
        code_start_idx = None
        in_doc = False
        doc_delim = '"""'
        for idx, line in enumerate(lines):
            stripped = line.strip()
            if not in_doc and (stripped.startswith('"""') or stripped.startswith("'''")):
                doc_delim = '"""' if stripped.startswith('"""') else "'''"
                if stripped.count(doc_delim) < 2:
                    in_doc = True
                continue
            if in_doc:
                if doc_delim in stripped:
                    in_doc = False
                continue
            if stripped.startswith(('import ', 'from ', 'class ', 'def ', '@')):
                code_start_idx = idx
                break

        if code_start_idx is not None:
            candidate_lines = lines[code_start_idx:]
            cand = textwrap.dedent("\n".join(candidate_lines)).strip()
            if 'class ' in cand:
                code = cand

    if not code:
        return ""

    # Strip markdown blockquote prefixes if present
    if code.startswith('>'):
        code = '\n'.join(re.sub(r'^>\s?', '', line) for line in code.splitlines())
    code = textwrap.dedent(code).strip()
    code = _fix_indentation(code)

    # Collect needed normalization imports
    required_injections: List[str] = []

    # Auto-normalize base candidate imports if used
    if 'DiscreteDistribution' in code or 'build_universal_score_lattice' in code or 'BaseCandidateModel' in code:
        if 'from betting_engine.sandbox_models.base import' in code:
            code = re.sub(
                r'from betting_engine\.sandbox_models\.base import (?:\([^)]*\)|[^\n]+)',
                'from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice',
                code,
                flags=re.DOTALL
            )
        elif 'from betting_engine.sandbox_models.base' not in code:
            required_injections.append('from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice')

    # Auto-normalize quant primitives imports if referenced
    quant_names = [
        'ClaytonCopula', 'GumbelCopula', 'FrankCopula', 'GaussianCopula',
        'build_copula_score_lattice', 'WeibullRenewalHazard', 'ZeroInflatedPoisson',
        'ZeroInflatedNegativeBinomial', 'JamesSteinShrinkage', 'EmpiricalBayesPoissonRate',
        'KalmanRatingTracker', 'TemperatureScaler', 'continuous_fractional_kelly'
    ]
    used_primitives = [p for p in quant_names if p in code and f'import {p}' not in code and '*' not in code]
    if used_primitives:
        required_injections.append(f"from betting_engine.quant_primitives import {', '.join(used_primitives)}")

    if required_injections:
        code = _inject_imports_safely(code, required_injections)

    return code


def check_ast_safety(source_code: str) -> Tuple[bool, Optional[str], Optional[str]]:
    """Analyzes Python code AST for security compliance and finds candidate class name.
    
    Returns:
        (is_safe, candidate_class_name, error_message)
    """
    if not source_code or not source_code.strip():
        return False, None, "No candidate class definition found in response"

    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        source_code = _fix_indentation(source_code)
        try:
            tree = ast.parse(source_code)
        except SyntaxError as e2:
            return False, None, f"SyntaxError in generated code: {e2}"

    candidate_class = None

    for node in ast.walk(tree):
        # Disallow dangerous imports
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_pkg = alias.name.split('.')[0]
                if root_pkg in DISALLOWED_MODULES:
                    return False, None, f"Security violation: disallowed import '{root_pkg}'"
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                root_pkg = node.module.split('.')[0]
                if root_pkg in DISALLOWED_MODULES:
                    return False, None, f"Security violation: disallowed from-import '{root_pkg}'"

        # Disallow exec, eval, open calls, and dangerous __import__ calls
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                func_id = node.func.id
                if func_id in ('eval', 'exec', 'open'):
                    return False, None, f"Security violation: disallowed function call '{func_id}'"
                if func_id == '__import__':
                    if not node.args:
                        return False, None, "Security violation: empty __import__ call"
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        mod_root = arg0.value.split('.')[0]
                        if mod_root in DISALLOWED_MODULES:
                            return False, None, f"Security violation: disallowed dynamic import '{mod_root}'"
                    else:
                        return False, None, "Security violation: dynamic non-literal __import__ call"

        # Find class that inherits from BaseCandidateModel
        if isinstance(node, ast.ClassDef):
            for base in node.bases:
                base_name = getattr(base, 'id', None) or getattr(base, 'attr', None)
                if base_name in ('BaseCandidateModel',):
                    candidate_class = node.name

    if not candidate_class:
        return False, None, "No class inheriting from BaseCandidateModel was defined in source."

    # Validate that the source code has zero undefined referenced globals via symtable
    try:
        import symtable
        import builtins
        sandbox_primitives = {
            'BaseCandidateModel', 'DiscreteDistribution', 'build_universal_score_lattice',
            'ClaytonCopula', 'GumbelCopula', 'FrankCopula', 'GaussianCopula',
            'build_copula_score_lattice', 'WeibullRenewalHazard', 'ZeroInflatedPoisson',
            'ZeroInflatedNegativeBinomial', 'JamesSteinShrinkage', 'EmpiricalBayesPoissonRate',
            'KalmanRatingTracker', 'TemperatureScaler', 'continuous_fractional_kelly'
        }
        allowed_builtins = set(dir(builtins)) | {
            '__file__', '__name__', '__doc__', '__package__', '__path__', '__class__',
            '__spec__', '__loader__', '__builtins__', '__cached__', '__conditional_annotations__'
        } | sandbox_primitives
        st = symtable.symtable(source_code, '<synthesized>', 'exec')
        top_symbols = set()
        for sym in st.get_symbols():
            if sym.is_assigned() or sym.is_imported() or sym.is_namespace():
                top_symbols.add(sym.get_name())
        has_star_import = any(
            isinstance(node, ast.ImportFrom) and any(alias.name == '*' for alias in node.names)
            for node in ast.walk(tree)
        )
        if not has_star_import:
            undefined = []
            def _check_table(t):
                if t.get_name() == '__annotate__':
                    return
                for sym in t.get_symbols():
                    s_name = sym.get_name()
                    if sym.is_global() and sym.is_referenced():
                        if s_name not in top_symbols and s_name not in allowed_builtins:
                            undefined.append(s_name)
                for child in t.get_children():
                    _check_table(child)
            _check_table(st)
            if undefined:
                return False, None, f"Undefined globals in synthesized code: {undefined}"
    except SyntaxError as e:
        return False, None, f"SyntaxError in symtable check: {e}"
    except Exception as _sw_exc:
        trace_swallowed('codex_model_synthesizer', 'check_ast_safety:L439', _sw_exc)

    return True, candidate_class, None


def instantiate_synthesized_class(
    source_code: str,
    class_name: str,
    **kwargs
) -> BaseCandidateModel:
    """Safely executes source code in isolated scope and instantiates the candidate model."""
    import sys
    import types

    mod_name = f"__codex_sandbox_{class_name}__"
    mod = types.ModuleType(mod_name)

    exec_scope: Dict[str, Any] = {
        'BaseCandidateModel': BaseCandidateModel,
        'DiscreteDistribution': DiscreteDistribution,
        'build_universal_score_lattice': build_universal_score_lattice,
        'ClaytonCopula': ClaytonCopula,
        'GumbelCopula': GumbelCopula,
        'FrankCopula': FrankCopula,
        'GaussianCopula': GaussianCopula,
        'build_copula_score_lattice': build_copula_score_lattice,
        'WeibullRenewalHazard': WeibullRenewalHazard,
        'ZeroInflatedPoisson': ZeroInflatedPoisson,
        'ZeroInflatedNegativeBinomial': ZeroInflatedNegativeBinomial,
        'JamesSteinShrinkage': JamesSteinShrinkage,
        'EmpiricalBayesPoissonRate': EmpiricalBayesPoissonRate,
        'KalmanRatingTracker': KalmanRatingTracker,
        'TemperatureScaler': TemperatureScaler,
        'continuous_fractional_kelly': continuous_fractional_kelly,
        '__name__': mod_name,
    }
    mod.__dict__.update(exec_scope)
    sys.modules[mod_name] = mod

    code_obj = compile(source_code, filename=f"<{mod_name}>", mode="exec")
    exec(code_obj, mod.__dict__)

    if class_name not in mod.__dict__:
        raise ValueError(f"Class '{class_name}' not found in executed namespace.")

    cls = mod.__dict__[class_name]
    return cls(**kwargs)


def _read_circuit_breaker_file(cb_path: Path) -> Dict[str, Any]:
    cache_key = str(cb_path.resolve())
    try:
        if not cb_path.exists():
            _CIRCUIT_BREAKER_MEM_CACHE.pop(cache_key, None)
            return {}
        st = cb_path.stat()
        cached = _CIRCUIT_BREAKER_MEM_CACHE.get(cache_key)
        if cached is not None and cached[0] == st.st_mtime_ns:
            return dict(cached[1])
        data = json.loads(cb_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            _CIRCUIT_BREAKER_MEM_CACHE[cache_key] = (st.st_mtime_ns, dict(data))
            return dict(data)
    except Exception as e_cb:
        log.debug("[QUOTA-GUARD] Could not read provider circuit breaker %s: %s", cb_path, e_cb)
    return {}


def _write_circuit_breaker_file(cb_path: Path, state_dict: Dict[str, Any]) -> None:
    cache_key = str(cb_path.resolve())
    try:
        cb_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = cb_path.with_name(f".{cb_path.name}.{os.getpid()}.tmp")
        tmp_file.write_text(json.dumps(state_dict, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp_file, cb_path)
        st = cb_path.stat()
        _CIRCUIT_BREAKER_MEM_CACHE[cache_key] = (st.st_mtime_ns, dict(state_dict))
    except Exception as e_cb:
        log.debug("[QUOTA-GUARD] Could not persist provider circuit breaker %s: %s", cb_path, e_cb)
        _CIRCUIT_BREAKER_MEM_CACHE[cache_key] = (-1, dict(state_dict))


def is_provider_circuit_open(
    provider: str,
    data_dir: Path = DATA,
    now_epoch: Optional[float] = None,
    enforce_in_pytest: bool = False,
) -> bool:
    """Shared cross-process provider circuit-breaker check (safe for council, auditor & synthesizer)."""
    d_path = Path(data_dir)
    if "PYTEST_CURRENT_TEST" in os.environ and not enforce_in_pytest:
        try:
            if d_path.resolve() == DATA.resolve():
                return False
        except Exception:
            return False
    state_dict = _read_circuit_breaker_file(d_path / "ai_provider_circuit_breaker.json")
    entry = state_dict.get(provider)
    if not isinstance(entry, dict):
        return False
    now_val = float(now_epoch if now_epoch is not None else time.time())
    until_epoch = float(entry.get("cooldown_until_epoch") or 0.0)
    if until_epoch > now_val:
        log.debug(
            "[QUOTA-GUARD] Provider '%s' circuit open (consecutive_failures=%d, remaining=%.0fs)",
            provider,
            int(entry.get("consecutive_failures") or 0),
            until_epoch - now_val,
        )
        return True
    return False


def record_provider_cli_outcome(
    provider: str,
    decode_state: str,
    returncode: Optional[int] = None,
    data_dir: Path = DATA,
    now_epoch: Optional[float] = None,
    enforce_in_pytest: bool = False,
) -> None:
    """Shared lock-serialized update to data/ai_provider_circuit_breaker.json."""
    d_path = Path(data_dir)
    if "PYTEST_CURRENT_TEST" in os.environ and not enforce_in_pytest:
        try:
            if d_path.resolve() == DATA.resolve():
                return
        except Exception:
            return
    cb_path = d_path / "ai_provider_circuit_breaker.json"
    locks_dir = d_path / "development" / "ai-locks"
    locks_dir.mkdir(parents=True, exist_ok=True)
    now_val = float(now_epoch if now_epoch is not None else time.time())
    now_iso = datetime.fromtimestamp(now_val, timezone.utc).isoformat()
    with _REAL_FILE_LOCK(locks_dir / "circuit_breaker.lock", timeout=5.0):
        state_dict = _read_circuit_breaker_file(cb_path)
        prev = state_dict.get(provider) if isinstance(state_dict.get(provider), dict) else {}
        if decode_state == "received_unreviewed":
            if prev.get("consecutive_failures", 0) or prev.get("cooldown_until_epoch", 0.0):
                state_dict[provider] = {
                    "consecutive_failures": 0,
                    "cooldown_until_epoch": 0.0,
                    "cooldown_until": None,
                    "last_failure_state": None,
                    "last_returncode": returncode,
                    "updated_at": now_iso,
                }
                _write_circuit_breaker_file(cb_path, state_dict)
            return
        consec = int(prev.get("consecutive_failures") or 0) + 1
        cooldown_sec = 2700.0 if consec <= 2 else 7200.0
        until_epoch = now_val + cooldown_sec
        until_iso = datetime.fromtimestamp(until_epoch, timezone.utc).isoformat()
        state_dict[provider] = {
            "consecutive_failures": consec,
            "cooldown_until_epoch": until_epoch,
            "cooldown_until": until_iso,
            "last_failure_state": str(decode_state or "cli_error"),
            "last_returncode": returncode,
            "updated_at": now_iso,
        }
        _write_circuit_breaker_file(cb_path, state_dict)
        log.info(
            "[QUOTA-GUARD] Tripped '%s' circuit breaker for %.0fm (consecutive_failures=%d, state=%s, rc=%s)",
            provider,
            cooldown_sec / 60.0,
            consec,
            decode_state,
            returncode,
        )


def _is_archetype_compatible_with_target(
    arch_name: str,
    arch_category: str,
    target_league: str,
    target_family: str,
) -> bool:
    """Prevents cross-family or cross-sport mismatch when mounting distilled archetypes."""
    cls_l = re.sub(r'^(?:distilled_|dynamic_)', '', str(arch_name or '').lower())
    cat_l = str(arch_category or '').lower()
    lg_u = str(target_league or '').upper().strip()
    fam_l = str(target_family or '').lower().split(':')[-1].strip()

    # 1. Sport-domain compatibility
    if 'baseball' in cls_l or bool(re.search(r'(?<!w)inning', cls_l)):
        if lg_u not in ('MLB', 'NCAA_BASEBALL'):
            return False
    if 'tennis' in cls_l or 'markovchaintennis' in cls_l:
        if lg_u not in ('ATP', 'WTA', 'CHALLENGER') and 'tennis' not in fam_l and 'set' not in fam_l:
            return False

    # 2. Family-specific compatibility (general joint/lattice/copula score models remain broadly compatible)
    is_joint = any(k in cls_l or k in cat_l for k in ('lattice', 'bivariate', 'copula', 'dixoncoles', 'skellam', 'joint'))
    if 'awaytotal' in cls_l or 'away_total' in cls_l:
        return fam_l in ('away_total', 'team_total')
    if 'hometotal' in cls_l or 'home_total' in cls_l:
        return fam_l in ('home_total', 'team_total')
    if 'teamtotal' in cls_l or 'team_total' in cls_l:
        return fam_l in ('home_total', 'away_total', 'team_total')
    if ('btts' in cls_l or 'bothscore' in cls_l or 'both_score' in cls_l) and not is_joint:
        return 'both' in fam_l or fam_l == 'btts'
    if ('threeway' in cls_l or 'three_way' in cls_l or '1x2' in cls_l) and not is_joint:
        return fam_l in ('three_way', '1x2')
    if ('moneyline' in cls_l or 'winner' in cls_l) and 'total' not in cls_l and not is_joint:
        return fam_l in ('moneyline', 'winner', 'draw_no_bet', 'set_winner')
    if ('spread' in cls_l or 'handicap' in cls_l) and 'total' not in cls_l and not is_joint:
        return fam_l in ('spreads', 'handicap', 'asian_handicap', 'set_handicap')
    if ('totals' in cls_l or 'totalsets' in cls_l or 'hurdle' in cls_l) and not any(x in cls_l for x in ('spread', 'handicap', 'moneyline', 'threeway', 'winner')) and not is_joint:
        return 'total' in fam_l
    return True


class CodexModelSynthesizer:
    """Autonomous generator that prompts Codex (or algorithmic synthesis) to write quantitative models."""

    def __init__(self, data_dir: Path = DATA, db_path: Optional[Path] = None):
        self.data_dir = Path(data_dir)
        inc_db = Path(db_path) if db_path else (self.data_dir / "shadow_incubator.sqlite3")
        self.db_path = inc_db
        self.log_file = self.data_dir / "research" / "codex_model_syntheses.jsonl"
        self.circuit_breaker_file = self.data_dir / "ai_provider_circuit_breaker.json"
        self._enforce_quota_guards = False
        self._allow_real_cli_in_pytest = False
        self._local_circuit_state: Dict[str, Any] = {}
        self.tournament = TournamentEngine(self.data_dir, db_path=inc_db)
        self.trainer = HistoricalCandidateTrainer(inc_db)
        self.feedback_manager = AIFeedbackLoopManager(inc_db)
        self.autopsy_analyzer = MarketAutopsyAnalyzer(inc_db)
        self.brief_builder = TargetedSynthesisBriefBuilder()
        self.registry = DynamicArchetypeRegistry(db_path=inc_db)

    def _use_isolated_pytest_circuit_memory(self) -> bool:
        """Prevents production data/ai_provider_circuit_breaker.json from leaking into or out of pytest runs."""
        if "PYTEST_CURRENT_TEST" not in os.environ or self._enforce_quota_guards:
            return False
        try:
            return self.data_dir.resolve() == DATA.resolve()
        except Exception:
            return False

    def _locks_dir(self) -> Path:
        base = self.data_dir if ("PYTEST_CURRENT_TEST" in os.environ and self.data_dir != DATA) else DATA
        d = Path(base) / "development" / "ai-locks"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _load_provider_circuit_state(self) -> Dict[str, Any]:
        if self._use_isolated_pytest_circuit_memory():
            return dict(self._local_circuit_state)
        return _read_circuit_breaker_file(self.circuit_breaker_file)

    def _save_provider_circuit_state(self, state_dict: Dict[str, Any]) -> None:
        if self._use_isolated_pytest_circuit_memory():
            self._local_circuit_state = dict(state_dict)
            return
        with _REAL_FILE_LOCK(self._locks_dir() / "circuit_breaker.lock", timeout=5.0):
            _write_circuit_breaker_file(self.circuit_breaker_file, state_dict)

    def _is_provider_circuit_open(self, provider: str, now_epoch: Optional[float] = None) -> bool:
        """Returns True if provider is currently in CLI/quota failure cooldown."""
        if self._use_isolated_pytest_circuit_memory():
            entry = self._local_circuit_state.get(provider)
            if not isinstance(entry, dict):
                return False
            now_val = float(now_epoch if now_epoch is not None else time.time())
            return float(entry.get("cooldown_until_epoch") or 0.0) > now_val
        return is_provider_circuit_open(
            provider,
            data_dir=self.data_dir,
            now_epoch=now_epoch,
            enforce_in_pytest=True,
        )

    def _record_provider_cli_outcome(
        self,
        provider: str,
        decode_state: str,
        returncode: Optional[int] = None,
        now_epoch: Optional[float] = None,
    ) -> None:
        """Updates cross-process provider circuit breaker on CLI/quota failure or success."""
        if self._use_isolated_pytest_circuit_memory():
            now_val = float(now_epoch if now_epoch is not None else time.time())
            now_iso = datetime.fromtimestamp(now_val, timezone.utc).isoformat()
            prev = self._local_circuit_state.get(provider) if isinstance(self._local_circuit_state.get(provider), dict) else {}
            if decode_state == "received_unreviewed":
                if prev.get("consecutive_failures", 0) or prev.get("cooldown_until_epoch", 0.0):
                    self._local_circuit_state[provider] = {
                        "consecutive_failures": 0,
                        "cooldown_until_epoch": 0.0,
                        "cooldown_until": None,
                        "last_failure_state": None,
                        "last_returncode": returncode,
                        "updated_at": now_iso,
                    }
                return
            consec = int(prev.get("consecutive_failures") or 0) + 1
            cooldown_sec = 2700.0 if consec <= 2 else 7200.0
            until_epoch = now_val + cooldown_sec
            self._local_circuit_state[provider] = {
                "consecutive_failures": consec,
                "cooldown_until_epoch": until_epoch,
                "cooldown_until": datetime.fromtimestamp(until_epoch, timezone.utc).isoformat(),
                "last_failure_state": str(decode_state or "cli_error"),
                "last_returncode": returncode,
                "updated_at": now_iso,
            }
            return
        record_provider_cli_outcome(
            provider,
            decode_state,
            returncode=returncode,
            data_dir=self.data_dir,
            now_epoch=now_epoch,
            enforce_in_pytest=True,
        )

    def _check_segment_llm_cooldown(
        self,
        segment_key: str,
        now: Optional[datetime] = None,
    ) -> Tuple[bool, int]:
        """Checks per-segment exponential LLM cooldown (1 fail -> 6h, 2+ in 24h or 3+ in 72h -> 24h)."""
        if self._use_isolated_pytest_circuit_memory():
            return False, 0
        db_p = self.trainer.db_path
        if not db_p.exists():
            return False, 0
        canonical_seg = normalize_segment_key(segment_key) if "|" in str(segment_key) else str(segment_key)
        now_utc = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)

        try:
            with sqlite3.connect(f"file:{db_p.resolve()}?mode=ro", uri=True, timeout=3.0) as conn:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(ai_synthesis_feedback_loop)").fetchall()}
                if not cols or "created_at" not in cols or "crucible_passed" not in cols:
                    return False, 0
                has_prov = "generator_provider" in cols
                has_hyp = "claude_hypothesis" in cols
                sel_prov = "COALESCE(generator_provider, '')" if has_prov else "''"
                sel_hyp = "COALESCE(claude_hypothesis, '')" if has_hyp else "''"
                rows = conn.execute(
                    f"""
                    SELECT created_at, {sel_prov}, {sel_hyp}
                    FROM ai_synthesis_feedback_loop
                    WHERE segment_key IN (?, ?)
                      AND COALESCE(crucible_passed, 0) = 0
                    ORDER BY created_at DESC
                    LIMIT 50
                    """,
                    (segment_key, canonical_seg),
                ).fetchall()
        except Exception as e_cd:
            log.debug("[QUOTA-GUARD] Segment cooldown query skipped for %s: %s", canonical_seg, e_cd)
            return False, 0

        paid_providers = {"claude", "codex", "grok", "agy"}
        ages: List[float] = []
        for raw_ts, prov, hyp in rows:
            prov_l = str(prov or "").strip().lower()
            hyp_s = str(hyp or "").strip()
            is_paid_llm = (prov_l in paid_providers) or (bool(hyp_s) and prov_l != "distilled_ai_fast_lane")
            if not is_paid_llm:
                continue
            dt = _parse_utc_timestamp(raw_ts)
            if dt is None:
                continue
            age_sec = (now_utc - dt).total_seconds()
            if -60.0 <= age_sec <= 72 * 3600.0:
                ages.append(max(0.0, age_sec))

        if not ages:
            return False, 0

        latest_age = min(ages)
        failed_6h = sum(1 for a in ages if a < 6 * 3600.0)
        failed_24h = sum(1 for a in ages if a < 24 * 3600.0)
        failed_72h = len(ages)

        if (failed_24h >= 2 or failed_72h >= 3) and latest_age < 24 * 3600.0:
            return True, max(failed_24h, failed_72h)
        if failed_6h >= 1 and latest_age < 6 * 3600.0:
            return True, failed_6h
        return False, 0

    def _is_segment_llm_on_cooldown(self, segment_key: str, now: Optional[datetime] = None) -> bool:
        """Boolean helper for discovery/bridge/learning schedulers to deprioritize segments on LLM cooldown."""
        on_cd, _ = self._check_segment_llm_cooldown(segment_key, now=now)
        return on_cd

    def _check_segment_deterministic_cooldown(
        self,
        segment_key: str,
        now: Optional[datetime] = None,
    ) -> Tuple[bool, int]:
        """Enforces a 2-hour (7200s) cooldown when >= 2 deterministic R&D attempts failed in the last 2 hours."""
        if "PYTEST_CURRENT_TEST" in os.environ and not getattr(self, "_enforce_deterministic_cooldown", False):
            return False, 0
        db_p = self.trainer.db_path
        if not db_p.exists():
            return False, 0
        canonical_seg = normalize_segment_key(segment_key) if "|" in str(segment_key) else str(segment_key)
        now_utc = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
        try:
            with sqlite3.connect(f"file:{db_p.resolve()}?mode=ro", uri=True, timeout=3.0) as conn:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(ai_synthesis_feedback_loop)").fetchall()}
                if not cols or "created_at" not in cols or "crucible_passed" not in cols or "generator_provider" not in cols:
                    return False, 0
                rows = conn.execute(
                    """
                    SELECT created_at, COALESCE(generator_provider, '')
                    FROM ai_synthesis_feedback_loop
                    WHERE segment_key IN (?, ?)
                      AND COALESCE(crucible_passed, 0) = 0
                      AND LOWER(COALESCE(generator_provider, '')) IN (
                          'algorithmic_codex_engine',
                          'evolutionary_crossover_engine',
                          'algorithmic_fallback',
                          'distilled_ai_fast_lane'
                      )
                    ORDER BY created_at DESC
                    LIMIT 20
                    """,
                    (segment_key, canonical_seg),
                ).fetchall()
        except Exception:
            return False, 0

        det_fails_2h = 0
        for raw_ts, _ in rows:
            dt = _parse_utc_timestamp(raw_ts)
            if dt is None:
                continue
            age_sec = (now_utc - dt).total_seconds()
            if -60.0 <= age_sec < 7200.0:
                det_fails_2h += 1
        return (det_fails_2h >= 2, det_fails_2h)

    def _get_cached_domain_notes(
        self,
        segment_key: str,
        now: Optional[datetime] = None,
    ) -> Tuple[Optional[str], Optional[str], int]:
        """Reuses 7-day cached claude_hypothesis & grok_critique (>=40 chars) at 0 token cost."""
        if self._use_isolated_pytest_circuit_memory():
            return None, None, 0
        db_p = self.trainer.db_path
        if not db_p.exists():
            return None, None, 0
        canonical_seg = normalize_segment_key(segment_key) if "|" in str(segment_key) else str(segment_key)
        now_utc = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)

        try:
            with sqlite3.connect(f"file:{db_p.resolve()}?mode=ro", uri=True, timeout=3.0) as conn:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(ai_synthesis_feedback_loop)").fetchall()}
                if not cols or "created_at" not in cols:
                    return None, None, 0
                sel_hyp = "claude_hypothesis" if "claude_hypothesis" in cols else "NULL"
                sel_grok = "grok_critique" if "grok_critique" in cols else "NULL"
                sel_prov = "COALESCE(generator_provider, '')" if "generator_provider" in cols else "''"
                rows = conn.execute(
                    f"""
                    SELECT created_at, {sel_hyp}, {sel_grok}, {sel_prov}
                    FROM ai_synthesis_feedback_loop
                    WHERE segment_key IN (?, ?)
                    ORDER BY created_at DESC
                    LIMIT 25
                    """,
                    (segment_key, canonical_seg),
                ).fetchall()
        except Exception as e_cache:
            log.debug("[QUOTA-GUARD] Cached domain notes query skipped for %s: %s", canonical_seg, e_cache)
            return None, None, 0

        cached_hyp: Optional[str] = None
        cached_grok: Optional[str] = None
        prior_llm_7d = 0
        paid_providers = {"claude", "codex", "grok", "agy"}

        for raw_ts, hyp, grok, prov in rows:
            dt = _parse_utc_timestamp(raw_ts)
            if dt is None:
                continue
            age_sec = (now_utc - dt).total_seconds()
            if age_sec < -60.0 or age_sec > 7 * 86400.0:
                continue
            prov_l = str(prov or "").strip().lower()
            hyp_s = str(hyp or "").strip()
            grok_s = str(grok or "").strip()
            if prov_l in paid_providers or (hyp_s and prov_l != "distilled_ai_fast_lane"):
                prior_llm_7d += 1
            if cached_hyp is None and len(hyp_s) >= 40:
                cached_hyp = hyp_s
            if cached_grok is None and len(grok_s) >= 40:
                cached_grok = grok_s

        return cached_hyp, cached_grok, prior_llm_7d

    def _append_log(self, record: SynthesizedModelRecord) -> None:
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self.log_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record.to_dict()) + "\n")
        except Exception as e_log:
            log.debug("[SYNTH-LOG] Failed to write synthesis log record to %s: %s", self.log_file, e_log)

    def _generate_algorithmic_archetype(
        self,
        league: str,
        scope: str,
        family: str,
        model_id: str,
        archetype_hint: Optional[str] = None,
        autopsy: Optional[MarketAutopsy] = None,
        eval_wagers: Optional[List[Tuple]] = None,
    ) -> Tuple[str, str, str]:
        """Algorithmic fallback synthesizer that writes verified mathematical Python source code.
        
        Returns:
            (source_code, class_name, rationale)
        """
        # 0. Smart Algorithmic Resolution: Query Distilled Archetype Catalog (if not forced to a legacy template)
        if not archetype_hint:
            try:
                log.debug("[SMART-ALGO] Checking distilled archetype catalog for %s|%s|%s (model_id=%s)", league, scope, family, model_id)
                distilled_matches = self.registry.get_distilled_archetypes_for_market(league, scope, family, limit=12)
                if distilled_matches:
                    sample_ctx_chk = get_default_segment_context(league, scope)
                    if eval_wagers is not None:
                        wagers_chk = list(eval_wagers)[-500:]
                        oos_chk = wagers_chk
                    else:
                        has_local_wagers = not hasattr(self.trainer._fetch_settled_wagers, "__self__")
                        if not has_local_wagers and self.db_path.exists():
                            try:
                                if self.db_path.resolve() == (DATA / "shadow_incubator.sqlite3").resolve():
                                    has_local_wagers = True
                                else:
                                    _c_wchk = sqlite3.connect(f"file:{self.db_path.resolve()}?mode=ro", uri=True, timeout=2.0)
                                    try:
                                        has_local_wagers = bool(
                                            _c_wchk.execute("SELECT 1 FROM incubated_wagers LIMIT 1").fetchone()
                                        )
                                    finally:
                                        _c_wchk.close()
                            except Exception:
                                has_local_wagers = False
                        wagers_chk = self.trainer._fetch_settled_wagers(league, scope, family) if has_local_wagers else []
                        if len(wagers_chk) > 500:
                            wagers_chk = wagers_chk[-500:]
                        split_chk = max(5, int(len(wagers_chk) * 0.60))
                        oos_chk = wagers_chk[split_chk:] if len(wagers_chk) >= 15 else wagers_chk
                        if len(oos_chk) < 10 and len(wagers_chk) >= 15:
                            oos_chk = wagers_chk[max(5, len(wagers_chk) - 10):]
                    min_acc_req = 15 if len(wagers_chk) >= 80 else (5 if len(oos_chk) <= 20 else 10)

                    best_candidate_tuple = None
                    best_oos_score = -999.0
                    first_valid_tuple = None

                    for best_arch in distilled_matches:
                        if not _is_archetype_compatible_with_target(
                            best_arch.base_class_name or best_arch.name, best_arch.category, league, family
                        ):
                            continue
                        log.debug(
                            "[SMART-ALGO] Testing candidate archetype '%s' (Category: %s, Historical OOS ROI: +%.1f%%, instantiations=%d)",
                            best_arch.name, best_arch.category, best_arch.historical_oos_roi * 100.0, best_arch.times_instantiated
                        )
                        adapted_code = re.sub(
                            r'model_id(?:\s*:\s*str)?\s*=\s*[\'"][^\'"]+[\'"]',
                            f'model_id: str = "{model_id}"',
                            textwrap.dedent(best_arch.source_template_code).strip()
                        )
                        adapted_code = re.sub(
                            r'raise\s+ValueError\([^\n]*(?:supports[^\n]*only|not both)[^\n]*\)',
                            'pass',
                            adapted_code,
                            flags=re.IGNORECASE
                        )
                        is_safe, cls_name, err = check_ast_safety(adapted_code)
                        if is_safe and cls_name:
                            try:
                                test_inst = instantiate_synthesized_class(
                                    adapted_code, cls_name, model_id=model_id, league=league, scope=scope, family=family
                                )
                                v_ok, _ = validate_candidate_model(test_inst, sample_ctx_chk)
                                if not v_ok:
                                    continue
                            except Exception as e_inst_chk:
                                log.debug("[SMART-ALGO] Archetype %s incompatible with %s|%s|%s (%s); trying next", best_arch.archetype_id, league, scope, family, e_inst_chk)
                                continue

                            rationale = f"Smart Algorithmic Distillation: Adapted proven archetype '{best_arch.name}' (Category: {best_arch.category}, Historical ROI: +{best_arch.historical_oos_roi*100:.1f}%)"
                            hist_db = getattr(best_arch, "historical_delta_brier", getattr(best_arch, "historical_brier_delta", 0.01))
                            if first_valid_tuple is None and (hist_db is None or float(hist_db) > 0.0):
                                first_valid_tuple = (adapted_code, cls_name, rationale, best_arch)

                            if len(oos_chk) >= min_acc_req:
                                acc_c, pnl_c, bm_c, bmk_c, run_c, pk_c, dd_u = 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
                                for r_w in oos_chk:
                                    sel_w, ln_w, od_w, orig_mp_w, mp_w, sd_w, res_w = r_w[:7]
                                    od_f = float(od_w or 2.0)
                                    mp_f = float(mp_w or (1.0 / max(1.05, od_f)))
                                    c_w = enrich_wager_context(sample_ctx_chk, family, sel_w, ln_w, orig_mp_w, mp_f, sd_w)
                                    try:
                                        p_m, ev_m = test_inst.evaluate_market(
                                            market=f"{league}|{scope}|{family}",
                                            selection=sel_w, line=ln_w, odds=od_f, game_context=c_w, side=sd_w
                                        )
                                    except Exception as _sw_exc:
                                        trace_swallowed('codex_model_synthesizer', '_generate_algorithmic_archetype:L1050', _sw_exc)
                                        continue
                                    y_w = 1.0 if res_w == 'won' else (0.0 if res_w == 'lost' else 0.5)
                                    if ev_m >= 0.035 and od_f >= 1.40:
                                        acc_c += 1
                                        bm_c += (p_m - y_w) ** 2
                                        bmk_c += (mp_f - y_w) ** 2
                                        if res_w == 'won':
                                            pnl_c += (od_f - 1.0)
                                            run_c += (od_f - 1.0)
                                        elif res_w == 'lost':
                                            pnl_c -= 1.0
                                            run_c -= 1.0
                                        if run_c > pk_c:
                                            pk_c = run_c
                                        cur_d = pk_c - run_c
                                        if cur_d > dd_u:
                                            dd_u = cur_d
                                if acc_c >= min_acc_req:
                                    dd_c = dd_u / max(10.0, float(acc_c) + pk_c)
                                    roi_c = pnl_c / float(acc_c)
                                    db_c = (bmk_c - bm_c) / max(1, acc_c)
                                    if roi_c >= 0.035 and db_c > 0.0 and dd_c < 0.25 and roi_c > best_oos_score:
                                        best_oos_score = roi_c
                                        best_candidate_tuple = (
                                            adapted_code,
                                            cls_name,
                                            f"{rationale} [Verified OOS ROI: +{roi_c*100:.1f}%, N={acc_c}, DeltaBrier={db_c:+.4f}]",
                                            best_arch,
                                        )

                    chosen_tuple = best_candidate_tuple or (first_valid_tuple if len(oos_chk) < min_acc_req else None)
                    if chosen_tuple is not None:
                        adapted_code, cls_name, rationale, best_arch = chosen_tuple
                        try:
                            with sqlite3.connect(str(self.data_dir / "shadow_incubator.sqlite3"), timeout=30.0) as c_inst:
                                c_inst.execute("PRAGMA busy_timeout=30000;")
                                c_inst.execute(
                                    "UPDATE distilled_archetype_catalog SET times_instantiated = COALESCE(times_instantiated, 0) + 1 WHERE archetype_id = ?",
                                    (best_arch.archetype_id,)
                                )
                                c_inst.commit()
                        except Exception as _sw_exc:
                            trace_swallowed('codex_model_synthesizer', '_generate_algorithmic_archetype:L1092', _sw_exc)
                        log.info(
                            "[SMART-ALGO] Successfully instantiated model %s from distilled archetype '%s' (%s)",
                            model_id, best_arch.name, cls_name
                        )
                        return adapted_code, cls_name, rationale
                else:
                    log.debug("[SMART-ALGO] No matching distilled archetype found in catalog for %s|%s|%s; falling back to mathematical baseline", league, scope, family)
            except Exception as e_distill:
                log.debug("[SMART-ALGO] Smart distilled archetype resolution fell back to baseline: %s", e_distill)

        lg_u = league.upper()
        if archetype_hint:
            tag = archetype_hint
        elif lg_u in ('ATP', 'WTA', 'CHALLENGER') or 'tennis' in family:
            tag = 'markov_tennis'
        elif lg_u == 'NHL' and ('period_3' in scope or 'regulation' in scope):
            tag = 'weibull'
        elif lg_u in ('MLS', 'EPL', 'UCL', 'LALIGA', 'BUNDESLIGA', 'SERIEA'):
            tag = 'dixon_coles'
        elif 'totals' in family:
            tag = 'hurdle'
        else:
            tag = 'asymmetric_laplace'

        base_ctx = get_default_segment_context(league, scope)
        def_h = float(autopsy.home_expected if autopsy else 0.0) or float(base_ctx.get('home_expected') or 1.5)
        def_a = float(autopsy.away_expected if autopsy else 0.0) or float(base_ctx.get('away_expected') or 1.2)
        disp_alpha = max(0.01, round(float(autopsy.dispersion_index) - 1.0, 3)) if (autopsy and autopsy.dispersion_index > 1.0) else 0.15
        zero_hurdle = round(float(autopsy.zero_frequency), 3) if (autopsy and autopsy.zero_frequency > 0.0) else 0.05
        kappa = round(max(0.7, min(1.4, 1.0 + (float(autopsy.skewness) * 0.1))), 3) if autopsy else 1.05

        # 1. Tennis: Absorbing Markov Chain
        if tag == 'markov_tennis':
            class_name = f"MarkovChainTennisModel_{league}_{scope}"
            source_code = f'''from __future__ import annotations
import math
from typing import Any, Dict, Optional
from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution

class {class_name}(BaseCandidateModel):
    """Absorbing Markov chain model for point-to-game-to-set tennis transition probabilities."""

    def __init__(
        self,
        model_id: str = "{model_id}",
        version: str = "1.0.0",
        league: str = "{league}",
        scope: str = "{scope}",
        family: str = "{family}",
        serve_win_prob_a: float = 0.65,
        serve_win_prob_b: float = 0.61,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
            required_features=['home_expected', 'away_expected'],
            metadata=metadata or {{'serve_a': serve_win_prob_a, 'serve_b': serve_win_prob_b}},
        )
        self.serve_win_prob_a = serve_win_prob_a
        self.serve_win_prob_b = serve_win_prob_b

    def predict_distribution(self, game_context: Dict[str, Any]) -> DiscreteDistribution:
        diff = float(game_context.get('home_expected') or 1.0) - float(game_context.get('away_expected') or 1.0)
        p_home_game = 1.0 / (1.0 + math.exp(-0.45 * diff))
        p_h20 = p_home_game ** 2
        p_h21 = 2 * p_home_game * (1.0 - p_home_game) * p_home_game
        p_a21 = 2 * p_home_game * (1.0 - p_home_game) * (1.0 - p_home_game)
        p_a20 = (1.0 - p_home_game) ** 2
        tot = max(1e-6, p_h20 + p_h21 + p_a21 + p_a20)
        scores = {{
            (2, 0): p_h20 / tot,
            (2, 1): p_h21 / tot,
            (1, 2): p_a21 / tot,
            (0, 2): p_a20 / tot,
        }}
        return DiscreteDistribution.from_scores(scores)
'''
            rationale = "Absorbing Markov chain model for tennis point-to-set transition dynamics."
            return source_code, class_name, rationale

        # 2. NHL 3rd Period & Regulation: Weibull Accelerating Hazard
        elif tag == 'weibull':
            class_name = f"WeibullAcceleratingHazardModel_{league}_{scope}"
            source_code = f'''from __future__ import annotations
import math
from typing import Any, Dict, Optional
from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice

class {class_name}(BaseCandidateModel):
    """Weibull accelerating hazard process capturing late-period empty-net surges."""

    def __init__(
        self,
        model_id: str = "{model_id}",
        version: str = "1.0.0",
        league: str = "{league}",
        scope: str = "{scope}",
        family: str = "{family}",
        hazard_shape_k: float = 1.35,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
            required_features=['home_expected', 'away_expected'],
            metadata=metadata or {{'shape_k': hazard_shape_k}},
        )
        self.hazard_shape_k = hazard_shape_k

    def predict_distribution(self, game_context: Dict[str, Any]) -> DiscreteDistribution:
        h_mu = float(game_context.get('home_expected') or {def_h}) * (self.hazard_shape_k ** 0.5)
        a_mu = float(game_context.get('away_expected') or {def_a}) * (self.hazard_shape_k ** 0.5)
        scores = build_universal_score_lattice(h_mu, a_mu, dispersion_alpha=0.18, max_discrete_score=8)
        return DiscreteDistribution.from_scores(scores)
'''
            rationale = "Weibull Non-Homogeneous Renewal Process for late-period empty-net hazards."
            return source_code, class_name, rationale

        # 3. Soccer (MLS / EPL / UCL): Dixon-Coles Bivariate Poisson
        elif tag == 'dixon_coles':
            class_name = f"DixonColesSoccerModel_{league}_{scope}"
            source_code = f'''from __future__ import annotations
import math
from typing import Any, Dict, Optional
from scipy.stats import poisson
from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution

class {class_name}(BaseCandidateModel):
    """Dixon-Coles bivariate Poisson with low-scoring dependency parameter."""

    def __init__(
        self,
        model_id: str = "{model_id}",
        version: str = "1.0.0",
        league: str = "{league}",
        scope: str = "{scope}",
        family: str = "{family}",
        rho: float = -0.11,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
            required_features=['home_expected', 'away_expected'],
            metadata=metadata or {{'rho': rho}},
        )
        self.rho = rho

    def predict_distribution(self, game_context: Dict[str, Any]) -> DiscreteDistribution:
        h_mu = float(game_context.get('home_expected') or {def_h})
        a_mu = float(game_context.get('away_expected') or {def_a})
        scores = {{}}
        for h in range(7):
            for a in range(7):
                p_ind = poisson.pmf(h, h_mu) * poisson.pmf(a, a_mu)
                adj = 1.0
                if h == 0 and a == 0:
                    adj = 1.0 - (h_mu * a_mu * self.rho)
                elif h == 0 and a == 1:
                    adj = 1.0 + (h_mu * self.rho)
                elif h == 1 and a == 0:
                    adj = 1.0 + (a_mu * self.rho)
                elif h == 1 and a == 1:
                    adj = 1.0 - self.rho
                scores[(h, a)] = max(0.0001, float(p_ind * max(0.05, adj)))
        return DiscreteDistribution.from_scores(scores)
'''
            rationale = "Dixon & Coles (1997) Bivariate Poisson with low-scoring dependence."
            return source_code, class_name, rationale

        # 4. Totals in NBA / NFL / General: Two-Part Hurdle Negative Binomial
        elif 'totals' in family or tag == 'hurdle':
            class_name = f"NegativeBinomialHurdleModel_{league}_{scope}"
            surge_mult = 1.30 if (league == 'NHL' and 'period_3' in scope) else 1.0
            eff_disp = 0.10 if (league == 'NHL' and 'period_3' in scope) else disp_alpha
            eff_zh = 0.0 if (league == 'NHL' and 'period_3' in scope) else zero_hurdle
            source_code = f'''from __future__ import annotations
import math
from typing import Any, Dict, Optional, Tuple
from scipy.stats import nbinom, poisson
from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice

class {class_name}(BaseCandidateModel):
    """Novel Two-Part Hurdle Negative Binomial model synthesizing zero-hazard and dispersion dynamics."""

    def __init__(
        self,
        model_id: str = "{model_id}",
        version: str = "1.0.0",
        league: str = "{league}",
        scope: str = "{scope}",
        family: str = "{family}",
        zero_hurdle_prob: float = {eff_zh},
        dispersion_alpha: float = {eff_disp},
        metadata: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
            required_features=['home_expected', 'away_expected'],
            metadata=metadata or {{'hurdle': zero_hurdle_prob, 'alpha': dispersion_alpha}},
        )
        self.zero_hurdle_prob = zero_hurdle_prob
        self.dispersion_alpha = dispersion_alpha
        self.surge_mult = {surge_mult}

    def predict_distribution(self, game_context: Dict[str, Any]) -> DiscreteDistribution:
        def_h = {def_h}
        def_a = {def_a}
        h_mu = float(game_context.get('home_expected') or game_context.get('home_points') or def_h) * self.surge_mult
        a_mu = float(game_context.get('away_expected') or game_context.get('away_points') or def_a) * self.surge_mult

        scores = build_universal_score_lattice(
            h_mu, a_mu, dispersion_alpha=self.dispersion_alpha, max_discrete_score=8 if h_mu < 12.0 else None
        )
        if (0, 0) in scores:
            scores[(0, 0)] = max(0.001, scores[(0, 0)] * (1.0 - self.zero_hurdle_prob))
        return DiscreteDistribution.from_scores(scores)
'''
            rationale = "Two-Part Hurdle Negative Binomial addressing overdispersed tails while conditioning on positive scoring."
            return source_code, class_name, rationale

        # 5. Spreads & Moneylines: Asymmetric Laplace Difference
        else:
            class_name = f"AsymmetricLaplaceSpreadModel_{league}_{scope}"
            source_code = f'''from __future__ import annotations
import math
from typing import Any, Dict, Optional, Tuple
from scipy.stats import norm
from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice

class {class_name}(BaseCandidateModel):
    """Asymmetric Laplace difference model capturing sharp modal peaks and heavy score differential tails."""

    def __init__(
        self,
        model_id: str = "{model_id}",
        version: str = "1.0.0",
        league: str = "{league}",
        scope: str = "{scope}",
        family: str = "{family}",
        asymmetry_kappa: float = {kappa},
        metadata: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
            required_features=['home_expected', 'away_expected'],
            metadata=metadata or {{'asymmetry_kappa': asymmetry_kappa}},
        )
        self.asymmetry_kappa = asymmetry_kappa

    def predict_distribution(self, game_context: Dict[str, Any]) -> DiscreteDistribution:
        def_h = {def_h}
        def_a = {def_a}
        h_mu = float(game_context.get('home_expected') or game_context.get('home_points') or def_h) * self.asymmetry_kappa
        a_mu = float(game_context.get('away_expected') or game_context.get('away_points') or def_a)

        scores = build_universal_score_lattice(h_mu, a_mu, max_discrete_score=8 if h_mu < 12.0 else None)
        return DiscreteDistribution.from_scores(scores)
'''
            rationale = "Asymmetric Laplace Difference capturing leptokurtic margin concentration around key numbers."
            return source_code, class_name, rationale

    def _invoke_codex_with_watchdog(
        self,
        config: Dict[str, Any],
        prompt: str,
        timeout: float = 300.0,
        max_hard_ceiling: float = 600.0,
        idle_timeout: float = 60.0,
    ) -> Dict[str, Any]:
        """Spawns Codex CLI with progress-aware streaming watchdog and explicit reasoning effort."""
        binary = config.get('binary') or '/Users/belavarga/.local/bin/codex'
        model = ['--model', config['model']] if config.get('model') else []
        reasoning = config.get('reasoning_effort', 'medium')
        argv = [
            binary, 'exec', '--sandbox', 'read-only', '--skip-git-repo-check',
            '--ephemeral', '--color', 'never',
            '-c', f'model_reasoning_effort="{reasoning}"',
            *model, str(prompt)
        ]
        env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin')}
        for k in ('OPENAI_API_KEY', 'CODEX_HOME', 'HOME', 'USER', 'LOGNAME', 'TMPDIR'):
            if k in os.environ:
                env[k] = os.environ[k]

        with tempfile.TemporaryDirectory(prefix='codex-synth-') as temp:
            cwd = Path(temp)
            process = subprocess.Popen(
                argv, cwd=str(cwd), env=env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True
            )
            if process.stdin:
                try:
                    process.stdin.close()
                except Exception as _sw_exc:
                    trace_swallowed('codex_model_synthesizer', '_invoke_codex_with_watchdog:L1406', _sw_exc)

            buffers = [bytearray(), bytearray()]
            selector = selectors.DefaultSelector()
            for stream, idx in ((process.stdout, 0), (process.stderr, 1)):
                if stream:
                    os.set_blocking(stream.fileno(), False)
                    selector.register(stream, selectors.EVENT_READ, idx)

            started = time.monotonic()
            last_activity = started
            state = None
            max_bytes = 512 * 1024

            try:
                while selector.get_map() or process.poll() is None:
                    elapsed = time.monotonic() - started
                    idle_elapsed = time.monotonic() - last_activity
                    # If elapsed >= timeout and no new chunks in idle_timeout, or if hard ceiling reached
                    if elapsed >= max_hard_ceiling or (idle_elapsed >= idle_timeout and elapsed >= timeout):
                        state = 'timeout'
                        break
                    remaining = min(0.1, max(0.0, max_hard_ceiling - elapsed))
                    for key, _ in selector.select(remaining):
                        stream = key.fileobj
                        try:
                            chunk = os.read(stream.fileno(), 8192)
                        except BlockingIOError as _sw_exc:
                            trace_swallowed('codex_model_synthesizer', '_invoke_codex_with_watchdog:L1434', _sw_exc)
                            continue
                        if not chunk:
                            selector.unregister(stream)
                            try:
                                stream.close()
                            except Exception as _sw_exc:
                                trace_swallowed('codex_model_synthesizer', '_invoke_codex_with_watchdog:L1440', _sw_exc)
                            continue
                        last_activity = time.monotonic()
                        target = buffers[key.data]
                        room = max_bytes - len(target)
                        target.extend(chunk[:max(0, room)])
                        if len(chunk) > room:
                            state = 'output_limit'
                    if state:
                        break
            finally:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError) as _sw_exc:
                    trace_swallowed('codex_model_synthesizer', '_invoke_codex_with_watchdog:L1454', _sw_exc)
                try:
                    process.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError) as _sw_exc:
                        trace_swallowed('codex_model_synthesizer', '_invoke_codex_with_watchdog:L1461', _sw_exc)
                selector.close()
                for s in (process.stdout, process.stderr, process.stdin):
                    if s and not s.closed:
                        try:
                            s.close()
                        except Exception as _sw_exc:
                            trace_swallowed('codex_model_synthesizer', '_invoke_codex_with_watchdog:L1468', _sw_exc)

            return {
                'returncode': process.returncode,
                'state': state,
                'stdout': buffers[0].decode('utf-8', errors='replace'),
                'stderr': buffers[1].decode('utf-8', errors='replace'),
            }

    def _query_codex_for_model_code(
        self,
        segment_key: str,
        domain_problem: str,
        sample_context: Dict[str, Any],
        model_id: str,
        claude_hypothesis: Optional[str] = None,
        grok_critique: Optional[str] = None,
    ) -> Optional[Tuple[str, str, str]]:
        """Invokes OpenAI Codex (gpt-6-astra) to generate a Python model class."""
        if not DELEGATION_CONFIG.exists():
            return None

        policy = read(DELEGATION_CONFIG, {})
        codex_cfg = policy.get('providers', {}).get('codex', {})
        if not codex_cfg.get('enabled'):
            return None

        if self._is_provider_circuit_open('codex'):
            log.info("[QUOTA-GUARD] Skipping Codex CLI for %s: provider circuit breaker is open", segment_key)
            return None

        if (
            "PYTEST_CURRENT_TEST" in os.environ
            and not self._allow_real_cli_in_pytest
            and "_invoke_codex_with_watchdog" not in self.__dict__
            and type(self)._invoke_codex_with_watchdog is CodexModelSynthesizer._invoke_codex_with_watchdog
            and subprocess.Popen is _REAL_POPEN
        ):
            return None

        parts = segment_key.split('|')
        league, scope, family = parts[0], parts[1], parts[2]

        feedback_context = self.feedback_manager.get_in_context_learning_prompt(league, family)

        prompt = (
            f"You are OpenAI Codex (gpt-6-astra), elite mathematical quant modeler. Write a complete, production-grade Python "
            f"candidate model class for the sports betting segment '{segment_key}' (League: {league}, Scope: {scope}, Family: {family}).\n\n"
            f"DOMAIN DIAGNOSIS & GOAL:\n{domain_problem}\n"
            f"{f'CLAUDE SPORTS MECHANICS HYPOTHESIS: {claude_hypothesis}' if claude_hypothesis else ''}\n"
            f"{f'GROK RED-TEAM AUDIT & GUARDRAILS: {grok_critique}' if grok_critique else ''}\n\n"
            f"REINFORCEMENT LEARNING CONTEXT (HISTORICAL ALPHA & COUNTER-EXAMPLES):\n{feedback_context}\n\n"
            f"CORE QUANTITATIVE PRINCIPLES (ZERO HARDCODED CLAMPS):\n"
            f"1. Pure independent domain model: Derive true objective probabilities from sports mechanics and situational features. Zero blending of bookmaker vig into forecasts.\n"
            f"2. Continuous valuation: Do NOT introduce arbitrary hardcoded odds caps or discrete step filters. Every contract with odds >= 1.40 and positive mathematical expectation is eligible.\n"
            f"3. Anti-Tautological Invariant: The model must be genuinely predictive out-of-sample, capturing real scoring dynamics rather than overfitting to in-sample noise.\n\n"
            f"TECHNICAL REQUIREMENTS:\n"
            f"1. Inherit from 'betting_engine.sandbox_models.base.BaseCandidateModel'.\n"
            f"2. Implement 'predict_distribution(self, game_context: Dict[str, Any]) -> DiscreteDistribution'. Construct distributions using either `DiscreteDistribution(probabilities={{'home': p_h, 'draw': p_d, 'away': p_a}})` for 3-way/moneyline, `DiscreteDistribution.from_probabilities(p_home, p_draw, p_away)`, or `DiscreteDistribution.from_scores(scores)` for score matrices.\n"
            f"3. INSTITUTIONAL QUANT PRIMITIVES & ECOSYSTEM:\n"
            f"   You have direct access to Python's scientific mathematical ecosystem:\n"
            f"   - Standard libraries: 'math', 'typing', 'numpy', 'scipy' (scipy.stats, scipy.optimize, scipy.integrate, scipy.special, scipy.linalg), 'sklearn' (linear_model, isotonic, calibration), 'statsmodels' (api, tsa, glm), 'pandas', 'mpmath'.\n"
            f"   - Quant Primitives in Execution Scope (pre-loaded, no import needed):\n"
            f"     All standard mathematical helpers, numerical distribution solvers, empirical score lattices, and state trackers are loaded into scope.\n"
            f"     You are NOT constrained to any specific tool: formulate custom equations, probability distributions, or composite architectures independently from first principles based purely on the observed data moments and sports mechanics.\n"
            f"4. DOMAIN FEATURES: game_context provides situational features (always read with `.get(...)` and sensible defaults, never raise KeyError/ValueError on optional keys): 'league', 'scope', 'score_scope', 'home_expected', 'away_expected', 'baseline_home', 'baseline_away', 'home_rest_days', 'away_rest_days', 'home' attack/defense, 'away' attack/defense, 'spread_line', 'home_handicap', 'total_line', weather (wind_speed, is_dome, temp), and venue.\n"
            f"5. STATELESS READY-TO-EVALUATE INTERFACE & <50ms LATENCY GATE (CRITICAL):\n"
            f"   - The validator instantiates `{model_id}` and IMMEDIATELY calls `predict_distribution(sample_context)` 5 times without calling `.fit()` or loading external calibration files. NEVER raise ValueError requiring prior `.fit()` or external calibration artifacts; initialize valid default parameters in `__init__`.\n"
            f"   - Average execution time of `predict_distribution` MUST be `< 50ms` (hard rejection above `500ms`). Use closed-form analytical math or vectorized `numpy` array operations; NEVER write slow Python nested loops over large score grids or multi-thousand-iteration Python simulation loops.\n"
            f"   - Rely on inherited `BaseCandidateModel.evaluate_market` (do not override `evaluate_market` in ways that break `[0.01, 0.99]` probability bounds or `round(prob * odds - 1.0, 4)` EV semantics).\n"
            f"6. SAFETY BOUNDARY: Pure deterministic computation only. Do NOT import OS/process/network modules (os, sys, subprocess, socket, requests, urllib). Do NOT use __import__, eval, exec, or dynamic reflection; use standard top-level imports only.\n"
            f"7. Constructor must take model_id='{model_id}', version='1.0.0', league='{league}', scope='{scope}', family='{family}'.\n"
            f"8. Return ONLY valid executable Python code in your response without markdown chat filler."
        )

        try:
            with file_lock(self._locks_dir() / "codex.lock", timeout=60.0) as acquired:
                if not acquired:
                    log.info(f"Codex lock busy (60.0s) for {segment_key}; yielding to Claude parallel fallback")
                    return None
                res = self._invoke_codex_with_watchdog(codex_cfg, prompt, timeout=240.0, max_hard_ceiling=600.0, idle_timeout=60.0)
                state, answer = decode('codex', res, codex_cfg.get('model'))
                if state == 'received_unreviewed' and answer:
                    self._record_provider_cli_outcome('codex', 'received_unreviewed', res.get('returncode'))
                    clean_code = extract_clean_code(answer)
                    is_safe, cls_name, err = check_ast_safety(clean_code)
                    if is_safe and cls_name:
                        return clean_code, cls_name, f"Codex (gpt-6-astra) synthesized model addressing {domain_problem[:120]}"
                    else:
                        err_msg = err or "Class not found in AST"
                        log.warning(f"Codex AST check failed for {segment_key}: {err_msg}; sample: {answer[:180]}")
                        try:
                            fb_rec = AIFeedbackRecord(
                                id=f"synth_err_codex_{model_id}",
                                segment_key=segment_key,
                                league=league,
                                scope=scope,
                                family=family,
                                model_id=f"{model_id}_codex_ast_err",
                                class_name=cls_name or "SyntaxErrorModel",
                                generator_provider="codex",
                                source_file_path="",
                                claude_hypothesis=claude_hypothesis,
                                codex_rationale=f"AST check failed: {err_msg}",
                                grok_critique=grok_critique,
                                crucible_passed=False,
                                current_tier=1,
                                graduation_status="syntax_failed",
                                failure_reason=f"Codex AST check failed: {err_msg}",
                                validation_errors=[f"Codex AST check failed: {err_msg}"],
                                learned_insight=f"Syntax/AST check failed: {err_msg}",
                            )
                            self.feedback_manager.record_synthesis_attempt(fb_rec)
                        except Exception as _sw_exc:
                            trace_swallowed('codex_model_synthesizer', '_query_codex_for_model_code:L1582', _sw_exc)
                else:
                    self._record_provider_cli_outcome('codex', str(state or 'cli_error'), res.get('returncode'))
                    log.warning(f"Codex decode returned state '{state}' for {segment_key}; rc: {res.get('returncode')}")
        except Exception as e:
            log.warning(f"Codex invocation exception for {segment_key}: {e}")

        return None

    def _query_claude_for_domain_hypothesis(
        self,
        segment_key: str,
        domain_problem: str,
    ) -> Optional[str]:
        """Queries Anthropic Claude (claude-opus-5-5) for sports domain mechanics hypothesis."""
        if not DELEGATION_CONFIG.exists():
            return None
        policy = read(DELEGATION_CONFIG, {})
        claude_cfg = dict(policy.get('providers', {}).get('claude', {}))
        if not claude_cfg.get('enabled'):
            return None
        if self._is_provider_circuit_open('claude'):
            log.info("[QUOTA-GUARD] Skipping Claude hypothesis for %s: provider circuit breaker is open", segment_key)
            return None
        if (
            "PYTEST_CURRENT_TEST" in os.environ
            and not self._allow_real_cli_in_pytest
            and invoke is _REAL_INVOKE
            and subprocess.Popen is _REAL_POPEN
        ):
            return None
        claude_cfg.setdefault('idle_timeout', 30.0)
        claude_cfg.setdefault('max_hard_ceiling', 120.0)

        parts = segment_key.split('|')
        league, scope, family = parts[0], parts[1], parts[2]
        prompt = (
            f"You are Anthropic Claude (claude-opus-5-5), sports domain mechanics and tactical modeling specialist. "
            f"For betting segment '{segment_key}' (League: {league}, Scope: {scope}, Family: {family}):\n"
            f"DIAGNOSIS TASK: {domain_problem}\n\n"
            f"In 2-4 concise sentences, identify the specific sports mechanics and physical dynamics of this league and market that cause standard models to leak edge, "
            f"and deduce a concrete mathematical formulation from first principles to capture this alpha. Output domain analysis only."
        )
        try:
            with file_lock(self._locks_dir() / "claude.lock", timeout=15.0) as acquired:
                if not acquired:
                    log.info(f"Claude lock busy (15.0s) for hypothesis {segment_key}; skipping hypothesis")
                    return None
                res = invoke('claude', claude_cfg, prompt, timeout=60)
                state, answer = decode('claude', res, claude_cfg.get('model'))
                if state == 'received_unreviewed' and answer:
                    self._record_provider_cli_outcome('claude', 'received_unreviewed', res.get('returncode'))
                    return answer.strip()
                self._record_provider_cli_outcome('claude', str(state or 'cli_error'), res.get('returncode'))
        except Exception as e:
            log.debug(f"Claude domain hypothesis exception for {segment_key}: {e}")
        return None

    def _query_grok_for_red_team_critique(
        self,
        segment_key: str,
        domain_problem: str,
        claude_hypothesis: Optional[str] = None,
    ) -> Optional[str]:
        """Queries Grok (grok-4.7) for adversarial red-team audit and overfit prevention guardrails."""
        if not DELEGATION_CONFIG.exists():
            return None
        policy = read(DELEGATION_CONFIG, {})
        grok_cfg = dict(policy.get('providers', {}).get('grok', {}))
        if not grok_cfg.get('enabled'):
            return None
        if self._is_provider_circuit_open('grok'):
            log.info("[QUOTA-GUARD] Skipping Grok critique for %s: provider circuit breaker is open", segment_key)
            return None
        if (
            "PYTEST_CURRENT_TEST" in os.environ
            and not self._allow_real_cli_in_pytest
            and invoke is _REAL_INVOKE
            and subprocess.Popen is _REAL_POPEN
        ):
            return None
        grok_cfg.setdefault('idle_timeout', 25.0)
        grok_cfg.setdefault('max_hard_ceiling', 90.0)

        parts = segment_key.split('|')
        league, scope, family = parts[0], parts[1], parts[2]
        prompt = (
            f"You are Grok (grok-4.7), adversarial red-team quantitative auditor and overfit-prevention specialist. "
            f"For betting segment '{segment_key}' (League: {league}, Scope: {scope}, Family: {family}):\n"
            f"EMPIRICAL DIAGNOSIS: {domain_problem}\n"
            f"{f'PROPOSED DOMAIN HYPOTHESIS: {claude_hypothesis}' if claude_hypothesis else ''}\n\n"
            f"In 2-3 concise sentences, identify the exact out-of-sample overfitting traps, tail-calibration vulnerabilities, "
            f"and mathematical boundary conditions that the candidate model must enforce from first principles. Output adversarial audit only."
        )
        try:
            with file_lock(self._locks_dir() / "grok.lock", timeout=30.0) as acquired:
                if not acquired:
                    log.info(f"Grok lock busy (30.0s) for red-team audit {segment_key}; skipping critique")
                    return None
                res = invoke('grok', grok_cfg, prompt, timeout=45)
                state, answer = decode('grok', res, grok_cfg.get('model'))
                if state == 'received_unreviewed' and answer:
                    self._record_provider_cli_outcome('grok', 'received_unreviewed', res.get('returncode'))
                    return answer.strip()
                self._record_provider_cli_outcome('grok', str(state or 'cli_error'), res.get('returncode'))
        except Exception as e:
            log.warning(f"Grok red-team critique exception for {segment_key}: {e}")
        return None

    def _query_claude_for_model_code(
        self,
        segment_key: str,
        domain_problem: str,
        sample_context: Dict[str, Any],
        model_id: str,
        claude_hypothesis: Optional[str] = None,
        grok_critique: Optional[str] = None,
    ) -> Optional[Tuple[str, str, str]]:
        """Invokes Anthropic Claude (claude-opus-5-5) as 1:1 fallback when Codex is busy/unavailable."""
        if not DELEGATION_CONFIG.exists():
            return None

        policy = read(DELEGATION_CONFIG, {})
        claude_cfg = dict(policy.get('providers', {}).get('claude', {}))
        if not claude_cfg.get('enabled'):
            return None
        if self._is_provider_circuit_open('claude'):
            log.info("[QUOTA-GUARD] Skipping Claude model synthesis for %s: provider circuit breaker is open", segment_key)
            return None
        if (
            "PYTEST_CURRENT_TEST" in os.environ
            and not self._allow_real_cli_in_pytest
            and invoke is _REAL_INVOKE
            and subprocess.Popen is _REAL_POPEN
        ):
            return None
        claude_cfg.setdefault('idle_timeout', 60.0)
        claude_cfg.setdefault('max_hard_ceiling', 600.0)

        parts = segment_key.split('|')
        league, scope, family = parts[0], parts[1], parts[2]

        feedback_context = self.feedback_manager.get_in_context_learning_prompt(league, family)

        prompt = (
            f"You are Anthropic Claude (claude-opus-5-5), elite quantitative modeler and sports domain mechanics specialist. "
            f"Write a complete, production-grade Python candidate model class for the sports betting segment '{segment_key}' "
            f"(League: {league}, Scope: {scope}, Family: {family}).\n\n"
            f"DOMAIN DIAGNOSIS & GOAL:\n{domain_problem}\n"
            f"{f'CLAUDE SPORTS MECHANICS HYPOTHESIS: {claude_hypothesis}' if claude_hypothesis else ''}\n"
            f"{f'GROK RED-TEAM AUDIT & GUARDRAILS: {grok_critique}' if grok_critique else ''}\n\n"
            f"REINFORCEMENT LEARNING CONTEXT (HISTORICAL ALPHA & COUNTER-EXAMPLES):\n{feedback_context}\n\n"
            f"CORE QUANTITATIVE PRINCIPLES (ZERO HARDCODED CLAMPS):\n"
            f"1. Pure independent domain model: Derive true objective probabilities from sports mechanics and situational features. Zero blending of bookmaker vig into forecasts.\n"
            f"2. Continuous valuation: Do NOT introduce arbitrary hardcoded odds caps or discrete step filters. Every contract with odds >= 1.40 and positive mathematical expectation is eligible.\n"
            f"3. Anti-Tautological Invariant: The model must be genuinely predictive out-of-sample, capturing real scoring dynamics rather than overfitting to in-sample noise.\n\n"
            f"TECHNICAL REQUIREMENTS:\n"
            f"1. Inherit from 'betting_engine.sandbox_models.base.BaseCandidateModel'.\n"
            f"2. Implement 'predict_distribution(self, game_context: Dict[str, Any]) -> DiscreteDistribution'. Construct distributions using either `DiscreteDistribution(probabilities={{'home': p_h, 'draw': p_d, 'away': p_a}})` for 3-way/moneyline, `DiscreteDistribution.from_probabilities(p_home, p_draw, p_away)`, or `DiscreteDistribution.from_scores(scores)` for score matrices.\n"
            f"3. INSTITUTIONAL QUANT PRIMITIVES & ECOSYSTEM:\n"
            f"   You have direct access to Python's scientific mathematical ecosystem:\n"
            f"   - Standard libraries: 'math', 'typing', 'numpy', 'scipy' (scipy.stats, scipy.optimize, scipy.integrate, scipy.special, scipy.linalg), 'sklearn' (linear_model, isotonic, calibration), 'statsmodels' (api, tsa, glm), 'pandas', 'mpmath'.\n"
            f"   - Quant Primitives in Execution Scope (pre-loaded, no import needed):\n"
            f"     All standard mathematical helpers, numerical distribution solvers, empirical score lattices, and state trackers are loaded into scope.\n"
            f"     You are NOT constrained to any specific tool: formulate custom equations, probability distributions, or composite architectures independently from first principles based purely on the observed data moments and sports mechanics.\n"
            f"4. DOMAIN FEATURES: game_context provides situational features (always read with `.get(...)` and sensible defaults, never raise KeyError/ValueError on optional keys): 'league', 'scope', 'score_scope', 'home_expected', 'away_expected', 'baseline_home', 'baseline_away', 'home_rest_days', 'away_rest_days', 'home' attack/defense, 'away' attack/defense, 'spread_line', 'home_handicap', 'total_line', weather (wind_speed, is_dome, temp), and venue.\n"
            f"5. STATELESS READY-TO-EVALUATE INTERFACE & <50ms LATENCY GATE (CRITICAL):\n"
            f"   - The validator instantiates `{model_id}` and IMMEDIATELY calls `predict_distribution(sample_context)` 5 times without calling `.fit()` or loading external calibration files. NEVER raise ValueError requiring prior `.fit()` or external calibration artifacts; initialize valid default parameters in `__init__`.\n"
            f"   - Average execution time of `predict_distribution` MUST be `< 50ms` (hard rejection above `500ms`). Use closed-form analytical math or vectorized `numpy` array operations; NEVER write slow Python nested loops over large score grids or multi-thousand-iteration Python simulation loops.\n"
            f"   - Rely on inherited `BaseCandidateModel.evaluate_market` (do not override `evaluate_market` in ways that break `[0.01, 0.99]` probability bounds or `round(prob * odds - 1.0, 4)` EV semantics).\n"
            f"6. SAFETY BOUNDARY: Pure deterministic computation only. Do NOT import OS/process/network modules (os, sys, subprocess, socket, requests, urllib). Do NOT use __import__, eval, exec, or dynamic reflection; use standard top-level imports only.\n"
            f"7. Constructor must take model_id='{model_id}', version='1.0.0', league='{league}', scope='{scope}', family='{family}'.\n"
            f"8. CRITICAL HEADLESS INSTRUCTION: You are executing in non-interactive batch generation mode.\n"
            f"   - Do NOT output XML tags, tool invocations (<invoke>), or conversational preface.\n"
            f"   - Start directly with standard Python imports and the candidate class.\n"
            f"   - Return ONLY the executable Python code enclosed in ```python ... ```."
        )

        try:
            with file_lock(self._locks_dir() / "claude.lock", timeout=60.0) as acquired:
                if not acquired:
                    log.info(f"Claude lock busy (60.0s) for {segment_key}; skipping or deferring cycle")
                    return None
                res = invoke('claude', claude_cfg, prompt, timeout=240)
                state, answer = decode('claude', res, claude_cfg.get('model'))
                if state == 'received_unreviewed' and answer:
                    self._record_provider_cli_outcome('claude', 'received_unreviewed', res.get('returncode'))
                    clean_code = extract_clean_code(answer)
                    is_safe, cls_name, err = check_ast_safety(clean_code)
                    if is_safe and cls_name:
                        return clean_code, cls_name, f"Claude (claude-opus-5-5) synthesized model addressing {domain_problem[:120]}"
                    else:
                        err_msg = err or "Class not found in AST"
                        log.warning(f"Claude AST check failed for {segment_key}: {err_msg}; sample: {answer[:180]}")
                        try:
                            fb_rec = AIFeedbackRecord(
                                id=f"synth_err_claude_{model_id}",
                                segment_key=segment_key,
                                league=league,
                                scope=scope,
                                family=family,
                                model_id=f"{model_id}_claude_ast_err",
                                class_name=cls_name or "SyntaxErrorModel",
                                generator_provider="claude",
                                source_file_path="",
                                claude_hypothesis=claude_hypothesis,
                                codex_rationale=f"AST check failed: {err_msg}",
                                grok_critique=grok_critique,
                                crucible_passed=False,
                                current_tier=1,
                                graduation_status="syntax_failed",
                                failure_reason=f"Claude AST check failed: {err_msg}",
                                validation_errors=[f"Claude AST check failed: {err_msg}"],
                                learned_insight=f"Syntax/AST check failed: {err_msg}",
                            )
                            self.feedback_manager.record_synthesis_attempt(fb_rec)
                        except Exception as _sw_exc:
                            trace_swallowed('codex_model_synthesizer', '_query_claude_for_model_code:L1799', _sw_exc)
                else:
                    self._record_provider_cli_outcome('claude', str(state or 'cli_error'), res.get('returncode'))
                    log.debug(f"Claude decode returned state '{state}' for {segment_key}; rc: {res.get('returncode')}; trying Antigravity (agy) fallback")
                    agy_cfg = dict(policy.get('providers', {}).get('agy', {}))
                    if agy_cfg.get('enabled') and not self._is_provider_circuit_open('agy'):
                        from .agy_development import acquire_agy_slot
                        agy_model = agy_cfg.get('primary_fallback_model') or agy_cfg.get('model', 'gemini-4-carbon-high')
                        locks_dir = self._locks_dir()
                        with acquire_agy_slot(locks_dir, timeout=30.0) as (acq_ok, slot_id):
                            if acq_ok:
                                agy_run_cfg = {**agy_cfg, 'model': agy_model}
                                res_agy = invoke('agy', agy_run_cfg, prompt, timeout=180)
                                st_agy, ans_agy = decode('agy', res_agy, None)
                                if st_agy == 'received_unreviewed' and ans_agy:
                                    self._record_provider_cli_outcome('agy', 'received_unreviewed', res_agy.get('returncode'))
                                    clean_code = extract_clean_code(ans_agy)
                                    is_safe, cls_name, err = check_ast_safety(clean_code)
                                    if is_safe and cls_name:
                                        return clean_code, cls_name, f"Antigravity ({agy_model}, slot={slot_id}) synthesized model addressing {domain_problem[:120]}"
                                else:
                                    self._record_provider_cli_outcome('agy', str(st_agy or 'cli_error'), res_agy.get('returncode'))
        except Exception as e:
            log.debug(f"Claude invocation exception for {segment_key}: {e}")

        return None

    def _get_evolutionary_parent_champions(
        self,
        league: str,
        scope: str,
        family: str,
        limit: int = 2,
    ) -> List[Dict[str, Any]]:
        """Extracts top proven champion models as evolutionary parents for genetic crossover."""
        parents: List[Dict[str, Any]] = []
        try:
            distilled = self.registry.get_distilled_archetypes_for_market(league, scope, family, limit=6)
            for arch in distilled:
                if not _is_archetype_compatible_with_target(arch.base_class_name or arch.name, arch.category, league, family):
                    continue
                if len(parents) >= limit:
                    break
                parents.append({
                    'name': arch.name,
                    'category': arch.category,
                    'oos_roi': float(arch.historical_oos_roi or 0.0),
                    'delta_brier': float(getattr(arch, 'historical_brier_delta', 0.0) or 0.0),
                    'code_snippet': str(arch.source_template_code or '')[:1400],
                })
        except Exception as e_p:
            log.debug("[EVO-PARENTS] Could not query distilled parents for %s|%s|%s: %s", league, scope, family, e_p)
        return parents

    def _synthesize_evolutionary_crossover_candidates(
        self,
        league: str,
        scope: str,
        family: str,
        base_model_id: str,
        autopsy: Optional[MarketAutopsy] = None,
        parents: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Tuple[str, str, str, str]]:
        """Generates 3 evolutionary crossover & residual-mutated candidate models from empirical autopsy moments.

        Returns list of (source_code, class_name, rationale, provider).
        """
        base_ctx = get_default_segment_context(league, scope)
        def_h = float(autopsy.home_expected if autopsy and autopsy.home_expected > 0 else base_ctx.get('home_expected') or 1.5)
        def_a = float(autopsy.away_expected if autopsy and autopsy.away_expected > 0 else base_ctx.get('away_expected') or 1.2)
        disp_idx = float(autopsy.dispersion_index if autopsy and autopsy.dispersion_index > 0 else 1.15)
        disp_alpha = round(max(0.02, min(0.55, (disp_idx - 1.0) * 0.45 if disp_idx > 1.0 else 0.12)), 4)

        mean_resid = float(autopsy.mean_calibration_residual if autopsy else 0.0)
        line_corr = float((autopsy.residual_correlations or {}).get('line_vs_residual', 0.0) if autopsy else 0.0)
        dis_corr = float((autopsy.residual_correlations or {}).get('disagreement_vs_residual', 0.0) if autopsy else 0.0)

        # Derive continuous directional drift multipliers from empirical side residuals
        side_map = (autopsy.side_autopsy if autopsy and autopsy.side_autopsy else {})
        home_res = float((side_map.get('home') or {}).get('mean_residual', 0.0))
        away_res = float((side_map.get('away') or {}).get('mean_residual', 0.0))
        over_res = float((side_map.get('over') or {}).get('mean_residual', 0.0))
        under_res = float((side_map.get('under') or {}).get('mean_residual', 0.0))

        # Continuous damping/scaling factors (bounded smoothly within [0.85, 1.18])
        total_drift = round(max(0.86, min(1.16, 1.0 + 0.35 * (over_res - under_res) + 0.20 * mean_resid)), 4)
        home_drift = round(max(0.86, min(1.16, 1.0 + 0.30 * (home_res - away_res))) * total_drift, 4)
        away_drift = round(max(0.86, min(1.16, 1.0 - 0.30 * (home_res - away_res))) * total_drift, 4)
        temp_scale = round(max(0.82, min(1.35, 1.0 - 0.85 * min(0.0, mean_resid) - 0.35 * min(0.0, dis_corr))), 4)
        line_slope = round(max(-0.22, min(0.22, line_corr * 0.35)), 4)

        parent_names = ", ".join(p['name'] for p in (parents or [])[:2]) or "FirstPrinciplesLattice"
        candidates: List[Tuple[str, str, str, str]] = []

        # Variant 1: Residual-Calibrated Situational Score Lattice Crossover
        cls_1 = f"EvoResidualLatticeCrossover_{league}_{scope}"
        code_1 = f'''from __future__ import annotations
import math
from typing import Any, Dict, Optional
from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice

class {cls_1}(BaseCandidateModel):
    """Evolutionary crossover integrating empirical residual bias damping and situational rest/pace dynamics."""

    def __init__(
        self,
        model_id: str = "{base_model_id}",
        version: str = "2.0.0",
        league: str = "{league}",
        scope: str = "{scope}",
        family: str = "{family}",
        home_drift: float = {home_drift},
        away_drift: float = {away_drift},
        dispersion_alpha: float = {disp_alpha},
        metadata: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
            required_features=['home_expected', 'away_expected'],
            metadata=metadata or {{'home_drift': home_drift, 'away_drift': away_drift, 'dispersion_alpha': dispersion_alpha}},
        )
        self.home_drift = home_drift
        self.away_drift = away_drift
        self.dispersion_alpha = dispersion_alpha

    def predict_distribution(self, game_context: Dict[str, Any]) -> DiscreteDistribution:
        h_base = float(game_context.get('home_expected') or game_context.get('home_points') or {def_h})
        a_base = float(game_context.get('away_expected') or game_context.get('away_points') or {def_a})
        h_rest = float(game_context.get('home_rest_days') or game_context.get('home_rest') or 2.0)
        a_rest = float(game_context.get('away_rest_days') or game_context.get('away_rest') or 2.0)
        rest_adj = math.tanh((h_rest - a_rest) * 0.08) * 0.04
        wind = float(game_context.get('wind_speed') or game_context.get('wind_kph') or 0.0)
        is_dome = bool(game_context.get('is_dome', False))
        wind_damp = max(0.88, 1.0 - max(0.0, wind - 18.0) * 0.004) if not is_dome else 1.0

        h_mu = max(0.15, h_base * self.home_drift * (1.0 + rest_adj) * wind_damp)
        a_mu = max(0.15, a_base * self.away_drift * (1.0 - rest_adj) * wind_damp)
        max_sc = 8 if max(h_mu, a_mu) < 12.0 else None
        scores = build_universal_score_lattice(h_mu, a_mu, dispersion_alpha=self.dispersion_alpha, max_discrete_score=max_sc)
        return DiscreteDistribution.from_scores(scores)
'''
        candidates.append((
            code_1,
            cls_1,
            f"Evolutionary Residual Lattice Crossover (parents: {parent_names}; home_drift={home_drift}, away_drift={away_drift}, alpha={disp_alpha})",
            "evolutionary_crossover_engine",
        ))

        # Variant 2: Shared-Shock Bivariate Copula & Line-Slope Adaptive Crossover
        cls_2 = f"EvoSharedShockCopulaCrossover_{league}_{scope}"
        code_2 = f'''from __future__ import annotations
import math
from typing import Any, Dict, Optional
from betting_engine.sandbox_models.base import (
    BaseCandidateModel,
    DiscreteDistribution,
    build_copula_score_lattice,
    build_universal_score_lattice,
)

class {cls_2}(BaseCandidateModel):
    """Evolutionary bivariate dependence crossover with line-magnitude variance adaptation."""

    def __init__(
        self,
        model_id: str = "{base_model_id}",
        version: str = "2.0.0",
        league: str = "{league}",
        scope: str = "{scope}",
        family: str = "{family}",
        line_slope: float = {line_slope},
        dispersion_alpha: float = {disp_alpha},
        metadata: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
            required_features=['home_expected', 'away_expected'],
            metadata=metadata or {{'line_slope': line_slope, 'dispersion_alpha': dispersion_alpha}},
        )
        self.line_slope = line_slope
        self.dispersion_alpha = dispersion_alpha

    def predict_distribution(self, game_context: Dict[str, Any]) -> DiscreteDistribution:
        h_base = float(game_context.get('home_expected') or game_context.get('home_points') or {def_h})
        a_base = float(game_context.get('away_expected') or game_context.get('away_points') or {def_a})
        ref_tot = float(game_context.get('total_line') or game_context.get('reference_total') or (h_base + a_base))
        base_tot = max(0.5, {round(def_h + def_a, 3)})
        rel_mag = math.tanh((ref_tot - base_tot) / max(1.0, base_tot))
        mag_adj = max(0.85, min(1.15, 1.0 + self.line_slope * rel_mag))

        h_mu = max(0.15, h_base * {home_drift} * mag_adj)
        a_mu = max(0.15, a_base * {away_drift} * mag_adj)
        eff_alpha = max(0.02, min(0.60, self.dispersion_alpha * (1.0 + 0.25 * abs(rel_mag))))
        try:
            if max(h_mu, a_mu) < 12.0:
                scores = build_copula_score_lattice(h_mu, a_mu, copula_family="frank", theta=1.15, dispersion_alpha=eff_alpha, max_score=8)
            else:
                scores = build_universal_score_lattice(h_mu, a_mu, dispersion_alpha=eff_alpha)
        except Exception:
            scores = build_universal_score_lattice(h_mu, a_mu, dispersion_alpha=eff_alpha)
        return DiscreteDistribution.from_scores(scores)
'''
        candidates.append((
            code_2,
            cls_2,
            f"Evolutionary Shared-Shock Copula Crossover (parents: {parent_names}; line_slope={line_slope}, alpha={disp_alpha})",
            "evolutionary_crossover_engine",
        ))

        # Variant 3: Empirical-Bayes Shrinkage & Tail-Temperature Regularized Crossover
        cls_3 = f"EvoShrinkageTailRegularized_{league}_{scope}"
        code_3 = f'''from __future__ import annotations
import math
from typing import Any, Dict, Optional
from betting_engine.sandbox_models.base import (
    BaseCandidateModel,
    DiscreteDistribution,
    build_universal_score_lattice,
)

class {cls_3}(BaseCandidateModel):
    """Evolutionary Empirical-Bayes shrinkage model with disagreement-calibrated tail temperature scaling."""

    def __init__(
        self,
        model_id: str = "{base_model_id}",
        version: str = "2.0.0",
        league: str = "{league}",
        scope: str = "{scope}",
        family: str = "{family}",
        temperature: float = {temp_scale},
        dispersion_alpha: float = {disp_alpha},
        metadata: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
            required_features=['home_expected', 'away_expected'],
            metadata=metadata or {{'temperature': temperature, 'dispersion_alpha': dispersion_alpha}},
        )
        self.temperature = temperature
        self.dispersion_alpha = dispersion_alpha
        self.prior_weight = 0.22

    def predict_distribution(self, game_context: Dict[str, Any]) -> DiscreteDistribution:
        h_raw = float(game_context.get('home_expected') or game_context.get('home_points') or {def_h})
        a_raw = float(game_context.get('away_expected') or game_context.get('away_points') or {def_a})
        h_shrunk = (1.0 - self.prior_weight) * h_raw + self.prior_weight * {def_h}
        a_shrunk = (1.0 - self.prior_weight) * a_raw + self.prior_weight * {def_a}
        h_mu = max(0.15, h_shrunk * {home_drift})
        a_mu = max(0.15, a_shrunk * {away_drift})
        max_sc = 8 if max(h_mu, a_mu) < 12.0 else None
        raw_scores = build_universal_score_lattice(h_mu, a_mu, dispersion_alpha=self.dispersion_alpha, max_discrete_score=max_sc)
        inv_t = 1.0 / max(0.65, min(1.65, self.temperature))
        scaled = {{k: max(1e-7, float(v) ** inv_t) for k, v in raw_scores.items()}}
        return DiscreteDistribution.from_scores(scaled)
'''
        candidates.append((
            code_3,
            cls_3,
            f"Evolutionary Empirical-Bayes Tail-Regularized Crossover (parents: {parent_names}; temp={temp_scale}, alpha={disp_alpha})",
            "evolutionary_crossover_engine",
        ))
        return candidates

    def _evaluate_candidate_hypothesis_on_oos(
        self,
        canonical_seg: str,
        model_instance: BaseCandidateModel,
        ctx: Dict[str, Any],
        oos_wagers: List[Tuple],
        family: str,
        total_wagers: Optional[int] = None,
        total_distinct_games: Optional[int] = None,
        num_trials: int = 1,
    ) -> Dict[str, Any]:
        """Evaluates a candidate model instance on the strictly disjoint out-of-sample Walk-Forward split."""
        eval_errors: List[str] = []
        accepted_records: List[Tuple[str, float, float, float, str]] = []

        explicit_oos_gids = [extract_wager_game_id(r, idx, explicit_only=True) for idx, r in enumerate(oos_wagers)]
        non_null_oos_gids = [g for g in explicit_oos_gids if g is not None]
        use_row_keys_only = False
        if len(non_null_oos_gids) >= 6 and len(set(non_null_oos_gids)) == 1:
            sel_line_keys = {(str(r[0] or ''), r[1], str(r[5] or '')) for r in oos_wagers if len(r) >= 6}
            cap_dates = {str(r[8] or '')[:10] for r in oos_wagers if len(r) > 8 and r[8]}
            if len(sel_line_keys) == 1 and len(cap_dates) >= 6:
                use_row_keys_only = True

        for idx_r, row in enumerate(oos_wagers):
            sel, line, odds, orig_mp, mkt_prob, side, res = row[:7]
            odds_val = float(odds or 2.0)
            mkt_p = float(mkt_prob or (1.0 / max(1.05, odds_val)))
            ctx_wager = enrich_wager_context(ctx, family, sel, line, orig_mp, mkt_p, side)

            try:
                prob, ev = model_instance.evaluate_market(
                    canonical_seg, sel or '', line, odds_val, ctx_wager, side=side
                )
            except Exception as e_eval:
                if len(eval_errors) < 3:
                    eval_errors.append(f"{type(e_eval).__name__}: {e_eval}")
                continue

            if ev >= 0.035:
                g_key = f"__row_{idx_r}__" if use_row_keys_only else (explicit_oos_gids[idx_r] or f"__row_{idx_r}__")
                accepted_records.append((g_key, float(prob), float(mkt_p), odds_val, str(res or 'lost')))

        agg = compute_game_aggregated_oos_metrics(
            accepted_records=accepted_records,
            oos_wagers=oos_wagers,
            total_wagers_count=total_wagers,
            total_distinct_games=total_distinct_games,
            num_trials=num_trials,
            min_base_roi=0.035,
            min_base_brier=0.0,
            max_dd_limit=0.25,
            strict_split=bool(getattr(self, "_strict_walk_forward_split", False)),
        )
        agg['eval_errors'] = eval_errors
        return agg

    def synthesize_and_screen_candidate(
        self,
        segment_key: str,
        domain_problem: str = "Overcoming heavy-tailed variance and bookmaker vig",
        sample_context: Optional[Dict[str, Any]] = None,
        force_archetype: Optional[str] = None,
        claude_hypothesis: Optional[str] = None,
        grok_critique: Optional[str] = None,
        allow_fast_lane: bool = True,
    ) -> SynthesizedModelRecord:
        """Synthesizes candidate mathematical models via Multi-Hypothesis Evolutionary Crossover & screens on OOS data."""
        canonical_seg = normalize_segment_key(segment_key)
        parts = canonical_seg.split('|')
        league, scope, family = parts[0], parts[1], parts[2]

        now_tag = datetime.now(timezone.utc).strftime("%m%d_%H%M%S")
        model_id = f"codex_synth_{league.lower()}_{scope}_{now_tag}"

        ctx = sample_context or get_default_segment_context(league, scope)

        # -2. Fetch Settled Wagers ONCE & Enforce Leak-Free Chronological Train (60%) / Disjoint OOS (40%) Split
        all_wagers: List[Tuple] = []
        try:
            all_wagers = list(self.trainer._fetch_settled_wagers(league, scope, family) or [])
        except Exception:
            all_wagers = []

        if not force_archetype and len(all_wagers) < 5 and self.trainer.db_path.exists():
            try:
                has_any_db_wagers = False
                with sqlite3.connect(f"file:{self.trainer.db_path.resolve()}?mode=ro", uri=True, timeout=2.0) as _c_chk:
                    row_any = _c_chk.execute("SELECT 1 FROM incubated_wagers WHERE status='settled' LIMIT 1").fetchone()
                    has_any_db_wagers = bool(row_any)
                if has_any_db_wagers:
                    insuff_msg = (
                        f"Insufficient historical settled ground truth in database: "
                        f"{len(all_wagers)} settled wagers available (minimum 5 required); skipping LLM call."
                    )
                    rec_skip = SynthesizedModelRecord(
                        model_id=model_id,
                        segment_key=canonical_seg,
                        class_name="DataInsufficientDeferred",
                        source_code="",
                        generator_provider="pre_llm_data_gate",
                        rationale=insuff_msg,
                        syntax_valid=False,
                        safety_valid=False,
                        validation_passed=False,
                        validation_errors=[insuff_msg],
                        failure_reason=insuff_msg,
                    )
                    self._append_log(rec_skip)
                    return rec_skip
            except Exception as _sw_exc:
                trace_swallowed('codex_model_synthesizer', 'synthesize_and_screen_candidate:L2186', _sw_exc)

        if len(all_wagers) > 500:
            all_wagers = all_wagers[-500:]
        tot_distinct_games = count_distinct_wager_games(all_wagers)

        train_wagers, oos_wagers = split_wagers_chronologically_by_game(
            all_wagers,
            train_ratio=0.60,
            strict_split=bool(getattr(self, "_strict_walk_forward_split", False)),
        )

        # Pre-LLM mathematical feasibility gate: never burn 60-90s LLM calls on segments whose
        # disjoint OOS slice is already strictly smaller than the Crucible minimum sample/game gate.
        is_small_pytest = (
            len(all_wagers) < 15
            and "PYTEST_CURRENT_TEST" in os.environ
            and not bool(getattr(self, "_strict_walk_forward_split", False))
        )
        if not force_archetype and not is_small_pytest and self.trainer.db_path.exists():
            min_oos_req = 15 if len(all_wagers) >= 40 else 10
            min_distinct_games = 10 if tot_distinct_games >= 25 else 6
            oos_distinct_games = count_distinct_wager_games(oos_wagers)
            if len(oos_wagers) < min_oos_req or oos_distinct_games < min_distinct_games:
                insuff_oos_msg = (
                    f"Pre-LLM OOS gate deferred: OOS slice has {len(oos_wagers)} wagers across "
                    f"{oos_distinct_games} distinct games (Crucible requires >= {min_oos_req} wagers "
                    f"and >= {min_distinct_games} distinct games); skipping wasted LLM synthesis."
                )
                rec_oos_skip = SynthesizedModelRecord(
                    model_id=model_id,
                    segment_key=canonical_seg,
                    class_name="OosSampleInsufficientDeferred",
                    source_code="",
                    generator_provider="pre_llm_oos_gate",
                    rationale=insuff_oos_msg,
                    syntax_valid=False,
                    safety_valid=False,
                    validation_passed=False,
                    validation_errors=[insuff_oos_msg],
                    failure_reason=insuff_oos_msg,
                )
                self._append_log(rec_oos_skip)
                return rec_oos_skip

        # -1. Leak-Free Empirical Market Autopsy (computed STRICTLY on game-disjoint train_wagers, ZERO OOS access)
        autopsy = self.autopsy_analyzer.analyze_market(canonical_seg, wagers_override=train_wagers)
        parents = [] if force_archetype else self._get_evolutionary_parent_champions(league, scope, family, limit=2)

        # -0.5. Stage-0 Distilled AI Fast-Lane Accelerator (<50ms CPU Walk-Forward Crucible Screen BEFORE 60-90s LLM Calls):
        fast_lane_winner: Optional[Tuple[str, str, str, Any]] = None
        screened_fast_trials = 0
        if allow_fast_lane and not force_archetype and len(all_wagers) >= 5 and self.trainer.db_path.exists():
            try:
                fast_oos = list(oos_wagers)
                already_bound_cls: set[str] = set()
                try:
                    with sqlite3.connect(f"file:{self.trainer.db_path.resolve()}?mode=ro", uri=True, timeout=2.0) as _c_dm:
                        dm_rows = _c_dm.execute(
                            "SELECT model_archetype FROM demoted_markets WHERE segment_key IN (?, ?) AND model_archetype IS NOT NULL",
                            (segment_key, canonical_seg),
                        ).fetchall()
                        for (m_arch,) in dm_rows:
                            if m_arch:
                                already_bound_cls.add(re.sub(r'^(?:Distilled_|Dynamic_)', '', str(m_arch)).strip())
                except Exception as _sw_exc:
                    trace_swallowed('codex_model_synthesizer', 'synthesize_and_screen_candidate:L2219', _sw_exc)

                distilled_fast = self.registry.get_distilled_archetypes_for_market(league, scope, family, limit=6)
                prepared_fast: List[Tuple[str, str, Any, BaseCandidateModel]] = []
                for d_arch in distilled_fast:
                    if d_arch.base_class_name in already_bound_cls:
                        continue
                    if not _is_archetype_compatible_with_target(
                        d_arch.base_class_name or d_arch.name, d_arch.category, league, family
                    ):
                        continue
                    f_code = re.sub(
                        r'model_id(?:\s*:\s*str)?\s*=\s*[\'"][^\'"]+[\'"]',
                        f'model_id: str = "{model_id}"',
                        textwrap.dedent(d_arch.source_template_code).strip(),
                    )
                    f_code = re.sub(
                        r'raise\s+ValueError\([^\n]*(?:supports[^\n]*only|not both)[^\n]*\)',
                        'pass',
                        f_code,
                        flags=re.IGNORECASE,
                    )
                    f_safe, f_cls, _ = check_ast_safety(f_code)
                    if not f_safe or not f_cls:
                        continue
                    try:
                        f_inst = instantiate_synthesized_class(
                            f_code, f_cls, model_id=model_id, league=league, scope=scope, family=family
                        )
                        fv_ok, _ = validate_candidate_model(f_inst, ctx)
                        if fv_ok:
                            prepared_fast.append((f_code, f_cls, d_arch, f_inst))
                    except Exception as _sw_exc:
                        trace_swallowed('codex_model_synthesizer', 'synthesize_and_screen_candidate:L2252', _sw_exc)
                        continue

                fast_trials = max(1, len(prepared_fast))
                screened_fast_trials = len(prepared_fast)
                best_fast_comp = -999.0
                min_fast_oos = 15 if len(all_wagers) >= 40 else 10
                for f_code, f_cls, d_arch, f_inst in prepared_fast:
                    try:
                        f_metrics = self._evaluate_candidate_hypothesis_on_oos(
                            canonical_seg,
                            f_inst,
                            ctx,
                            fast_oos,
                            family,
                            total_wagers=len(all_wagers),
                            total_distinct_games=tot_distinct_games,
                            num_trials=fast_trials,
                        )
                        if f_metrics['crucible_ok'] and f_metrics['oos_accepted'] >= min_fast_oos and f_metrics['delta_brier'] > 0.0 and f_metrics['composite_score'] > best_fast_comp:
                            best_fast_comp = f_metrics['composite_score']
                            f_rat = (
                                f"Stage-0 Distilled AI Fast-Lane: Adapted proven AI archetype '{d_arch.name}' "
                                f"(origin={d_arch.origin_provider}, Category={d_arch.category}) "
                                f"[OOS ROI={f_metrics['sim_roi']*100:+.1f}%, N={f_metrics['oos_accepted']}, DeltaBrier={f_metrics['delta_brier']:+.4f}]"
                            )
                            fast_lane_winner = (f_code, f_cls, f_rat, d_arch)
                    except Exception as _sw_exc:
                        trace_swallowed('codex_model_synthesizer', 'synthesize_and_screen_candidate:L2279', _sw_exc)
                        continue
            except Exception as e_fl:
                log.debug("[FAST-LANE] Stage-0 distilled archetype fast-lane check skipped for %s: %s", canonical_seg, e_fl)

        if fast_lane_winner is not None:
            source_code, class_name, rationale, won_arch = fast_lane_winner
            provider = "distilled_ai_fast_lane"
            try:
                with sqlite3.connect(str(self.trainer.db_path), timeout=30.0) as c_fl:
                    c_fl.execute("PRAGMA busy_timeout=30000;")
                    c_fl.execute(
                        "UPDATE distilled_archetype_catalog SET times_instantiated = COALESCE(times_instantiated, 0) + 1 WHERE archetype_id = ?",
                        (won_arch.archetype_id,),
                    )
                    c_fl.commit()
            except Exception as _sw_exc:
                trace_swallowed('codex_model_synthesizer', 'synthesize_and_screen_candidate:L2295', _sw_exc)
            log.info("[FAST-LANE] Stage-0 hit on %s -> %s (%s), bypassing 60-90s LLM calls!", canonical_seg, class_name, model_id)
        else:
            targeted_problem = self.brief_builder.build_targeted_prompt(autopsy, domain_problem)

            on_llm_cooldown, recent_fail_cnt = (False, 0) if force_archetype else self._check_segment_llm_cooldown(canonical_seg)
            if on_llm_cooldown:
                on_det_cd, det_fail_cnt = self._check_segment_deterministic_cooldown(canonical_seg)
                if on_det_cd:
                    det_msg = (
                        f"Deterministic R&D cooldown active for {canonical_seg}: "
                        f"{det_fail_cnt} deterministic attempts already failed within the last 2 hours (7200s)."
                    )
                    rec_det = SynthesizedModelRecord(
                        model_id=model_id,
                        segment_key=canonical_seg,
                        class_name="DeterministicCooldownDeferred",
                        source_code="",
                        generator_provider="deterministic_cooldown_gate",
                        rationale=det_msg,
                        syntax_valid=False,
                        safety_valid=False,
                        validation_passed=False,
                        validation_errors=[det_msg],
                        failure_reason=det_msg,
                    )
                    self._append_log(rec_det)
                    return rec_det
                log.info(
                    "[QUOTA-GUARD] Segment %s on LLM cooldown (%d recent LLM failures); using zero-token algorithmic engine",
                    canonical_seg,
                    recent_fail_cnt,
                )
                claude_hypothesis = None
                grok_critique = None
                provider = "algorithmic_codex_engine"
                source_code, class_name, rationale = self._generate_algorithmic_archetype(
                    league, scope, family, model_id, archetype_hint=force_archetype, autopsy=autopsy, eval_wagers=train_wagers
                )
            elif force_archetype:
                provider = "algorithmic_codex_engine"
                source_code, class_name, rationale = self._generate_algorithmic_archetype(
                    league, scope, family, model_id, archetype_hint=force_archetype, autopsy=autopsy, eval_wagers=train_wagers
                )
            else:
                cached_hyp, cached_grok, prior_llm_7d = self._get_cached_domain_notes(canonical_seg)
                prompt_claude_hypothesis = claude_hypothesis
                prompt_grok_critique = grok_critique
                if not prompt_claude_hypothesis and cached_hyp:
                    prompt_claude_hypothesis = cached_hyp
                    log.debug("[QUOTA-GUARD] Reusing 7-day cached claude_hypothesis for %s (0 tokens)", canonical_seg)
                if not prompt_grok_critique and cached_grok:
                    prompt_grok_critique = cached_grok
                    log.debug("[QUOTA-GUARD] Reusing 7-day cached grok_critique for %s (0 tokens)", canonical_seg)

                codex_mocked = (
                    "_query_codex_for_model_code" in self.__dict__
                    or hasattr(type(self)._query_codex_for_model_code, "assert_called")
                )
                codex_enabled = False
                if DELEGATION_CONFIG.exists():
                    try:
                        _pol = read(DELEGATION_CONFIG, {})
                        codex_enabled = bool((_pol.get("providers", {}).get("codex") or {}).get("enabled"))
                    except Exception:
                        codex_enabled = False
                codex_will_run = (codex_enabled or codex_mocked) and not self._is_provider_circuit_open("codex")

                # 0. Only query separate Claude hypothesis when Codex will actually run (avoiding double Claude calls!)
                if not prompt_claude_hypothesis and codex_will_run:
                    try:
                        fresh_hyp = self._query_claude_for_domain_hypothesis(canonical_seg, targeted_problem)
                        if fresh_hyp:
                            claude_hypothesis = fresh_hyp
                            prompt_claude_hypothesis = fresh_hyp
                    except Exception as e_hypo:
                        log.debug("[SYNTH-HYPOTHESIS] Claude hypothesis generation skipped or failed for %s: %s", canonical_seg, e_hypo)

                # Only call live Grok red-team critique on Polymarket dual-reachable markets with 0 prior LLM attempts in 7d
                if not prompt_grok_critique:
                    try:
                        from .contracts import is_dual_reachable_contract
                        if is_dual_reachable_contract(league, scope, family) and prior_llm_7d == 0:
                            fresh_grok = self._query_grok_for_red_team_critique(
                                canonical_seg, targeted_problem, prompt_claude_hypothesis
                            )
                            if fresh_grok:
                                grok_critique = fresh_grok
                                prompt_grok_critique = fresh_grok
                    except Exception as e_grok:
                        log.debug("[SYNTH-GROK] Grok red-team critique skipped or failed for %s: %s", canonical_seg, e_grok)

                # 1. Generate Primary Candidate via Codex (if available) or single-shot Claude, then algorithmic fallback
                provider = "codex"
                codex_res = self._query_codex_for_model_code(
                    canonical_seg, targeted_problem, ctx, model_id,
                    claude_hypothesis=prompt_claude_hypothesis, grok_critique=prompt_grok_critique
                ) if codex_will_run else None

                if codex_res:
                    source_code, class_name, rationale = codex_res
                else:
                    claude_res = self._query_claude_for_model_code(
                        canonical_seg, targeted_problem, ctx, model_id,
                        claude_hypothesis=prompt_claude_hypothesis, grok_critique=prompt_grok_critique
                    )
                    if claude_res:
                        provider = "agy" if str(claude_res[2]).startswith("Antigravity") else "claude"
                        source_code, class_name, rationale = claude_res
                    else:
                        if not force_archetype:
                            on_det_cd, det_fail_cnt = self._check_segment_deterministic_cooldown(canonical_seg)
                            if on_det_cd:
                                det_msg = (
                                    f"Deterministic R&D cooldown active for {canonical_seg}: "
                                    f"{det_fail_cnt} deterministic attempts already failed within the last 2 hours (7200s)."
                                )
                                rec_det = SynthesizedModelRecord(
                                    model_id=model_id,
                                    segment_key=canonical_seg,
                                    class_name="DeterministicCooldownDeferred",
                                    source_code="",
                                    generator_provider="deterministic_cooldown_gate",
                                    rationale=det_msg,
                                    syntax_valid=False,
                                    safety_valid=False,
                                    validation_passed=False,
                                    validation_errors=[det_msg],
                                    failure_reason=det_msg,
                                )
                                self._append_log(rec_det)
                                return rec_det
                        provider = "algorithmic_codex_engine"
                        source_code, class_name, rationale = self._generate_algorithmic_archetype(
                            league, scope, family, model_id, archetype_hint=force_archetype, autopsy=autopsy, eval_wagers=train_wagers
                        )

        # 2. AST Safety & Structure Check on Primary Candidate
        is_safe, found_class, safety_err = check_ast_safety(source_code)
        if not is_safe or not found_class:
            err_msg = safety_err or "Safety check failed"
            record = SynthesizedModelRecord(
                model_id=model_id,
                segment_key=canonical_seg,
                class_name=class_name,
                source_code=source_code,
                generator_provider=provider,
                rationale=rationale,
                syntax_valid=False,
                safety_valid=False,
                validation_passed=False,
                validation_errors=[err_msg],
                failure_reason=err_msg
            )
            self._append_log(record)
            try:
                fb_rec = AIFeedbackRecord(
                    id=f"synth_{model_id}",
                    segment_key=canonical_seg,
                    league=league,
                    scope=scope,
                    family=family,
                    model_id=model_id,
                    class_name=class_name or "SyntaxErrorModel",
                    generator_provider=provider,
                    source_file_path="",
                    claude_hypothesis=claude_hypothesis,
                    codex_rationale=rationale,
                    grok_critique=grok_critique,
                    crucible_passed=False,
                    current_tier=1,
                    graduation_status="syntax_failed",
                    failure_reason=err_msg,
                    validation_errors=[err_msg],
                    learned_insight=f"Syntax/AST safety error: {err_msg}",
                )
                self.feedback_manager.record_synthesis_attempt(fb_rec)
            except Exception as e_fb:
                log.debug("[SYNTH-FEEDBACK] Failed to record syntax failure feedback for %s: %s", model_id, e_fb)
            return record

        # 3. Instantiate Primary Candidate in isolated scope
        try:
            model_instance = instantiate_synthesized_class(
                source_code,
                found_class,
                model_id=model_id,
                league=league,
                scope=scope,
                family=family
            )
        except Exception as exc:
            inst_err = f"Instantiation error: {exc}"
            record = SynthesizedModelRecord(
                model_id=model_id,
                segment_key=canonical_seg,
                class_name=found_class,
                source_code=source_code,
                generator_provider=provider,
                rationale=rationale,
                syntax_valid=True,
                safety_valid=True,
                validation_passed=False,
                validation_errors=[inst_err],
                failure_reason=inst_err
            )
            self._append_log(record)
            try:
                fb_rec = AIFeedbackRecord(
                    id=f"synth_{model_id}",
                    segment_key=canonical_seg,
                    league=league,
                    scope=scope,
                    family=family,
                    model_id=model_id,
                    class_name=found_class,
                    generator_provider=provider,
                    source_file_path="",
                    claude_hypothesis=claude_hypothesis,
                    codex_rationale=rationale,
                    grok_critique=grok_critique,
                    crucible_passed=False,
                    current_tier=1,
                    graduation_status="instantiation_failed",
                    failure_reason=inst_err,
                    validation_errors=[inst_err],
                    learned_insight=inst_err,
                )
                self.feedback_manager.record_synthesis_attempt(fb_rec)
            except Exception as e_fb:
                log.debug("[SYNTH-FEEDBACK] Failed to record instantiation failure feedback for %s: %s", model_id, e_fb)
            return record

        # 4. Pre-flight Validation (Latency, Axioms, Marginals)
        val_passed, val_errors = validate_candidate_model(model_instance, ctx)
        if not val_passed:
            fail_reason = f"Pre-flight failed: {'; '.join(val_errors)}"
            try:
                fb_rec = AIFeedbackRecord(
                    id=f"synth_preflight_{model_id}",
                    segment_key=canonical_seg,
                    league=league,
                    scope=scope,
                    family=family,
                    model_id=model_id,
                    class_name=found_class,
                    generator_provider=provider,
                    source_file_path="",
                    claude_hypothesis=claude_hypothesis,
                    codex_rationale=rationale,
                    grok_critique=grok_critique,
                    crucible_passed=False,
                    current_tier=1,
                    graduation_status="preflight_failed",
                    failure_reason=fail_reason,
                    validation_errors=val_errors,
                    learned_insight=fail_reason,
                )
                self.feedback_manager.record_synthesis_attempt(fb_rec)
            except Exception as e_fb:
                log.debug("[SYNTH-FEEDBACK] Failed to record preflight failure feedback for %s: %s", model_id, e_fb)

            # Attempt fast fallback via Distilled/Algorithmic Archetype so OOS Crucible still screens this segment
            rescued = False
            if not force_archetype:
                try:
                    fb_code, fb_cls, fb_rat = self._generate_algorithmic_archetype(
                        league, scope, family, model_id, autopsy=autopsy, eval_wagers=train_wagers
                    )
                    fb_safe, fb_found, _ = check_ast_safety(fb_code)
                    if fb_safe and fb_found:
                        fb_inst = instantiate_synthesized_class(
                            fb_code, fb_found, model_id=model_id, league=league, scope=scope, family=family
                        )
                        fb_ok, _ = validate_candidate_model(fb_inst, ctx)
                        if fb_ok:
                            source_code, found_class, rationale = fb_code, fb_found, fb_rat
                            provider = "algorithmic_codex_engine"
                            model_instance = fb_inst
                            rescued = True
                except Exception:
                    rescued = False

            if not rescued:
                record = SynthesizedModelRecord(
                    model_id=model_id,
                    segment_key=canonical_seg,
                    class_name=found_class,
                    source_code=source_code,
                    generator_provider=provider,
                    rationale=rationale,
                    syntax_valid=True,
                    safety_valid=True,
                    validation_passed=False,
                    validation_errors=val_errors,
                    failure_reason=fail_reason
                )
                self._append_log(record)
                return record

        # 5. Out-of-Sample Walk-Forward Crucible & Multi-Hypothesis Evolutionary Tournament
        validation_errors: List[str] = []
        is_authentic_ai = provider in ("codex", "claude", "agy", "distilled_ai_fast_lane")
        evo_pool: List[Tuple[str, str, str, str]] = []
        if not force_archetype and not is_authentic_ai and len(oos_wagers) >= 5:
            evo_pool = self._synthesize_evolutionary_crossover_candidates(
                league, scope, family, model_id, autopsy=autopsy, parents=parents
            )
        if provider == "distilled_ai_fast_lane":
            tournament_trials = max(1, screened_fast_trials)
        else:
            tournament_trials = screened_fast_trials + ((1 + len(evo_pool)) if evo_pool else 1)

        primary_metrics = self._evaluate_candidate_hypothesis_on_oos(
            canonical_seg,
            model_instance,
            ctx,
            oos_wagers,
            family,
            total_wagers=len(all_wagers),
            total_distinct_games=tot_distinct_games,
            num_trials=tournament_trials,
        )
        best_choice = {
            'source_code': source_code,
            'found_class': found_class,
            'rationale': rationale,
            'provider': provider,
            'model_instance': model_instance,
            'metrics': primary_metrics,
        }

        # Run Evolutionary Crossover & Residual-Mutation Tournament ONLY when falling back to algorithmic_codex_engine
        # (Commandment 10 Zero Pseudo-Synthesis: static Evo* templates must NEVER overwrite genuine AI models
        # from codex/claude/agy or proven Stage-0 distilled_ai_fast_lane archetypes).
        if evo_pool:
            for evo_code, evo_cls, evo_rat, evo_prov in evo_pool:
                e_safe, e_found, _ = check_ast_safety(evo_code)
                if not e_safe or not e_found:
                    continue
                try:
                    e_inst = instantiate_synthesized_class(
                        evo_code, e_found, model_id=model_id, league=league, scope=scope, family=family
                    )
                    e_val_ok, _ = validate_candidate_model(e_inst, ctx)
                    if not e_val_ok:
                        continue
                    e_metrics = self._evaluate_candidate_hypothesis_on_oos(
                        canonical_seg,
                        e_inst,
                        ctx,
                        oos_wagers,
                        family,
                        total_wagers=len(all_wagers),
                        total_distinct_games=tot_distinct_games,
                        num_trials=tournament_trials,
                    )
                    cur_best_m = best_choice['metrics']
                    is_better = (
                        (e_metrics['crucible_ok'] and not cur_best_m['crucible_ok'])
                        or (
                            e_metrics['crucible_ok'] == cur_best_m['crucible_ok']
                            and e_metrics['oos_accepted'] >= 5
                            and e_metrics['composite_score'] > cur_best_m['composite_score'] + 0.005
                        )
                    )
                    if is_better:
                        best_choice = {
                            'source_code': evo_code,
                            'found_class': e_found,
                            'rationale': f"{evo_rat} [Won Multi-Hypothesis Tournament: OOS ROI={e_metrics['sim_roi']*100:+.1f}%, DeltaBrier={e_metrics['delta_brier']:+.4f}]",
                            'provider': evo_prov,
                            'model_instance': e_inst,
                            'metrics': e_metrics,
                        }
                except Exception as e_evo:
                    log.debug("[EVO-TOURNAMENT] Crossover candidate %s skipped: %s", evo_cls, e_evo)

        source_code = best_choice['source_code']
        found_class = best_choice['found_class']
        rationale = best_choice['rationale']
        provider = best_choice['provider']
        model_instance = best_choice['model_instance']
        m_win = best_choice['metrics']

        oos_accepted = m_win['oos_accepted']
        win_rate = m_win['win_rate']
        sim_roi = m_win['sim_roi']
        delta_brier = m_win['delta_brier']
        max_dd = m_win['max_dd']
        crucible_ok = m_win['crucible_ok']
        eval_errors = m_win['eval_errors']
        try:
            from .verbose_logger import get_verbose_logger
            get_verbose_logger(self.data_dir).log_event(
                "codex_model_synthesizer",
                "evolutionary_tournament",
                f"[EVO_TOURNAMENT_TRACE] {canonical_seg} winner={model_id} ({provider}): N_oos={oos_accepted}, ROI={sim_roi*100:+.1f}%, DeltaBrier={delta_brier:+.4f}, MaxDD={max_dd*100:.1f}%, passed={crucible_ok}",
                data={
                    "segment": canonical_seg,
                    "league": league,
                    "scope": scope,
                    "family": family,
                    "model_id": model_id,
                    "provider": provider,
                    "oos_accepted": oos_accepted,
                    "oos_roi": round(sim_roi, 4),
                    "oos_delta_brier": round(delta_brier, 5),
                    "oos_max_dd": round(max_dd, 4),
                    "crucible_passed": crucible_ok,
                },
                level=logging.DEBUG,
            )
        except Exception as _sw_exc:
            trace_swallowed('codex_model_synthesizer', 'synthesize_and_screen_candidate:L2709', _sw_exc)
        if not crucible_ok and not validation_errors:
            if eval_errors and oos_accepted == 0:
                validation_errors = [f"Model execution error during out-of-sample evaluation: {'; '.join(eval_errors)}"]
            elif len(oos_wagers) < 5:
                validation_errors = [f"Insufficient historical settled ground truth in database: {len(oos_wagers)} settled wagers available (minimum 5 required)."]
            elif oos_accepted < 5:
                validation_errors = [f"Crucible hurdle failed: Model accepted only {oos_accepted}/{len(oos_wagers)} wagers with EV >= +3.5% (minimum 5 required)."]
            elif m_win.get('failure_reasons'):
                validation_errors = [f"Crucible hurdle failed: {'; '.join(m_win['failure_reasons'])}"]
            else:
                validation_errors = [f"Crucible hurdle failed: ROI={sim_roi*100:.1f}% (hurdle +3.5%), delta_brier={delta_brier:+.4f}, max_dd={max_dd*100:.1f}%."]

        # 6. Admission to Shadow Incubator ($0.00)
        admitted = False
        if crucible_ok:
            # Save source code to sandbox_models/generated/
            GENERATED_MODELS_DIR.mkdir(parents=True, exist_ok=True)
            saved_file = GENERATED_MODELS_DIR / f"{model_id}.py"
            saved_file.write_text(source_code, encoding="utf-8")
            try:
                repo_root = Path(__file__).resolve().parents[2]
                if saved_file.resolve().is_relative_to(repo_root / "src"):
                    rel_saved = saved_file.resolve().relative_to(repo_root)
                    for mirror_sub in ("data/development/accepted", "data/development/workspace"):
                        mirror_base = repo_root / mirror_sub
                        if mirror_base.exists():
                            mirror_dst = mirror_base / rel_saved
                            mirror_dst.parent.mkdir(parents=True, exist_ok=True)
                            mirror_dst.write_text(source_code, encoding="utf-8")
            except Exception as _sw_exc:
                trace_swallowed('codex_model_synthesizer', 'synthesize_and_screen_candidate:L2740', _sw_exc)

            # Register in tournament
            ok, t_errs = self.tournament.register_candidate(canonical_seg, model_instance, sample_context=ctx)
            admitted = ok

            # Register in dynamic archetype registry for continuous model library enrichment
            try:
                self.registry.register_new_model(
                    model_id=model_id,
                    source_code=source_code,
                    class_name=found_class,
                    league=league,
                    scope=scope,
                    family=family,
                    oos_roi=sim_roi,
                    delta_brier=delta_brier,
                    provider=provider,
                )
            except Exception as e_reg:
                log.warning("[SYNTH-REGISTRY] Failed to register new champion model %s in dynamic registry: %s", model_id, e_reg)

            # Formally bind champion candidate model to demoted_markets in Shadow Incubator (Tier 2 $0.00)
            try:
                from .demoted_market_bridge import DemotedMarketIncubationBridge
                from .historical_trainer import CandidateTrainingResult
                bridge = DemotedMarketIncubationBridge(data_dir=self.data_dir)
                cand_res = CandidateTrainingResult(
                    segment_key=canonical_seg,
                    model_id=model_id,
                    model_archetype=found_class,
                    model_params={'source_file': f"{model_id}.py", 'provider': provider},
                    train_sample_size=len(train_wagers),
                    oos_sample_size=oos_accepted,
                    oos_win_rate=round(win_rate, 4),
                    oos_simulated_roi=round(sim_roi, 4),
                    oos_delta_brier=round(delta_brier, 4),
                    oos_max_drawdown=round(max_dd, 4),
                    is_qualified=True,
                    scorecard_s=100.0,
                )
                b_ok = bridge.admit_champion_to_market(None, canonical_seg, cand_res)
                if b_ok:
                    admitted = True
                    log.debug("[SYNTH_ADMIT_SUCCESS] Candidate model '%s' (%s) admitted to Tier 2 for '%s'", model_id, found_class, canonical_seg)
                else:
                    log.debug("[SYNTH_ADMIT_REJECTED] Bridge did not admit candidate '%s' for '%s'", model_id, canonical_seg)
            except Exception as e_adm:
                log.debug("Auto-admission to demoted_markets in Tier 2 non-fatal: %s", e_adm)

        fail_msg = '; '.join(validation_errors) if (not crucible_ok and validation_errors) else None
        record = SynthesizedModelRecord(
            model_id=model_id,
            segment_key=canonical_seg,
            class_name=found_class,
            source_code=source_code,
            generator_provider=provider,
            rationale=rationale,
            syntax_valid=True,
            safety_valid=True,
            validation_passed=True,
            validation_errors=validation_errors if not crucible_ok else [],
            failure_reason=fail_msg,
            oos_sample_size=oos_accepted,
            oos_win_rate=round(win_rate, 4),
            oos_simulated_roi=round(sim_roi, 4),
            oos_delta_brier=round(delta_brier, 4),
            oos_max_drawdown=round(max_dd, 4),
            crucible_passed=crucible_ok,
            is_admitted_to_incubator=admitted
        )
        self._append_log(record)

        # 7. Record to AI Reinforcement Feedback Loop Memory
        try:
            source_path = str((GENERATED_MODELS_DIR / f"{model_id}.py").resolve()) if crucible_ok else ""
            learned = f"Crucible {'Passed' if crucible_ok else 'Failed'}: OOS ROI={sim_roi*100:.1f}%, DeltaBrier={delta_brier:.4f}, DD={max_dd*100:.1f}%"
            if fail_msg:
                learned += f" | Reason: {fail_msg}"
            fb_rec = AIFeedbackRecord(
                id=f"synth_{model_id}",
                segment_key=canonical_seg,
                league=league,
                scope=scope,
                family=family,
                model_id=model_id,
                class_name=found_class,
                generator_provider=provider,
                source_file_path=source_path,
                claude_hypothesis=claude_hypothesis,
                codex_rationale=rationale,
                grok_critique=grok_critique,
                oos_sample_size=oos_accepted,
                oos_win_rate=round(win_rate, 4),
                oos_simulated_roi=round(sim_roi, 4),
                oos_delta_brier=round(delta_brier, 4),
                oos_max_drawdown=round(max_dd, 4),
                crucible_passed=crucible_ok,
                current_tier=2 if admitted else 1,
                graduation_status="incubating" if admitted else "crucible_failed",
                learned_insight=learned,
                failure_reason=fail_msg,
                validation_errors=validation_errors if not crucible_ok else None,
            )
            self.feedback_manager.record_synthesis_attempt(fb_rec)
        except Exception as e_fb:
            log.warning("[SYNTH-FEEDBACK] Failed to record final synthesis attempt for %s: %s", model_id, e_fb)

        return record
