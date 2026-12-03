import sqlite3
from pathlib import Path
from unittest.mock import patch

from library_tracker.cli import main
from library_tracker.database import get_connection
from library_tracker.output import format_database_status
from library_tracker.repositories.status import (
    finish_sync_run,
    get_database_status,
    get_last_sync_run,
    start_sync_run,
)
from library_tracker.services.sync import SyncReport


def _add_book(connection: sqlite3.Connection, isbn: str, list_type: str, active: int = 1) -> None:
    connection.execute(
        "INSERT OR IGNORE INTO reado_books VALUES (?, 'https://reado.app/book', 'first', 'last')",
        (isbn,),
    )
    connection.execute(
        "INSERT INTO reado_list_memberships VALUES (?, ?, 'first', 'last', ?)",
        (isbn, list_type, active),
    )


def test_empty_database_status(connection: sqlite3.Connection) -> None:
    status = get_database_status(connection)

    assert status["lists"] == {}
    assert status["wishlist_books"] == 0
    assert status["last_run"] is None
    text = format_database_status(status)
    assert "noch keine Liste gelesen" in text
    assert "Letzter Lauf: nie" in text


def test_database_status_counts(connection: sqlite3.Connection) -> None:
    _add_book(connection, "9780000000001", "wishlist")
    _add_book(connection, "9780000000002", "wishlist")
    _add_book(connection, "9780000000002", "second_wishlist")  # counted once as a wishlist book
    _add_book(connection, "9780000000003", "completed")
    _add_book(connection, "9780000000004", "wishlist", active=0)
    connection.executemany(
        "INSERT INTO catalog_searches VALUES (?, ?, '2026-12-01T03:00:00+00:00')",
        [("9780000000001", "https://opac/hit"), ("9789999999999", None)],
    )
    connection.execute(
        "INSERT INTO library_matches (reado_isbn, matched_isbn, source, matched_at) "
        "VALUES ('9780000000001', '9780000000001', 'reado', 'now')"
    )
    connection.execute(
        "INSERT INTO catalog_editions (reado_isbn, isbn, source, found_at) "
        "VALUES ('9780000000001', '9780000000001', 'reado', 'now')"
    )
    connection.commit()

    status = get_database_status(connection)

    assert status["lists"] == {"completed": 1, "second_wishlist": 1, "wishlist": 2}
    assert status["wishlist_books"] == 2
    assert status["matched_books"] == 1
    assert status["catalog_editions"] == 1
    assert status["searched_isbns"] == 2
    assert status["catalog_hits"] == 1
    # The READO ISBN of the second book was never searched.
    assert status["open_isbns"] == 1
    assert status["books_with_open_isbns"] == 1
    text = format_database_status(status)
    assert "Wunschliste: 2" in text
    assert "Abgeschlossen: 1" in text
    assert "noch offene ISBNs: 1 bei 1 Büchern" in text


def test_sync_runs_are_recorded(connection: sqlite3.Connection) -> None:
    first = start_sync_run(connection, "2026-12-01T03:17:00+00:00")
    finish_sync_run(connection, first, "2026-12-01T03:40:00+00:00", [])
    assert get_last_sync_run(connection) == {
        "started_at": "2026-12-01T03:17:00+00:00",
        "finished_at": "2026-12-01T03:40:00+00:00",
        "warnings": [],
    }

    second = start_sync_run(connection, "2026-12-02T03:17:00+00:00")
    unfinished = get_database_status(connection)
    assert unfinished["last_run"] is not None
    assert unfinished["last_run"]["finished_at"] is None
    assert "nicht zu Ende gelaufen" in format_database_status(unfinished)

    finish_sync_run(
        connection,
        second,
        "2026-12-02T03:30:00+00:00",
        ["DNB fehlgeschlagen", "Katalogsuche: 2 Fehler"],
    )
    text = format_database_status(get_database_status(connection))
    assert "2 Warnung(en)" in text
    assert "  - DNB fehlgeschlagen" in text


def test_sync_command_records_its_run_and_status_shows_it(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    db_path = tmp_path / "status.db"
    report = SyncReport()
    report.warnings.append("DNB fehlgeschlagen")
    with (
        patch("library_tracker.cli.run_sync", return_value=report),
        patch(
            "library_tracker.database.get_connection", side_effect=lambda: get_connection(db_path)
        ),
    ):
        assert main(["sync"]) == 1
        capsys.readouterr()
        assert main(["status"]) == 0

    output = capsys.readouterr().out
    assert "1 Warnung(en)" in output
    assert "  - DNB fehlgeschlagen" in output
