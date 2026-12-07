"""Progress output of long-running steps.

`log()` writes an INFO record to the package logger (stderr, see `logging_config`),
so stdout stays for results. Services take it as the default `progress`/`log`
callback; tests pass their own.
"""

from __future__ import annotations

from library_tracker.logging_config import get_logger

_logger = get_logger("progress")


def log(message: str) -> None:
    _logger.info(message.strip())
