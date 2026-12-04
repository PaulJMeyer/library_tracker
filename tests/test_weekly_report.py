from __future__ import annotations

import datetime
import sqlite3
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from library_tracker.cli import main
from library_tracker.clients.telegram import TelegramClient
from library_tracker.database import get_connection
from library_tracker.models import Copy, DailyCopyStatus, Item, Loan
from library_tracker.repositories.availability import persist_items
from library_tracker.repositories.status import finish_sync_run, start_sync_run
from library_tracker.repositories.weekly_reports import get_last_report, save_report_week
from library_tracker.services.sync import SyncReport
from library_tracker.services.weekly_report import (
    availability_changes,
    build_weekly_report,
    most_loaned_books,
    orderable_only,
    report_week,
    weekly_report_due,
)
from library_tracker.telegram_messages import format_weekly_report

CENTRAL = "10-Zentralbibliothek / 1.OG Romane"
SUNDAY = datetime.date(2026, 12, 6)


def row(title: str, day: datetime.date, status: str) -> DailyCopyStatus:
    return {
        "title": title,
        "media_number": title,
        "branch": CENTRAL,
        "day": day.isoformat(),
        "status": status,
    }


def item(title: str, status: str) -> Item:
    copy: Copy = {
        "media_number": title,
        "signature": "",
        "branch": CENTRAL,
        "status_text": status,
        "status": status,  # type: ignore[typeddict-item]
        "due_date": None,
        "is_central": True,
    }
    return {"title": title, "overall_status": status, "copies": [copy]}  # type: ignore[typeddict-item]


def days_ago(days: int) -> datetime.date:
    return SUNDAY - datetime.timedelta(days=days)


def test_report_due_on_report_day_once_per_week() -> None:
    saturday = days_ago(1)
    assert report_week(SUNDAY) == "2026-W49"
    assert weekly_report_due(None, saturday, 7)  # first report right away
    assert not weekly_report_due(None, SUNDAY, 0)  # switched off
    last = ("2026-W48", "2026-11-29T02:17:00+00:00")
    assert not weekly_report_due(last, saturday, 7)
    assert weekly_report_due(last, SUNDAY, 7)
    assert not weekly_report_due(("2026-W49", "2026-12-06T03:17:00+01:00"), SUNDAY, 7)
    # The first report on a Thursday does not skip that Sunday.
    assert weekly_report_due(("2026-W49", "2026-12-03T03:17:00+01:00"), SUNDAY, 7)
    # Sunday run missing: caught up on Monday, then back to Sundays.
    assert weekly_report_due(last, datetime.date(2026, 12, 7), 7)
    assert not weekly_report_due(
        ("2026-W50", "2026-12-07T03:17:00+01:00"), datetime.date(2026, 12, 8), 7
    )


def test_availability_changes_compare_today_with_the_week_before() -> None:
    start = days_ago(6)
    rows = [
        row("Wieder da", days_ago(8), "entliehen"),
        row("Wieder da", days_ago(7), "entliehen"),
        row("Wieder da", SUNDAY, "ausleihbar"),
        row("Jetzt weg", days_ago(7), "ausleihbar"),
        row("Jetzt weg", SUNDAY, "entliehen"),
        row("Gleich", days_ago(7), "ausleihbar"),
        row("Gleich", SUNDAY, "ausleihbar"),
        row("Neu diese Woche", days_ago(2), "entliehen"),
        row("Neu diese Woche", SUNDAY, "ausleihbar"),
        row("Nicht mehr auf der Merkliste", days_ago(7), "ausleihbar"),
    ]

    assert availability_changes(rows, start, SUNDAY) == (["Wieder da"], ["Jetzt weg"])


def test_orderable_only_means_no_free_copy_in_the_central_library() -> None:
    elsewhere: DailyCopyStatus = {
        **row("Nur Zweigstelle", SUNDAY, "ausleihbar"),
        "branch": "21-Vahr / Romane",
    }
    rows = [row("Zentral", SUNDAY, "ausleihbar"), elsewhere]
    assert orderable_only(rows, ["Zentral", "Nur Zweigstelle"], SUNDAY) == ["Nur Zweigstelle"]


