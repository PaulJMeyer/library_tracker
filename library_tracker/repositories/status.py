"""Run log of the daily sync and counts for the `status` command."""

from __future__ import annotations

import sqlite3

from library_tracker.config import ACTIVE_WISHLIST_ISBNS_SQL
from library_tracker.models import DatabaseStatus, SyncRun
from library_tracker.repositories.matching import get_wishlist_isbn_candidates


def start_sync_run(connection: sqlite3.Connection, started_at: str) -> int:
    with connection:
        cursor = connection.execute("INSERT INTO sync_runs (started_at) VALUES (?)", (started_at,))
    return int(cursor.lastrowid or 0)


def finish_sync_run(
    connection: sqlite3.Connection, run_id: int, finished_at: str, warnings: list[str]
) -> None:
    with connection:
        connection.execute(
            "UPDATE sync_runs SET finished_at = ?, warnings = ? WHERE id = ?",
            (finished_at, "\n".join(warnings), run_id),
        )


def get_last_sync_run(connection: sqlite3.Connection) -> SyncRun | None:
    row = connection.execute(
        "SELECT started_at, finished_at, warnings FROM sync_runs ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    return {
        "started_at": str(row[0]),
        "finished_at": None if row[1] is None else str(row[1]),
        "warnings": [line for line in str(row[2]).split("\n") if line],
    }


def _count(connection: sqlite3.Connection, sql: str) -> int:
    return int(connection.execute(sql).fetchone()[0])


def _latest(connection: sqlite3.Connection, sql: str) -> str | None:
    value = connection.execute(sql).fetchone()[0]
    return None if value is None else str(value)


def get_database_status(connection: sqlite3.Connection) -> DatabaseStatus:
    lists = {
        str(list_type): int(count)
        for list_type, count in connection.execute(
            """
            SELECT list_type, COUNT(*)
            FROM reado_list_memberships
            WHERE is_active = 1
            GROUP BY list_type
            ORDER BY list_type
            """
        )
    }
    wishlist_isbns = [
        str(row[0])
        for row in connection.execute(f"SELECT DISTINCT isbn13 FROM ({ACTIVE_WISHLIST_ISBNS_SQL})")
    ]
    searched = {str(row[0]) for row in connection.execute("SELECT isbn FROM catalog_searches")}
    open_by_book = [
        sum(
            candidate["isbn"] not in searched
            for candidate in get_wishlist_isbn_candidates(connection, isbn)
        )
        for isbn in wishlist_isbns
    ]
    return {
        "lists": lists,
        "wishlist_books": len(wishlist_isbns),
        "matched_books": _count(
            connection,
            f"SELECT COUNT(*) FROM library_matches WHERE reado_isbn IN ({ACTIVE_WISHLIST_ISBNS_SQL})",
        ),
        "catalog_editions": _count(
            connection,
            f"SELECT COUNT(*) FROM catalog_editions WHERE reado_isbn IN ({ACTIVE_WISHLIST_ISBNS_SQL})",
        ),
        "searched_isbns": len(searched),
        "catalog_hits": _count(
            connection, "SELECT COUNT(*) FROM catalog_searches WHERE hit_url IS NOT NULL"
        ),
        "open_isbns": sum(open_by_book),
        "books_with_open_isbns": sum(count > 0 for count in open_by_book),
        "merkliste_checked_at": _latest(
            connection, "SELECT MAX(checked_at) FROM availability_snapshots"
        ),
        "telegram_sent_at": _latest(connection, "SELECT MAX(sent_at) FROM telegram_overviews"),
        "last_run": get_last_sync_run(connection),
    }
