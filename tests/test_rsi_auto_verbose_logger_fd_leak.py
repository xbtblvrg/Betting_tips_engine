"""Regression: repeated QuantVerboseLogger construction must not leak FDs/handlers (EMFILE)."""
from __future__ import annotations

import logging
import os

import pytest

from betting_engine.verbose_logger import (
    JsonlLogHandler,
    QuantVerboseLogger,
    _MultiProcessSafeRotatingFileHandler,
)


def _open_fd_count() -> int:
    for candidate in ("/dev/fd", "/proc/self/fd"):
        if os.path.isdir(candidate):
            return len(os.listdir(candidate))
    pytest.skip("no fd directory available on this platform")
    return 0


def _handlers_for(tmp_logs: str):
    target = os.path.realpath(tmp_logs)
    found = []
    for lg in (logging.getLogger(), logging.getLogger("betting_engine")):
        for h in lg.handlers:
            if isinstance(h, _MultiProcessSafeRotatingFileHandler):
                path = os.path.realpath(h.baseFilename)
            elif isinstance(h, JsonlLogHandler):
                path = os.path.realpath(str(h.filepath))
            else:
                continue
            if os.path.dirname(path) == target:
                found.append((lg.name, type(h).__name__, h))
    return found


def test_repeated_construction_does_not_accumulate_handlers_or_fds(tmp_path):
    data_dir = tmp_path / "data"
    logs_dir = data_dir / "logs"
    first = QuantVerboseLogger(data_dir)
    instances = [first]
    try:
        baseline = _open_fd_count()
        for _ in range(64):
            instances.append(QuantVerboseLogger(data_dir))
        after = _open_fd_count()

        # Without dedupe each construction leaks one open rotating-log fd.
        assert after - baseline <= 4, f"fd leak: baseline={baseline} after={after}"

        handlers = _handlers_for(str(logs_dir))
        # Exactly one text + one jsonl handler on each of root and betting_engine.
        kinds = sorted((name, kind) for name, kind, _ in handlers)
        assert kinds == sorted([
            ("root", "_MultiProcessSafeRotatingFileHandler"),
            ("root", "JsonlLogHandler"),
            ("betting_engine", "_MultiProcessSafeRotatingFileHandler"),
            ("betting_engine", "JsonlLogHandler"),
        ])
        latest = instances[-1]
        assert all(h is latest.text_handler or h is latest.jsonl_handler for _, _, h in handlers)

        # Superseded handlers must have released their streams.
        assert first.text_handler is not None
        assert first.text_handler.stream is None

        # Logging still works and writes each record exactly once to the JSONL file.
        logging.getLogger("betting_engine.rsi_auto_probe").info("rsi-auto-fd-probe")
        jsonl = (logs_dir / "verbose_debug.jsonl").read_text(encoding="utf-8")
        assert jsonl.count("rsi-auto-fd-probe") == 1

        # Closing a superseded instance must not detach the live handlers.
        first.close()
        assert latest.jsonl_handler in logging.getLogger("betting_engine").handlers
    finally:
        for inst in instances:
            inst.close()