def test_most_loaned_counts_all_editions_of_a_book_together() -> None:
    editions: list[DailyCopyStatus] = []
    for title in ("Babel : Roman", "Babel"):
        for offset in range(10):
            copy = row(title, days_ago(offset), "entliehen")
            copy["media_number"] = title + str(offset % 2)
            editions.append(copy)
    rows = editions + [
        row("Anderes", days_ago(offset), "ausleihbar" if offset else "entliehen")
        for offset in range(10)
    ]
    stats = most_loaned_books(rows, days_ago(6).isoformat())
    assert [stat["title"] for stat in stats] == ["Babel : Roman", "Anderes"]


def _seed(connection: sqlite3.Connection) -> None:
    def at(day: datetime.date) -> datetime.datetime:
        return datetime.datetime(day.year, day.month, day.day, 2, 17, tzinfo=datetime.UTC)

    for offset in range(35, -1, -1):
        day = days_ago(offset)
        rare_status = "ausleihbar" if offset in (0, 3) else "entliehen"
        persist_items(
            connection,
            [
                item("¬Die¬ Zeitmaschine : Roman", rare_status),
                item("Wieder da", "ausleihbar" if offset == 0 else "entliehen"),
                item("Immer da", "ausleihbar"),
            ],
            checked_at=at(day),
        )
    with connection:
        for isbn in ("9780000000001", "9780000000002", "9780000000003"):
            connection.execute(
                "INSERT INTO reado_books VALUES (?, 'u', ?, ?)",
                (isbn, days_ago(2).isoformat(), days_ago(2).isoformat()),
            )
        connection.execute(
            "INSERT INTO reado_list_memberships VALUES ('9780000000001', 'wishlist', ?, ?, 1)",
            (days_ago(2).isoformat(), SUNDAY.isoformat()),
        )
        connection.execute(
            """INSERT INTO catalog_editions (reado_isbn, isbn, source, found_at, catalog_title,
               memorize_status, memorize_checked_at)
               VALUES ('9780000000001', '9780000000001', 'reado', ?, 'Frisch : gemerkt', 'added', ?)""",
            (days_ago(2).isoformat(), days_ago(2).isoformat() + "T02:20:00+00:00"),
        )
        connection.execute(
            """INSERT INTO catalog_editions (reado_isbn, isbn, source, found_at, catalog_title,
               memorize_status, memorize_checked_at)
               VALUES ('9780000000003', '9780000000003', 'reado', ?, 'Alt', 'added', ?)""",
            (days_ago(20).isoformat(), days_ago(20).isoformat() + "T02:20:00+00:00"),
        )
        connection.execute(
            "INSERT INTO merkliste_removals VALUES ('9780000000002', 'Gelesen', 'removed', ?)",
            (days_ago(1).isoformat() + "T02:21:00+00:00",),
        )
    run = start_sync_run(connection, days_ago(1).isoformat() + "T02:17:00+00:00")
    finish_sync_run(connection, run, days_ago(1).isoformat() + "T02:30:00+00:00", ["DNB weg"])
    run = start_sync_run(connection, SUNDAY.isoformat() + "T02:17:00+00:00")
    finish_sync_run(connection, run, SUNDAY.isoformat() + "T02:30:00+00:00", [])


