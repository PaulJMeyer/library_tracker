from __future__ import annotations

import datetime
import sqlite3
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from library_tracker.cli import main
from library_tracker.clients.telegram import TelegramClient
from library_tracker.database import get_connection
from library_tracker.models import Item
from library_tracker.repositories.telegram_overviews import (
    get_last_books,
    get_last_fingerprint,
    overview_fingerprint,
    save_fingerprint,
)
from library_tracker.services.sync import SyncReport
from library_tracker.telegram_messages import format_telegram_message


@pytest.fixture(autouse=True)
def no_weekly_report(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests count overview messages; the weekly report has its own tests."""
    monkeypatch.setenv("WEEKLY_REPORT_WEEKDAY", "0")


def test_fingerprint_ignores_the_date_line() -> None:
    first = format_telegram_message([], datetime.date(2026, 1, 1))
    second = format_telegram_message([], datetime.date(2026, 1, 2))
    changed = format_telegram_message([], datetime.date(2026, 1, 2), added_titles=["Neu"])

    assert overview_fingerprint(first) == overview_fingerprint(second)
    assert overview_fingerprint(first) != overview_fingerprint(changed)


def test_fingerprint_is_stored_per_chat(connection: sqlite3.Connection) -> None:
    assert get_last_fingerprint(connection, "42") is None
    save_fingerprint(connection, "42", "a")
    save_fingerprint(connection, "42", "b")
    save_fingerprint(connection, "7", "c")

    assert get_last_fingerprint(connection, "42") == "b"
    assert get_last_fingerprint(connection, "7") == "c"


def _item(title: str) -> Item:
    return {
        "title": title,
        "overall_status": "ausleihbar",
        "copies": [
            {
                "media_number": "1",
                "signature": "",
                "branch": "10-Zentralbibliothek / 1.OG Romane",
                "status_text": "ausleihbar",
                "status": "ausleihbar",
                "due_date": None,
                "is_central": True,
            }
        ],
    }


def _report(
    *,
    added: list[str] | None = None,
    warnings: list[str] | None = None,
    items: list[Item] | None = None,
) -> SyncReport:
    report = SyncReport()
    report.scrape = {
        "total_entries": 0,
        "all_titles": [],
        "entries": [],
        "items": items or [],
        "loans": [],
    }
    report.added_titles = added or []
    report.warnings = warnings or []
    return report


def _run(tmp_path: Path, report: SyncReport, *args: str) -> Mock:
    client = Mock(spec=TelegramClient)
    client.chat_id = "42"
    db_path = tmp_path / "library_tracker.db"
    with (
        patch("library_tracker.cli._telegram_client", return_value=client),
        patch("library_tracker.cli.run_sync", return_value=report),
        patch("library_tracker.cli.print_scrape_result"),
        patch(
            "library_tracker.database.get_connection", side_effect=lambda: get_connection(db_path)
        ),
    ):
        main(["sync", "--telegram", *args])
    return client


def test_sync_sends_overview_only_when_it_changed(tmp_path: Path) -> None:
    assert _run(tmp_path, _report()).send_message.call_count == 1
    assert _run(tmp_path, _report()).send_message.call_count == 0
    assert _run(tmp_path, _report(added=["Neu"])).send_message.call_count == 1
    assert _run(tmp_path, _report(added=["Neu"])).send_message.call_count == 0
    assert _run(tmp_path, _report()).send_message.call_count == 1


def test_new_marker_alone_does_not_resend(tmp_path: Path) -> None:
    def sent(client: Mock) -> str:
        return str(client.send_message.call_args.args[0])

    first = _run(tmp_path, _report(items=[_item("Altes Buch")]))
    assert "🆕" not in sent(first)  # nothing known before the first overview
    second = _run(tmp_path, _report(items=[_item("Altes Buch"), _item("Neues Buch")]))
    assert "• 🆕 Neues Buch" in sent(second)
    assert "• Altes Buch" in sent(second)
    unchanged = _run(tmp_path, _report(items=[_item("Altes Buch"), _item("Neues Buch")]))
    assert unchanged.send_message.call_count == 0
    removed = _run(tmp_path, _report(items=[_item("Neues Buch")]))
    assert "🆕" not in sent(removed)


def test_sync_always_sends_with_flag_or_warnings(tmp_path: Path) -> None:
    _run(tmp_path, _report())
    assert _run(tmp_path, _report(), "--always").send_message.call_count == 1
    assert _run(tmp_path, _report(warnings=["DNB fehlgeschlagen"])).send_message.call_count == 1
    assert _run(tmp_path, _report(warnings=["DNB fehlgeschlagen"])).send_message.call_count == 1


def test_failed_send_is_retried_next_run(tmp_path: Path) -> None:
    client = Mock(spec=TelegramClient)
    client.chat_id = "42"
    client.send_message.side_effect = RuntimeError("network")
    db_path = tmp_path / "library_tracker.db"
    with (
        patch("library_tracker.cli._telegram_client", return_value=client),
        patch("library_tracker.cli.run_sync", return_value=_report()),
        patch("library_tracker.cli.print_scrape_result"),
        patch(
            "library_tracker.database.get_connection", side_effect=lambda: get_connection(db_path)
        ),
    ):
        try:
            main(["sync", "--telegram"])
        except RuntimeError:
            pass

    assert _run(tmp_path, _report()).send_message.call_count == 1


def test_fingerprint_changes_daily_while_a_loan_is_due() -> None:
    from library_tracker.models import Loan

    loan: Loan = {
        "title": "Beispielroman",
        "author": "",
        "media_number": "",
        "signature": "",
        "branch": "",
        "borrowed_since": None,
        "due_date": "05.12.2026",
        "renewal_note": "",
    }
    first = format_telegram_message([], datetime.date(2026, 12, 2), loans=[loan])
    second = format_telegram_message([], datetime.date(2026, 12, 3), loans=[loan])

    assert overview_fingerprint(first) != overview_fingerprint(second)


def test_last_books_are_stored_with_the_fingerprint(connection: sqlite3.Connection) -> None:
    assert get_last_books(connection, "42") is None
    save_fingerprint(connection, "42", "a")
    assert get_last_books(connection, "42") is None
    save_fingerprint(connection, "42", "b", [])
    assert get_last_books(connection, "42") == set()
    save_fingerprint(connection, "42", "c", ["ausleihbar|x|", "bestellbar|y|1"])
    assert get_last_books(connection, "42") == {"ausleihbar|x|", "bestellbar|y|1"}


def test_rare_marker_alone_does_not_resend(tmp_path: Path) -> None:
    items = [_item("Zeitmaschine")]
    with patch("library_tracker.cli.get_rare_chance_books", return_value=set()):
        assert _run(tmp_path, _report(items=items)).send_message.call_count == 1
    with patch("library_tracker.cli.get_rare_chance_books", return_value={"zeitmaschine|"}):
        assert _run(tmp_path, _report(items=items)).send_message.call_count == 0
        changed = _run(tmp_path, _report(items=items, added=["Neu"]))
    message = str(changed.send_message.call_args.args[0])
    assert "• ⭐ Zeitmaschine" in message
    assert "seltene Chance" in message


def test_failing_rare_chance_only_drops_the_marker(tmp_path: Path) -> None:
    with patch("library_tracker.cli.get_rare_chance_books", side_effect=RuntimeError("db")):
        client = _run(tmp_path, _report(items=[_item("Zeitmaschine")]))
    assert "• Zeitmaschine" in str(client.send_message.call_args.args[0])
