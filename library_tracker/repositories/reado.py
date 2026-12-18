from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import TypedDict

from library_tracker.models import ReadoListEntry, ReadoListSyncResult, ReadoListType


def sync_reado_list(
    connection: sqlite3.Connection,
    entries: list[ReadoListEntry],
    list_type: ReadoListType,
    checked_at: str,
) -> ReadoListSyncResult:
    existing_isbns = {str(row[0]) for row in connection.execute("SELECT isbn13 FROM reado_books")}
    active_isbns = {
        str(row[0])
        for row in connection.execute(
            """
            SELECT isbn13
            FROM reado_list_memberships
            WHERE list_type = ? AND is_active = 1
            """,
            (list_type,),
        )
    }
    current_isbns = {entry["isbn13"] for entry in entries}
    new_entries = [entry for entry in entries if entry["isbn13"] not in existing_isbns]

    with connection:
        connection.executemany(
            """
            INSERT INTO reado_books (isbn13, reado_url, first_seen_at, last_seen_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(isbn13) DO UPDATE SET
                -- Lists sent to the bot carry no READO link: keep the stored one.
                reado_url = CASE WHEN excluded.reado_url = '' THEN reado_books.reado_url
                                 ELSE excluded.reado_url END,
                last_seen_at = excluded.last_seen_at
            """,
            [(entry["isbn13"], entry["reado_url"], checked_at, checked_at) for entry in entries],
        )
        connection.execute(
            "UPDATE reado_list_memberships SET is_active = 0 WHERE list_type = ?",
            (list_type,),
        )
        connection.executemany(
            """
            INSERT INTO reado_list_memberships (
                isbn13, list_type, first_seen_at, last_seen_at, is_active
            ) VALUES (?, ?, ?, ?, 1)
            ON CONFLICT(isbn13, list_type) DO UPDATE SET
                last_seen_at = excluded.last_seen_at,
                is_active = 1
            """,
            [(entry["isbn13"], list_type, checked_at, checked_at) for entry in entries],
        )

    return {
        "new_entries": new_entries,
        "removed_isbns": sorted(active_isbns - current_isbns),
    }


def last_reado_read(connection: sqlite3.Connection) -> datetime | None:
    """When a READO wishlist was last read successfully (None before the first read)."""
    row = connection.execute(
        "SELECT MAX(last_seen_at) FROM reado_list_memberships WHERE list_type = 'wishlist'"
    ).fetchone()
    if not row or not row[0]:
        return None
    try:
        return datetime.fromisoformat(row[0])
    except ValueError:
        return None


# After a READO bot check READO is asked again after 1, 2, 4 and then every 7 days.
MAX_BLOCK_PAUSE_DAYS = 7
# Runs start at slightly different times; a retry due "tomorrow" must not slip a day.
BLOCK_PAUSE_SLACK = timedelta(hours=3)


class ReadoBlock(TypedDict):
    blocked_since: datetime
    failures: int
    last_attempt_at: datetime


def block_pause(failures: int) -> timedelta:
    """Pause before the next READO attempt after `failures` blocked attempts in a row."""
    return timedelta(days=min(2 ** max(failures - 1, 0), MAX_BLOCK_PAUSE_DAYS))


def next_reado_attempt(block: ReadoBlock) -> datetime:
    return block["last_attempt_at"] + block_pause(block["failures"])


def reado_attempt_due(block: ReadoBlock | None, now: datetime) -> bool:
    return block is None or now >= next_reado_attempt(block) - BLOCK_PAUSE_SLACK


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def get_reado_block(connection: sqlite3.Connection) -> ReadoBlock | None:
    row = connection.execute(
        "SELECT blocked_since, failures, last_attempt_at FROM reado_blocks WHERE id = 1"
    ).fetchone()
    if row is None:
        return None
    try:
        return {
            "blocked_since": _utc(row[0]),
            "failures": int(row[1]),
            "last_attempt_at": _utc(row[2]),
        }
    except ValueError:
        return None


def record_reado_block(connection: sqlite3.Connection, now: datetime) -> ReadoBlock:
    """Count one more blocked attempt (the first one starts the block)."""
    stamp = now.isoformat(timespec="seconds")
    with connection:
        connection.execute(
            """
            INSERT INTO reado_blocks (id, blocked_since, failures, last_attempt_at)
            VALUES (1, ?, 1, ?)
            ON CONFLICT(id) DO UPDATE SET
                failures = failures + 1,
                last_attempt_at = excluded.last_attempt_at
            """,
            (stamp, stamp),
        )
    block = get_reado_block(connection)
    assert block is not None
    return block


def clear_reado_block(connection: sqlite3.Connection) -> bool:
    """End a block after READO answered normally again; True if there was one."""
    with connection:
        return connection.execute("DELETE FROM reado_blocks").rowcount > 0


def has_active_list(connection: sqlite3.Connection, list_type: str) -> bool:
    """True when at least one book is on the list now."""
    return (
        connection.execute(
            "SELECT 1 FROM reado_list_memberships WHERE list_type = ? AND is_active = 1 LIMIT 1",
            (list_type,),
        ).fetchone()
        is not None
    )
