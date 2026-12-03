"""Queries for the weekly Telegram summary and the week of the last report sent."""

from __future__ import annotations

import datetime
import sqlite3

from library_tracker.config import WISHLIST_TYPES_SQL


def _titles(connection: sqlite3.Connection, sql: str, since: str) -> list[str]:
    return [str(row[0]) for row in connection.execute(sql, (since,)) if row[0]]


def get_added_titles_since(connection: sqlite3.Connection, since: str) -> list[str]:
    """Catalog titles the tracker put on the Merkliste since `since` (ISO timestamp)."""
    return _titles(
        connection,
        """
        SELECT catalog_title FROM catalog_editions
        WHERE memorize_status = 'added' AND memorize_checked_at >= ?
        ORDER BY memorize_checked_at
        """,
        since,
    )


def get_removed_titles_since(connection: sqlite3.Connection, since: str) -> list[str]:
    """Catalog titles removed from the Merkliste since `since`."""
    return _titles(
        connection,
        """
        SELECT catalog_title FROM merkliste_removals
        WHERE status = 'removed' AND checked_at >= ?
        ORDER BY checked_at
        """,
        since,
    )


def count_new_wishlist_books_since(connection: sqlite3.Connection, since: str) -> int:
    row = connection.execute(
        f"""
        SELECT COUNT(DISTINCT isbn13) FROM reado_list_memberships
        WHERE list_type IN {WISHLIST_TYPES_SQL} AND is_active = 1 AND first_seen_at >= ?
        """,
        (since,),
    ).fetchone()
    return int(row[0])


def count_sync_runs_since(connection: sqlite3.Connection, since: str) -> tuple[int, int]:
    """(runs, runs with warnings or without a finish) since `since`."""
    row = connection.execute(
        """
        SELECT COUNT(*),
               COALESCE(SUM(finished_at IS NULL OR warnings != ''), 0)
        FROM sync_runs WHERE started_at >= ?
        """,
        (since,),
    ).fetchone()
    return int(row[0]), int(row[1])


def get_last_report(connection: sqlite3.Connection, chat_id: str) -> tuple[str, str] | None:
    """(ISO week, sent_at) of the last weekly report sent to the chat."""
    row = connection.execute(
        "SELECT week, sent_at FROM weekly_reports WHERE chat_id = ?", (chat_id,)
    ).fetchone()
    return (str(row[0]), str(row[1])) if row else None


def save_report_week(
    connection: sqlite3.Connection, chat_id: str, week: str, sent_at: str | None = None
) -> None:
    sent_at = sent_at or datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    with connection:
        connection.execute(
            """
            INSERT INTO weekly_reports (chat_id, week, sent_at) VALUES (?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET week = excluded.week, sent_at = excluded.sent_at
            """,
            (chat_id, week, sent_at),
        )