def test_weekly_report_content(connection: sqlite3.Connection) -> None:
    _seed(connection)
    loans: list[Loan] = [
        {
            "title": "Später fällig",
            "author": "",
            "media_number": "",
            "signature": "",
            "branch": "",
            "borrowed_since": None,
            "due_date": "20.12.2026",
            "renewal_note": "",
        },
        {
            "title": "Bald fällig",
            "author": "",
            "media_number": "",
            "signature": "",
            "branch": "",
            "borrowed_since": None,
            "due_date": "08.12.2026",
            "renewal_note": "",
        },
    ]

    report = build_weekly_report(connection, SUNDAY, loans=loans)

    assert (report["start"], report["end"]) == ("2026-11-30", "2026-12-06")
    assert report["new_wishlist_books"] == 1
    assert report["added_titles"] == ["Frisch : gemerkt"]
    assert report["removed_titles"] == ["Gelesen"]
    assert report["became_available"] == ["Wieder da", "¬Die¬ Zeitmaschine : Roman"]
    assert report["rare_chances"] == ["Wieder da", "¬Die¬ Zeitmaschine : Roman"]
    assert [stat["title"] for stat in report["most_loaned"]] == [
        "Wieder da",
        "¬Die¬ Zeitmaschine : Roman",
    ]
    assert [loan["title"] for loan in report["loans"] or []] == ["Bald fällig", "Später fällig"]
    assert (report["runs"], report["runs_with_warnings"]) == (2, 1)

    report["owners"]["frisch|"] = frozenset({"second_wishlist"})
    message = format_weekly_report(report, second_owner="Alex")
    assert "• Frisch (Alex)" in message
    assert message.startswith("<b>📊 Wochenbericht 30.11.–06.12.2026</b>")
    assert "• 1 neues Buch auf der Wunschliste" in message
    assert "<i>Neu auf der Merkliste (1)</i>\n• Frisch (Alex)" in message
    assert "<i>Wieder ausleihbar oder bestellbar (2)</i>" in message
    assert "(bestellbar)" not in message  # both free in the Zentralbibliothek
    assert "• Die Zeitmaschine" in message
    assert "⭐ Seltene Chancen der Woche" in message
    assert "1. Wieder da – 97%" in message
    assert "• Bald fällig – bis 08.12." in message
    assert "• Noch 1 ISBN zu suchen" in message
    assert "• 2 Läufe, 1 mit Warnungen diese Woche" in message


def test_weekly_report_without_changes(connection: sqlite3.Connection) -> None:
    message = format_weekly_report(build_weekly_report(connection, SUNDAY))
    assert message.count("– keine Änderungen –") == 2
    assert "Ausgeliehen" not in message  # loans unknown without the library account
    assert "Seltene Chancen" not in message
    assert "zu suchen" not in message  # no open ISBNs


def test_report_week_is_stored_per_chat(connection: sqlite3.Connection) -> None:
    assert get_last_report(connection, "42") is None
    save_report_week(connection, "42", "2026-W49", "2026-12-06T02:30:00+00:00")
    assert get_last_report(connection, "42") == ("2026-W49", "2026-12-06T02:30:00+00:00")


def _sync(tmp_path: Path, today: datetime.date) -> Mock:
    client = Mock(spec=TelegramClient)
    client.chat_id = "42"
    report = SyncReport()
    report.scrape = {"total_entries": 0, "all_titles": [], "entries": [], "items": [], "loans": []}
    db_path = tmp_path / "library_tracker.db"
    with (
        patch("library_tracker.cli._telegram_client", return_value=client),
        patch("library_tracker.cli.run_sync", return_value=report),
        patch("library_tracker.cli.print_scrape_result"),
        patch("library_tracker.cli._local_today", return_value=today),
        patch(
            "library_tracker.database.get_connection", side_effect=lambda: get_connection(db_path)
        ),
    ):
        main(["sync", "--telegram"])
    return client


def _weekly_sent(client: Mock) -> bool:
    return any("Wochenbericht" in str(call.args[0]) for call in client.send_message.call_args_list)


def test_sync_sends_first_report_then_on_report_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("WEEKLY_REPORT_WEEKDAY", raising=False)
    assert _weekly_sent(_sync(tmp_path, days_ago(3)))  # first report on the next run
    assert not _weekly_sent(_sync(tmp_path, days_ago(2)))
    assert _weekly_sent(_sync(tmp_path, SUNDAY))
    assert not _weekly_sent(_sync(tmp_path, SUNDAY))


def test_failing_weekly_report_keeps_the_run_successful(tmp_path: Path) -> None:
    with patch("library_tracker.cli.build_weekly_report", side_effect=RuntimeError("db")):
        client = _sync(tmp_path, SUNDAY)
    assert client.send_message.call_count == 1  # the overview


def test_weekly_report_command_prints(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db_path = tmp_path / "library_tracker.db"
    with (
        patch("library_tracker.cli._local_today", return_value=SUNDAY),
        patch(
            "library_tracker.database.get_connection", side_effect=lambda: get_connection(db_path)
        ),
    ):
        assert main(["weekly-report"]) == 0
    assert "Wochenbericht 30.11.–06.12.2026" in capsys.readouterr().out
