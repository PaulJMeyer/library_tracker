from __future__ import annotations

import datetime
import sqlite3
from collections.abc import Iterable
from typing import cast

from library_tracker.models import AvailabilitySnapshot, DailyCopyStatus, Item

SnapshotRow = tuple[str, str, str, str, str | None]


def persist_items(
    connection: sqlite3.Connection,
    items: Iterable[Item],
    *,
    checked_at: datetime.datetime | None = None,
) -> None:
    timestamp = checked_at or datetime.datetime.now(datetime.timezone.utc)
    if timestamp.tzinfo is None:
        raise ValueError("checked_at must be timezone-aware")
    checked_at_iso = timestamp.astimezone(datetime.timezone.utc).isoformat()

    with connection:
        for item in items:
            for copy in item["copies"]:
                connection.execute(
                    """
                    INSERT INTO copies (
                        media_number, title, signature, branch, is_central, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(media_number) DO UPDATE SET
                        title = excluded.title,
                        signature = excluded.signature,
                        branch = excluded.branch,
                        is_central = excluded.is_central,
                        last_seen_at = excluded.last_seen_at
                    """,
                    (
                        copy["media_number"],
                        item["title"],
                        copy["signature"],
                        copy["branch"],
                        int(copy["is_central"]),
                        checked_at_iso,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO availability_snapshots (
                        media_number, checked_at, status, status_text, due_date
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        copy["media_number"],
                        checked_at_iso,
                        copy["status"],
                        copy["status_text"],
                        copy["due_date"],
                    ),
                )


def _snapshot(row: SnapshotRow) -> AvailabilitySnapshot:
    return {
        "media_number": row[0],
        "checked_at": row[1],
        "status": row[2],
        "status_text": row[3],
        "due_date": row[4],
    }


def get_copy_history(connection: sqlite3.Connection, media_number: str) -> list[AvailabilitySnapshot]:
    rows = connection.execute(
        """
        SELECT media_number, checked_at, status, status_text, due_date
        FROM availability_snapshots
        WHERE media_number = ?
        ORDER BY checked_at ASC, id ASC
        """,
        (media_number,),
    ).fetchall()
    return [_snapshot(cast(SnapshotRow, row)) for row in rows]


def get_latest_snapshot(
    connection: sqlite3.Connection,
    media_number: str,
) -> AvailabilitySnapshot | None:
    row = connection.execute(
        """
        SELECT media_number, checked_at, status, status_text, due_date
        FROM availability_snapshots
        WHERE media_number = ?
        ORDER BY checked_at DESC, id DESC
        LIMIT 1
        """,
        (media_number,),
    ).fetchone()
    return _snapshot(cast(SnapshotRow, row)) if row is not None else None


def get_daily_copy_statuses(connection: sqlite3.Connection) -> list[DailyCopyStatus]:
    """The last snapshot per copy and day (UTC), so extra manual runs on one day
    do not weigh more than the daily run."""
    rows = connection.execute(
        """
        SELECT copies.title, ranked.media_number, copies.branch, ranked.day, ranked.status
        FROM (
            SELECT
                media_number,
                substr(checked_at, 1, 10) AS day,
                status,
                ROW_NUMBER() OVER (
                    PARTITION BY media_number, substr(checked_at, 1, 10)
                    ORDER BY checked_at DESC, id DESC
                ) AS position
            FROM availability_snapshots
        ) AS ranked
        JOIN copies ON copies.media_number = ranked.media_number
        WHERE ranked.position = 1
        ORDER BY copies.title, ranked.day, ranked.media_number
        """
    ).fetchall()
    return [
        {
            "title": str(row[0]),
            "media_number": str(row[1]),
            "branch": str(row[2]),
            "day": str(row[3]),
            "status": str(row[4]),
        }
        for row in rows
    ]
