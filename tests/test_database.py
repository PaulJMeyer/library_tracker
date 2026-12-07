import sqlite3
from pathlib import Path

import pytest

from library_tracker import database
from library_tracker.database import (
    SCHEMA_VERSION,
    DatabaseVersionError,
    get_connection,
    get_schema_version,
    initialize_database,
)


def test_connection_and_schema(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "tracker.db"
    connection = get_connection(path)
    try:
        initialize_database(connection)
        assert path.exists()
        assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"copies", "reado_books", "openlibrary_editions"} <= tables
        initialize_database(connection)
    finally:
        connection.close()


def test_migrates_old_reado_wishlist_schema(tmp_path: Path) -> None:
    connection = get_connection(tmp_path / "old.db")
    connection.execute(
        """
        CREATE TABLE reado_books (
            isbn13 TEXT PRIMARY KEY,
            reado_url TEXT NOT NULL,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            on_wishlist INTEGER NOT NULL
        )
        """
    )
    connection.execute(
        "INSERT INTO reado_books VALUES (?, ?, ?, ?, ?)",
        ("9780000000106", "url", "first", "last", 1),
    )
    connection.commit()

    initialize_database(connection)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(reado_books)")}
    membership = connection.execute(
        "SELECT isbn13, list_type, is_active FROM reado_list_memberships"
    ).fetchone()
    connection.close()

    assert "on_wishlist" not in columns
    assert membership == ("9780000000106", "wishlist", 1)


def test_new_database_starts_at_the_current_schema_version(tmp_path: Path) -> None:
    path = tmp_path / "new.db"
    connection = get_connection(path)
    try:
        initialize_database(connection)
        assert get_schema_version(connection) == SCHEMA_VERSION
    finally:
        connection.close()
    # Nothing to migrate, so no backup either.
    assert not list(tmp_path.glob("*.backup-*"))


def test_unversioned_database_is_migrated_once_and_backed_up(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    connection = get_connection(path)
    connection.execute(
        "CREATE TABLE telegram_overviews (chat_id TEXT, fingerprint TEXT, sent_at TEXT)"
    )
    connection.commit()

    initialize_database(connection)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(telegram_overviews)")}
    version = get_schema_version(connection)
    connection.close()

    assert "books" in columns
    assert version == SCHEMA_VERSION
    backup = sqlite3.connect(tmp_path / "old.db.backup-v0")
    try:
        backup_columns = {row[1] for row in backup.execute("PRAGMA table_info(telegram_overviews)")}
    finally:
        backup.close()
    assert "books" not in backup_columns


def test_failing_migration_keeps_the_last_good_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def add_column(connection: sqlite3.Connection) -> None:
        connection.execute("ALTER TABLE sync_runs ADD COLUMN note TEXT")

    def broken(connection: sqlite3.Connection) -> None:
        connection.execute("ALTER TABLE sync_runs ADD COLUMN other TEXT")
        raise RuntimeError("boom")

    connection = get_connection(tmp_path / "db.sqlite")
    initialize_database(connection)
    current = database.SCHEMA_VERSION
    monkeypatch.setattr(
        database, "MIGRATIONS", (*database.MIGRATIONS, ("note", add_column), ("broken", broken))
    )
    monkeypatch.setattr(database, "SCHEMA_VERSION", current + 2)

    with pytest.raises(RuntimeError, match="boom"):
        initialize_database(connection)

    columns = {row[1] for row in connection.execute("PRAGMA table_info(sync_runs)")}
    assert get_schema_version(connection) == current + 1
    assert "note" in columns
    assert "other" not in columns  # rolled back together with the version number
    connection.close()


def test_database_from_a_newer_version_is_refused(tmp_path: Path) -> None:
    connection = get_connection(tmp_path / "db.sqlite")
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    try:
        with pytest.raises(DatabaseVersionError, match="newer"):
            initialize_database(connection)
    finally:
        connection.close()


def test_migration_2_counts_existing_failed_editions_once(tmp_path: Path) -> None:
    """Editions that failed before the counter existed were already warned about."""
    connection = get_connection(tmp_path / "v1.db")
    initialize_database(connection)
    connection.execute("ALTER TABLE catalog_editions DROP COLUMN memorize_failures")
    connection.execute("INSERT INTO reado_books VALUES ('1', 'url', 'f', 'l')")
    connection.executemany(
        "INSERT INTO catalog_editions (reado_isbn, isbn, source, found_at, memorize_status)"
        " VALUES ('1', ?, 'dnb', 'now', ?)",
        [("a", "failed"), ("b", "added")],
    )
    connection.execute("PRAGMA user_version = 1")
    connection.commit()

    initialize_database(connection)
    rows = connection.execute(
        "SELECT isbn, memorize_failures FROM catalog_editions ORDER BY isbn"
    ).fetchall()
    version = get_schema_version(connection)
    connection.close()

    assert rows == [("a", 1), ("b", 0)]
    assert version == SCHEMA_VERSION == 2
