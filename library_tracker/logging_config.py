"""Structured logging for the CLI and the daily run.

Every log line carries a UTC timestamp, the level and, during `sync`, the run id and
the current pipeline step, so a failure in the Actions log (or later on a server) can
be found by searching for "WARNING", "ERROR", "run=17" or a step name.

Configuration (environment, all optional):

- `LOG_LEVEL`: `DEBUG`, `INFO` (default), `WARNING`, `ERROR`
- `LOG_FORMAT`: `text` (default, one readable line per record) or `json` (one JSON
  object per line, for log tools)
- `LOG_FILE`: also append the records to this file

Logs go to stderr, so stdout stays for command results.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

LOGGER_NAME = "library_tracker"

_run_id: ContextVar[int | None] = ContextVar("run_id", default=None)
_step: ContextVar[str | None] = ContextVar("step", default=None)

# Attributes of every LogRecord; anything else passed via `extra=` is a structured field.
_STANDARD_ATTRIBUTES = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}
_CONTEXT_ATTRIBUTES = {"run_id", "step"}


def get_logger(name: str | None = None) -> logging.Logger:
    """Logger below the package logger, e.g. `get_logger("sync")`."""
    return logging.getLogger(f"{LOGGER_NAME}.{name}" if name else LOGGER_NAME)


class _ContextFilter(logging.Filter):
    """Adds the current run id and pipeline step to every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "run_id"):
            record.run_id = _run_id.get()
        if not hasattr(record, "step"):
            record.step = _step.get()
        return True


def _utc_timestamp(record: logging.LogRecord) -> str:
    return datetime.fromtimestamp(record.created, UTC).isoformat(timespec="seconds")


def _extra_fields(record: logging.LogRecord) -> dict[str, Any]:
    return {
        key: value
        for key, value in record.__dict__.items()
        if key not in _STANDARD_ATTRIBUTES and key not in _CONTEXT_ATTRIBUTES
    }


class TextFormatter(logging.Formatter):
    """`2026-12-07T02:17:05+00:00 INFO    [run=17 step=Katalogsuche] message key=value`."""

    def format(self, record: logging.LogRecord) -> str:
        context = " ".join(
            f"{key}={value}"
            for key, value in (
                ("run", getattr(record, "run_id", None)),
                ("step", getattr(record, "step", None)),
            )
            if value is not None
        )
        fields = " ".join(f"{key}={value}" for key, value in _extra_fields(record).items())
        line = f"{_utc_timestamp(record)} {record.levelname:<7} "
        if context:
            line += f"[{context}] "
        line += record.getMessage()
        if fields:
            line += f" {fields}"
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


class JsonFormatter(logging.Formatter):
    """One JSON object per line: time, level, logger, message, run_id, step, extra fields."""

    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "time": _utc_timestamp(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("run_id", "step"):
            value = getattr(record, key, None)
            if value is not None:
                data[key] = value
        data.update(_extra_fields(record))
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False, default=str)


class _StderrHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """Writes to the current `sys.stderr`, even if it was replaced after setup."""

    def emit(self, record: logging.LogRecord) -> None:
        self.stream = sys.stderr
        super().emit(record)


def configure_logging(
    *, level: str | None = None, fmt: str | None = None, file: str | None = None
) -> None:
    """Set up the package logger once per process (the CLI calls it in `main()`)."""
    level_name = (level or os.getenv("LOG_LEVEL") or "INFO").upper()
    format_name = (fmt or os.getenv("LOG_FORMAT") or "text").lower()
    log_file = file or os.getenv("LOG_FILE")
    formatter: logging.Formatter = JsonFormatter() if format_name == "json" else TextFormatter()

    handlers: list[logging.Handler] = [_StderrHandler(sys.stderr)]
    if log_file:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))

    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(_ContextFilter())
        logger.addHandler(handler)
    logger.setLevel(getattr(logging, level_name, logging.INFO))
    logger.propagate = False


@contextmanager
def log_run(run_id: int) -> Iterator[None]:
    """Tag every record inside the block with the sync run id."""
    token = _run_id.set(run_id)
    try:
        yield
    finally:
        _run_id.reset(token)


@contextmanager
def log_step(name: str) -> Iterator[None]:
    """Tag every record inside the block with the pipeline step."""
    token = _step.set(name)
    try:
        yield
    finally:
        _step.reset(token)
