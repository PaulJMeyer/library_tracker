from __future__ import annotations

import sqlite3

from library_tracker.config import (
    ACTIVE_WISHLIST_ISBNS_SQL,
    FINISHED_LIST_TYPES,
    WISHLIST_TYPES_SQL,
)


def forget_removals_of_wishlist_books(connection: sqlite3.Connection) -> None:
    """A book that is back on a wishlist is put on the Merkliste again and may be
    removed again once it is finished.

    Its editions lose their 'added'/'already_listed' status, otherwise the Merkliste
    step would skip them although the cleanup took them off the Merkliste."""
    back_on_wishlist = f"""
        SELECT mr.isbn13 FROM merkliste_removals AS mr
        WHERE mr.isbn13 IN ({ACTIVE_WISHLIST_ISBNS_SQL})
    """
    with connection:
        for table in ("catalog_editions", "library_matches"):
            connection.execute(
                f"""
                UPDATE {table} SET memorize_status = NULL, memorize_checked_at = NULL
                WHERE memorize_status IN ('added', 'already_listed')
                  AND reado_isbn IN ({back_on_wishlist})
                """
            )
        connection.execute(f"DELETE FROM merkliste_removals WHERE isbn13 IN ({back_on_wishlist})")


def get_wishlist_merkliste_keys(connection: sqlite3.Connection) -> tuple[set[str], set[str]]:
    """(catalog titles, copy numbers) of every found edition of the books on a wishlist,
    except other books of the same series (status 'other_title').

    Merkliste entries with one of them are kept by the cleanup, even when a finished
    book (for example another edition of the same work) has the same title or record."""
    titles: set[str] = set()
    media_numbers: set[str] = set()
    for title, numbers in connection.execute(
        f"""
        SELECT ce.catalog_title, ce.media_numbers FROM catalog_editions AS ce
        WHERE ce.reado_isbn IN ({ACTIVE_WISHLIST_ISBNS_SQL})
          AND (ce.memorize_status IS NULL OR ce.memorize_status != 'other_title')
        UNION ALL
        SELECT lm.catalog_title, NULL FROM library_matches AS lm
        WHERE lm.reado_isbn IN ({ACTIVE_WISHLIST_ISBNS_SQL})
          AND (lm.memorize_status IS NULL OR lm.memorize_status != 'other_title')
        """
    ):
        if title is not None:
            titles.add(str(title))
        media_numbers.update(str(numbers or "").split())
    return titles, media_numbers


def get_finished_books_to_check(
    connection: sqlite3.Connection,
) -> list[tuple[str, list[str], set[str]]]:
    """(isbn13, stored catalog titles, stored copy numbers) of books on a finished READO
    list or removed from one of the wishlists (and not on any wishlist now) that were
    not checked against the Merkliste yet.
    Titles and copy numbers cover every edition that was found in the catalog."""
    placeholders = ", ".join("?" for _ in FINISHED_LIST_TYPES)
    isbns = [
        str(row[0])
        for row in connection.execute(
            f"""
            SELECT DISTINCT rlm.isbn13
            FROM reado_list_memberships AS rlm
            LEFT JOIN merkliste_removals AS mr ON mr.isbn13 = rlm.isbn13
            WHERE (
                (rlm.list_type IN ({placeholders}) AND rlm.is_active = 1)
                -- A book that left a wishlist without moving to another list (deleted
                -- from it in READO) is no longer wanted either. Skipped while that
                -- wishlist has no book at all: an emptied list rather means a load
                -- that went wrong, and must not wipe the Merkliste.
                OR (
                    rlm.list_type IN {WISHLIST_TYPES_SQL}
                    AND rlm.is_active = 0
                    AND EXISTS (
                        SELECT 1 FROM reado_list_memberships AS still
                        WHERE still.list_type = rlm.list_type AND still.is_active = 1
                    )
                )
              )
              AND (mr.isbn13 IS NULL OR mr.status = 'failed')
              AND rlm.isbn13 NOT IN ({ACTIVE_WISHLIST_ISBNS_SQL})
            ORDER BY rlm.isbn13
            """,
            FINISHED_LIST_TYPES,
        )
    ]
    books: list[tuple[str, list[str], set[str]]] = []
    for isbn13 in isbns:
        titles: list[str] = []
        media_numbers: set[str] = set()
        for title, numbers in connection.execute(
            """
            SELECT catalog_title, media_numbers FROM catalog_editions WHERE reado_isbn = ?
            UNION ALL
            SELECT catalog_title, NULL FROM library_matches WHERE reado_isbn = ?
            """,
            (isbn13, isbn13),
        ):
            if title is not None and str(title) not in titles:
                titles.append(str(title))
            media_numbers.update(str(numbers or "").split())
        books.append((isbn13, titles, media_numbers))
    return books


def save_removal_result(
    connection: sqlite3.Connection,
    isbn13: str,
    status: str,
    catalog_title: str | None,
    checked_at: str,
) -> None:
    with connection:
        connection.execute(
            """
            INSERT INTO merkliste_removals (isbn13, catalog_title, status, checked_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(isbn13) DO UPDATE SET
                catalog_title = excluded.catalog_title,
                status = excluded.status,
                checked_at = excluded.checked_at
            """,
            (isbn13, catalog_title, status, checked_at),
        )
