from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from library_tracker.logging_config import get_logger

DEFAULT_DB_PATH = Path("data/library_tracker.db")

_logger = get_logger("database")

# The current schema: a new database is created from it directly. When a table or
# column changes, change it here AND append a migration to MIGRATIONS (below) that
# brings an existing database to the same state.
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

-- READO answered with a bot check: one row while the block lasts. failures counts
-- blocked attempts in a row, last_attempt_at is the last of them (UTC, ISO).
CREATE TABLE IF NOT EXISTS reado_blocks (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    blocked_since TEXT NOT NULL,
    failures INTEGER NOT NULL,
    last_attempt_at TEXT NOT NULL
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


class DatabaseVersionError(RuntimeError):
    """The database was written by a newer library-tracker than the installed one."""


def get_schema_version(connection: sqlite3.Connection) -> int:
    """Schema version stored in the database file (`PRAGMA user_version`, 0 = unversioned)."""
    return int(connection.execute("PRAGMA user_version").fetchone()[0])


def initialize_database(connection: sqlite3.Connection) -> None:
    """Create a new database at the current schema version, or migrate an existing one.

    Each pending migration runs in its own transaction together with the new version
    number, so a failing migration leaves the database at the last good version and
    the next run retries it. Before the first pending migration a file database is
    copied to `<name>.backup-v<old version>`."""
    version = get_schema_version(connection)
    if version > SCHEMA_VERSION:
        raise DatabaseVersionError(
            f"Database schema version {version} is newer than this library-tracker "
            f"(knows up to {SCHEMA_VERSION}); please update library-tracker."
        )
    is_new = not _has_tables(connection)
    with connection:
        connection.executescript(SCHEMA_SQL)
    if is_new:
        _set_schema_version(connection, SCHEMA_VERSION)
    else:
        _run_migrations(connection, version)
    with connection:
        # Not a migration but a consistency rule kept on every start: each first
        # match is also a catalog edition.
        _seed_catalog_editions(connection)


def _run_migrations(connection: sqlite3.Connection, version: int) -> None:
    if version < SCHEMA_VERSION:
        _backup(connection, version)
    for number in range(version + 1, SCHEMA_VERSION + 1):
        description, migrate = MIGRATIONS[number - 1]
        _logger.info(
            "Datenbank-Migration %d/%d: %s",
            number,
            SCHEMA_VERSION,
            description,
            extra={"schema_version": number},
        )
        connection.execute("BEGIN")
        try:
            migrate(connection)
            connection.execute(f"PRAGMA user_version = {number}")
            connection.commit()
        except BaseException:
            connection.rollback()
            _logger.exception("Datenbank-Migration %d fehlgeschlagen", number)
            raise


def _has_tables(connection: sqlite3.Connection) -> bool:
    return (
        connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' LIMIT 1").fetchone()
        is not None
    )


def _set_schema_version(connection: sqlite3.Connection, version: int) -> None:
    # PRAGMA does not accept parameters; version is always an int.
    connection.execute(f"PRAGMA user_version = {int(version)}")
    connection.commit()


def _backup(connection: sqlite3.Connection, version: int) -> None:
    """Copy a file database before migrating it (in-memory databases are skipped)."""
    row = connection.execute("PRAGMA database_list").fetchone()
    if not row or not row[2]:
        return
    target = Path(f"{row[2]}.backup-v{version}")
    if target.exists():
        return
    with sqlite3.connect(target) as backup:
        connection.backup(backup)
    backup.close()
    _logger.info("Datenbank vor der Migration gesichert: %s", target.name)


def _table_sql(table: str) -> str:
    """The CREATE TABLE statement of `table` from SCHEMA_SQL."""
    marker = f"CREATE TABLE IF NOT EXISTS {table} ("
    for statement in SCHEMA_SQL.split(";"):
        if marker in statement:
            return statement
    raise KeyError(table)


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
        connection.execute(_table_sql(table))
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


def _migrate_before_versioning(connection: sqlite3.Connection) -> None:
    """Version 1: the checks that ran on every start before schema versions existed.

    Each of them only changes a database that still has the old shape, so this is
    safe for every database created before versioning, whatever its age."""
    _migrate_reado_list_memberships(connection)
    _migrate_library_matches_statuses(connection)
    _migrate_telegram_overview_books(connection)
    _migrate_dnb_search_version(connection)


def _migrate_memorize_failures(connection: sqlite3.Connection) -> None:
    """Version 2: count failed Merkliste attempts per edition.

    Editions that already failed were warned about before, so they count as failed
    once and the next failure warns no more. (The column can already exist when
    migration 1 rebuilt the table from the current schema; nothing wrote it before.)"""
    if "memorize_failures" not in _get_table_columns(connection, "catalog_editions"):
        connection.execute(
            "ALTER TABLE catalog_editions ADD COLUMN memorize_failures INTEGER NOT NULL DEFAULT 0"
        )
    connection.execute(
        "UPDATE catalog_editions SET memorize_failures = 1"
        " WHERE memorize_status = 'failed' AND memorize_failures = 0"
    )


# Append only: never change, reorder or remove a released migration. Migration N
# brings a database from version N-1 to N; SCHEMA_VERSION is the newest one.
def _migrate_reado_blocks(connection: sqlite3.Connection) -> None:
    """Version 3: remember a READO bot check, so READO is asked again only after a pause."""
    connection.execute(_table_sql("reado_blocks"))


MIGRATIONS: tuple[tuple[str, Callable[[sqlite3.Connection], None]], ...] = (
    ("Schema-Anpassungen aus der Zeit vor den Versionsnummern", _migrate_before_versioning),
    (
        "Fehlversuche je Ausgabe zählen (catalog_editions.memorize_failures)",
        _migrate_memorize_failures,
    ),
    ("READO-Sperre mit Pausen merken (reado_blocks)", _migrate_reado_blocks),
)
SCHEMA_VERSION = len(MIGRATIONS)
