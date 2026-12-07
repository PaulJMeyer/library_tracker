import json
import logging
from collections.abc import Iterator

import pytest

from library_tracker.clients.library import LibraryClientError
from library_tracker.logging_config import (
    JsonFormatter,
    TextFormatter,
    configure_logging,
    get_logger,
    log_run,
    log_step,
)
from library_tracker.services.sync import SyncReport


@pytest.fixture
def logs(capsys: pytest.CaptureFixture[str]) -> Iterator[pytest.CaptureFixture[str]]:
    configure_logging(level="INFO", fmt="json")
    try:
        yield capsys
    finally:
        logger = logging.getLogger("library_tracker")
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
        logger.propagate = True
        logger.setLevel(logging.NOTSET)


def _records(capsys: pytest.CaptureFixture[str]) -> list[dict[str, object]]:
    return [json.loads(line) for line in capsys.readouterr().err.splitlines()]


def test_records_carry_run_id_step_and_extra_fields(logs: pytest.CaptureFixture[str]) -> None:
    with log_run(17), log_step("Katalogsuche"):
        get_logger("sync").info("gesucht", extra={"searched": 4})
    get_logger("sync").info("danach")

    first, second = _records(logs)
    assert first["run_id"] == 17
    assert first["step"] == "Katalogsuche"
    assert first["searched"] == 4
    assert first["level"] == "INFO"
    assert "run_id" not in second and "step" not in second


def test_failed_step_is_logged_as_warning_with_duration(logs: pytest.CaptureFixture[str]) -> None:
    report = SyncReport()

    def fail() -> None:
        raise LibraryClientError("Login fehlgeschlagen")

    assert report.step("Bibliothek-Login", fail) is None

    records = _records(logs)
    warning = next(record for record in records if record["level"] == "WARNING")
    assert warning["step"] == "Bibliothek-Login"
    assert warning["error"] == "LibraryClientError"
    assert "Login fehlgeschlagen" in str(warning["message"])
    assert "duration_s" in warning
    assert report.warnings == ["Bibliothek-Login fehlgeschlagen"]


def test_successful_step_logs_start_and_end(logs: pytest.CaptureFixture[str]) -> None:
    assert SyncReport().step("DNB", lambda: 3) == 3
    messages = [(record["step"], record["message"]) for record in _records(logs)]
    assert messages == [("DNB", "Schritt gestartet"), ("DNB", "Schritt beendet")]


def test_text_format_is_one_readable_line() -> None:
    record = logging.makeLogRecord(
        {"msg": "Hallo %s", "args": ("Welt",), "levelname": "WARNING", "name": "x"}
    )
    record.run_id = 3
    record.step = "DNB"
    record.duration_s = 1.5
    line = TextFormatter().format(record)
    assert line.endswith("WARNING [run=3 step=DNB] Hallo Welt duration_s=1.5")
    assert json.loads(JsonFormatter().format(record))["message"] == "Hallo Welt"


def test_log_file_receives_the_records(tmp_path, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "logs" / "run.log"
    configure_logging(level="DEBUG", fmt="text", file=str(path))
    try:
        get_logger().debug("in die Datei")
    finally:
        logger = logging.getLogger("library_tracker")
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()
        logger.propagate = True
        logger.setLevel(logging.NOTSET)
    assert "in die Datei" in path.read_text(encoding="utf-8")
