from pathlib import Path

from library_tracker.database import get_connection, initialize_database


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


def test_existing_failed_editions_count_as_failed_once(tmp_path: Path) -> None:
    """Editions that failed before the counter existed were already warned about."""
    connection = get_connection(tmp_path / "old.db")
    initialize_database(connection)
    connection.execute("ALTER TABLE catalog_editions DROP COLUMN memorize_failures")
    connection.execute("INSERT INTO reado_books VALUES ('1', 'url', 'f', 'l')")
    connection.executemany(
        "INSERT INTO catalog_editions (reado_isbn, isbn, source, found_at, memorize_status)"
        " VALUES ('1', ?, 'dnb', 'now', ?)",
        [("a", "failed"), ("b", "added")],
    )
    connection.commit()

    initialize_database(connection)
    rows = connection.execute(
        "SELECT isbn, memorize_failures FROM catalog_editions ORDER BY isbn"
    ).fetchall()
    connection.close()

    assert rows == [("a", 1), ("b", 0)]
