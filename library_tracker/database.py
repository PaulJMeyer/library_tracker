from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

DEFAULT_DB_PATH = Path("data/library_tracker.db")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS copies (
    media_number TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    signature TEXT NOT NULL,
    branch TEXT NOT NULL,
    is_central INTEGER NOT NULL CHECK (is_central IN (0, 1)),
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS availability_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_number TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    status TEXT NOT NULL,
    status_text TEXT NOT NULL,
    due_date TEXT,
    FOREIGN KEY (media_number) REFERENCES copies(media_number) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_snapshots_media_number_checked_at
    ON availability_snapshots (media_number, checked_at);

CREATE TABLE IF NOT EXISTS reado_books (
    isbn13 TEXT PRIMARY KEY,
    reado_url TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reado_list_memberships (
    isbn13 TEXT NOT NULL,
    list_type TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    is_active INTEGER NOT NULL CHECK (is_active IN (0, 1)),
    PRIMARY KEY (isbn13, list_type),
    FOREIGN KEY (isbn13) REFERENCES reado_books(isbn13) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_reado_list_memberships_active
    ON reado_list_memberships(list_type, is_active);

CREATE TABLE IF NOT EXISTS openlibrary_works (
    work_key TEXT PRIMARY KEY,
    title TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bibliographic_resolutions (
    isbn13 TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('resolved', 'not_found', 'ambiguous', 'failed')),
    work_key TEXT,
    resolved_at TEXT NOT NULL,
    source TEXT NOT NULL,
    error_message TEXT,
    FOREIGN KEY (isbn13) REFERENCES reado_books(isbn13) ON DELETE CASCADE,
    FOREIGN KEY (work_key) REFERENCES openlibrary_works(work_key)
);

CREATE TABLE IF NOT EXISTS google_books_volumes (
    volume_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    authors_json TEXT NOT NULL,
    language TEXT,
    publisher TEXT,
    published_date TEXT
);

CREATE TABLE IF NOT EXISTS google_books_identifiers (
    volume_id TEXT NOT NULL,
    identifier_type TEXT NOT NULL,
    identifier TEXT NOT NULL,
    PRIMARY KEY (volume_id, identifier_type, identifier),
    FOREIGN KEY (volume_id) REFERENCES google_books_volumes(volume_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS google_books_resolutions (
    isbn13 TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('found', 'not_found', 'ambiguous', 'failed')),
    volume_id TEXT,
    resolved_at TEXT NOT NULL,
    error_message TEXT,
    FOREIGN KEY (isbn13) REFERENCES reado_books(isbn13) ON DELETE CASCADE,
    FOREIGN KEY (volume_id) REFERENCES google_books_volumes(volume_id)
);

CREATE TABLE IF NOT EXISTS openlibrary_editions (
    edition_key TEXT PRIMARY KEY,
    work_key TEXT NOT NULL,
    title TEXT NOT NULL,
    physical_format TEXT,
    print_status TEXT NOT NULL CHECK (print_status IN ('confirmed', 'unknown')),
    FOREIGN KEY (work_key) REFERENCES openlibrary_works(work_key) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS openlibrary_edition_languages (
    edition_key TEXT NOT NULL,
    language TEXT NOT NULL CHECK (language IN ('de', 'en')),
    PRIMARY KEY (edition_key, language),
    FOREIGN KEY (edition_key) REFERENCES openlibrary_editions(edition_key) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS openlibrary_edition_isbns (
    edition_key TEXT NOT NULL,
    isbn_type TEXT NOT NULL,
    isbn TEXT NOT NULL,
    PRIMARY KEY (edition_key, isbn_type, isbn),
    FOREIGN KEY (edition_key) REFERENCES openlibrary_editions(edition_key) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS openlibrary_title_links (
    isbn13 TEXT PRIMARY KEY,
    work_key TEXT,
    searched_at TEXT NOT NULL,
    FOREIGN KEY (isbn13) REFERENCES reado_books(isbn13) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS dnb_lookups (
    isbn13 TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('found', 'not_found')),
    title TEXT,
    authors_json TEXT NOT NULL,
    searched_at TEXT NOT NULL,
    -- Version of the edition search (2 = all result pages, not only the first 50 records).
    search_version INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (isbn13) REFERENCES reado_books(isbn13) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS dnb_editions (
    isbn13 TEXT NOT NULL,
    edition_isbn TEXT NOT NULL,
    title TEXT NOT NULL,
    PRIMARY KEY (isbn13, edition_isbn),
    FOREIGN KEY (isbn13) REFERENCES reado_books(isbn13) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS catalog_searches (
    isbn TEXT PRIMARY KEY,
    hit_url TEXT,
    searched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS library_matches (
    reado_isbn TEXT PRIMARY KEY,
    matched_isbn TEXT NOT NULL,
    source TEXT NOT NULL,
    matched_at TEXT NOT NULL,
    catalog_title TEXT,
    memorize_status TEXT CHECK (
        memorize_status IN (
            'added', 'already_listed', 'failed', 'needs_review', 'ebook', 'other_title'
        )
    ),
    memorize_checked_at TEXT,
    FOREIGN KEY (reado_isbn) REFERENCES reado_books(isbn13) ON DELETE CASCADE
);

-- Every catalog edition found for a wishlist book (library_matches keeps the first one).
CREATE TABLE IF NOT EXISTS catalog_editions (
    reado_isbn TEXT NOT NULL,
    isbn TEXT NOT NULL,
    source TEXT NOT NULL,
    found_at TEXT NOT NULL,
    catalog_title TEXT,
    -- Space-separated copy numbers of the catalog record: identify the record on the Merkliste.
    media_numbers TEXT,
    memorize_status TEXT CHECK (
        memorize_status IN (
            'added', 'already_listed', 'failed', 'needs_review', 'ebook', 'other_title'
        )
    ),
    memorize_checked_at TEXT,
    -- Failed Merkliste attempts in a row: retried with growing pauses, warned once.
    memorize_failures INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (reado_isbn, isbn),
    FOREIGN KEY (reado_isbn) REFERENCES reado_books(isbn13) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS merkliste_removals (
    isbn13 TEXT PRIMARY KEY,
    catalog_title TEXT,
    status TEXT NOT NULL CHECK (
        status IN ('removed', 'not_on_merkliste', 'not_in_catalog', 'failed')
    ),
    checked_at TEXT NOT NULL,
    FOREIGN KEY (isbn13) REFERENCES reado_books(isbn13) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS openlibrary_edition_syncs (
    work_key TEXT PRIMARY KEY,
    synced_at TEXT NOT NULL,
    FOREIGN KEY (work_key) REFERENCES openlibrary_works(work_key) ON DELETE CASCADE
);

-- One row per daily `sync`; finished_at stays empty when the run crashed.
CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    warnings TEXT NOT NULL DEFAULT ''
);

-- books: overview_book_key of each book in the last sent overview, one per line
-- (NULL for overviews sent before the "neu" marker existed).
CREATE TABLE IF NOT EXISTS telegram_overviews (
    chat_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    books TEXT
);

-- Last weekly report sent to the chat: its ISO week ("2026-W49") and local send time.
CREATE TABLE IF NOT EXISTS weekly_reports (
    chat_id TEXT PRIMARY KEY,
    week TEXT NOT NULL,
    sent_at TEXT NOT NULL
);
"""


# Set by `use_database()`, e.g. for the demo mode, which must not touch the real database.
_database_path: Path | None = None


@contextmanager
def use_database(path: Path) -> Iterator[None]:
    """Let `open_database()` use `path` instead of the default database."""
    global _database_path
    previous, _database_path = _database_path, path
    try:
        yield
    finally:
        _database_path = previous


def get_connection(path: Path | None = None) -> sqlite3.Connection:
    path = path or _database_path or DEFAULT_DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def open_database() -> Iterator[sqlite3.Connection]:
    """Connection to the up-to-date database, closed afterwards."""
    connection = get_connection()
    try:
        initialize_database(connection)
        yield connection
    finally:
        connection.close()


def initialize_database(connection: sqlite3.Connection) -> None:
    with connection:
        connection.executescript(SCHEMA_SQL)
        _migrate_reado_list_memberships(connection)
        _migrate_library_matches_statuses(connection)
        _seed_catalog_editions(connection)
        _migrate_telegram_overview_books(connection)
        _migrate_dnb_search_version(connection)
        _migrate_memorize_failures(connection)


def _get_table_columns(connection: sqlite3.Connection, table_name: str) -> set[str]:
    return {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table_name})")}


def _migrate_library_matches_statuses(connection: sqlite3.Connection) -> None:
    """Recreate the tables with a memorize_status CHECK constraint that predates
    the newest status ('other_title')."""
    for table in ("library_matches", "catalog_editions"):
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
        if row is None or "'other_title'" in str(row[0]):
            continue
        connection.execute(f"ALTER TABLE {table} RENAME TO {table}_old")
        connection.executescript(SCHEMA_SQL)
        columns = ", ".join(
            column
            for column in _get_table_columns(connection, table)
            if column in _get_table_columns(connection, f"{table}_old")
        )
        connection.execute(f"INSERT INTO {table} ({columns}) SELECT {columns} FROM {table}_old")
        connection.execute(f"DROP TABLE {table}_old")


def _migrate_telegram_overview_books(connection: sqlite3.Connection) -> None:
    if "books" not in _get_table_columns(connection, "telegram_overviews"):
        connection.execute("ALTER TABLE telegram_overviews ADD COLUMN books TEXT")


def _migrate_dnb_search_version(connection: sqlite3.Connection) -> None:
    if "search_version" not in _get_table_columns(connection, "dnb_lookups"):
        connection.execute(
            "ALTER TABLE dnb_lookups ADD COLUMN search_version INTEGER NOT NULL DEFAULT 1"
        )


def _migrate_memorize_failures(connection: sqlite3.Connection) -> None:
    """Editions that already failed before the counter existed were warned about
    already, so they count as failed once (the next failure warns no more)."""
    if "memorize_failures" in _get_table_columns(connection, "catalog_editions"):
        return
    connection.execute(
        "ALTER TABLE catalog_editions ADD COLUMN memorize_failures INTEGER NOT NULL DEFAULT 0"
    )
    connection.execute(
        "UPDATE catalog_editions SET memorize_failures = 1 WHERE memorize_status = 'failed'"
    )


def _seed_catalog_editions(connection: sqlite3.Connection) -> None:
    """Every first match is also an edition (covers databases from before catalog_editions)."""
    connection.execute(
        """
        INSERT OR IGNORE INTO catalog_editions (
            reado_isbn, isbn, source, found_at, catalog_title, memorize_status, memorize_checked_at
        )
        SELECT reado_isbn, matched_isbn, source, matched_at, catalog_title,
               memorize_status, memorize_checked_at
        FROM library_matches
        """
    )


def _migrate_reado_list_memberships(connection: sqlite3.Connection) -> None:
    if "on_wishlist" not in _get_table_columns(connection, "reado_books"):
        return

    connection.execute(
        """
        INSERT OR REPLACE INTO reado_list_memberships (
            isbn13, list_type, first_seen_at, last_seen_at, is_active
        )
        SELECT isbn13, 'wishlist', first_seen_at, last_seen_at, on_wishlist
        FROM reado_books
        """
    )
    connection.execute("DROP INDEX IF EXISTS idx_reado_books_on_wishlist")
    connection.execute("ALTER TABLE reado_books DROP COLUMN on_wishlist")
