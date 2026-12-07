from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta

from library_tracker.config import ACTIVE_WISHLIST_ISBNS_SQL, WISHLIST_TYPES_SQL
from library_tracker.models import LibraryIsbnCandidateSource
from library_tracker.titles import book_key_text


def get_recent_misses(connection: sqlite3.Connection, since: str) -> set[str]:
    """ISBNs searched without a hit at or after `since` (skipped until then)."""
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT isbn FROM catalog_searches WHERE hit_url IS NULL AND searched_at >= ?",
            (since,),
        )
    }


def get_searched_isbns(connection: sqlite3.Connection) -> set[str]:
    return {str(row[0]) for row in connection.execute("SELECT isbn FROM catalog_searches")}


def save_catalog_search(
    connection: sqlite3.Connection,
    isbn: str,
    hit_url: str | None,
    searched_at: str,
) -> None:
    with connection:
        connection.execute(
            """
            INSERT INTO catalog_searches (isbn, hit_url, searched_at) VALUES (?, ?, ?)
            ON CONFLICT(isbn) DO UPDATE SET
                hit_url = excluded.hit_url,
                searched_at = excluded.searched_at
            """,
            (isbn, hit_url, searched_at),
        )


def save_library_match(
    connection: sqlite3.Connection,
    reado_isbn: str,
    matched_isbn: str,
    source: LibraryIsbnCandidateSource,
    matched_at: str,
) -> None:
    with connection:
        connection.execute(
            """
            INSERT INTO library_matches (reado_isbn, matched_isbn, source, matched_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(reado_isbn) DO UPDATE SET
                matched_isbn = excluded.matched_isbn,
                source = excluded.source,
                matched_at = excluded.matched_at,
                memorize_status = NULL,
                memorize_checked_at = NULL
            """,
            (reado_isbn, matched_isbn, source, matched_at),
        )


def save_memorize_result(
    connection: sqlite3.Connection,
    reado_isbn: str,
    status: str,
    catalog_title: str | None,
    checked_at: str,
) -> None:
    with connection:
        connection.execute(
            """
            UPDATE library_matches
            SET memorize_status = ?, catalog_title = COALESCE(?, catalog_title),
                memorize_checked_at = ?
            WHERE reado_isbn = ?
            """,
            (status, catalog_title, checked_at, reado_isbn),
        )


def get_match_states(connection: sqlite3.Connection) -> dict[str, tuple[str, str, str | None]]:
    """reado_isbn -> (matched_isbn, source, memorize_status)."""
    return {
        str(reado_isbn): (str(matched_isbn), str(source), None if status is None else str(status))
        for reado_isbn, matched_isbn, source, status in connection.execute(
            "SELECT reado_isbn, matched_isbn, source, memorize_status FROM library_matches"
        )
    }


def get_wishlist_catalog_titles(connection: sqlite3.Connection, list_type: str) -> list[str]:
    """Catalog titles of all found editions of the books active on the given wishlist."""
    return [
        str(row[0])
        for row in connection.execute(
            """
            SELECT lm.catalog_title
            FROM library_matches AS lm
            JOIN reado_list_memberships AS rlm
              ON rlm.isbn13 = lm.reado_isbn AND rlm.list_type = ? AND rlm.is_active = 1
            WHERE lm.catalog_title IS NOT NULL
            UNION
            SELECT ce.catalog_title
            FROM catalog_editions AS ce
            JOIN reado_list_memberships AS rlm
              ON rlm.isbn13 = ce.reado_isbn AND rlm.list_type = ? AND rlm.is_active = 1
            WHERE ce.catalog_title IS NOT NULL
            ORDER BY 1
            """,
            (list_type, list_type),
        )
    ]


def get_wishlist_isbns_for_search(connection: sqlite3.Connection) -> list[tuple[str, bool]]:
    """(isbn13, already matched) of active wishlist books, books without a match first."""
    return [
        (str(isbn13), bool(matched))
        for isbn13, matched in connection.execute(
            f"""
            SELECT DISTINCT rlm.isbn13, lm.reado_isbn IS NOT NULL AS matched
            FROM reado_list_memberships AS rlm
            LEFT JOIN library_matches AS lm ON lm.reado_isbn = rlm.isbn13
            WHERE rlm.list_type IN {WISHLIST_TYPES_SQL} AND rlm.is_active = 1
            ORDER BY matched, rlm.isbn13
            """
        )
    ]


def get_catalog_hits(connection: sqlite3.Connection) -> set[str]:
    """ISBNs that were found in the catalog (searched again only via their edition)."""
    return {
        str(row[0])
        for row in connection.execute("SELECT isbn FROM catalog_searches WHERE hit_url IS NOT NULL")
    }


def get_edition_isbns(connection: sqlite3.Connection, reado_isbn: str) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT isbn FROM catalog_editions WHERE reado_isbn = ?", (reado_isbn,)
        )
    }


def save_catalog_edition(
    connection: sqlite3.Connection,
    reado_isbn: str,
    isbn: str,
    source: LibraryIsbnCandidateSource,
    found_at: str,
) -> None:
    with connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO catalog_editions (reado_isbn, isbn, source, found_at)
            VALUES (?, ?, ?, ?)
            """,
            (reado_isbn, isbn, source, found_at),
        )


# A failed Merkliste attempt is retried after 1, 2, 4, 8, 16 and then every 30 days.
MAX_RETRY_DAYS = 30
# Runs start at slightly different times; a retry due "tomorrow" must not slip a day.
RETRY_SLACK = timedelta(hours=3)


def retry_delay(failures: int) -> timedelta:
    """Pause before the next attempt after `failures` failed attempts in a row."""
    return timedelta(days=min(2 ** max(failures - 1, 0), MAX_RETRY_DAYS))


def retry_due(failures: int, checked_at: str | None, now: datetime) -> bool:
    if checked_at is None:
        return True
    try:
        last = datetime.fromisoformat(checked_at)
    except ValueError:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    return now >= last + retry_delay(failures) - RETRY_SLACK


def get_editions_to_memorize(
    connection: sqlite3.Connection, now: datetime | None = None
) -> list[tuple[str, str]]:
    """(reado_isbn, edition isbn) of active wishlist editions not yet on the Merkliste.

    English editions only count when no other edition of the book is in the catalog.
    E-book-only editions do not count as such an edition: they are never put on the
    Merkliste, so they must not keep an English print edition off it.
    Failed editions are only retried once their pause is over (see `retry_delay`).
    """
    now = now or datetime.now(UTC)
    return [
        (str(reado_isbn), str(isbn))
        for reado_isbn, isbn, status, failures, checked_at in connection.execute(
            f"""
            SELECT ce.reado_isbn, ce.isbn, ce.memorize_status, ce.memorize_failures,
                   ce.memorize_checked_at
            FROM catalog_editions AS ce
            WHERE ce.reado_isbn IN ({ACTIVE_WISHLIST_ISBNS_SQL})
              AND (ce.memorize_status IS NULL OR ce.memorize_status = 'failed')
              AND NOT (
                  ce.source = 'openlibrary_english'
                  AND EXISTS (
                      SELECT 1 FROM catalog_editions AS other
                      WHERE other.reado_isbn = ce.reado_isbn
                        AND other.source != 'openlibrary_english'
                        AND (other.memorize_status IS NULL OR other.memorize_status != 'ebook')
                  )
              )
            ORDER BY ce.reado_isbn,
                CASE ce.source
                    WHEN 'reado' THEN 0
                    WHEN 'openlibrary_confirmed' THEN 1
                    WHEN 'dnb' THEN 2
                    WHEN 'openlibrary_unknown' THEN 3
                    ELSE 4
                END,
                ce.isbn
            """
        )
        if status != "failed" or retry_due(int(failures or 0), checked_at, now)
    ]


def forget_editions_missing_from_merkliste(
    connection: sqlite3.Connection, media_numbers_on_merkliste: set[str]
) -> list[str]:
    """Editions of active wishlist books that were put on the Merkliste (or found there)
    but whose catalog record is no longer on it lose that status, so they are added again.

    Only editions with stored copy numbers are checked: without them it is unclear
    which Merkliste entry belongs to the edition. Returns the catalog titles reset."""
    rows = connection.execute(
        f"""
        SELECT reado_isbn, isbn, catalog_title, media_numbers FROM catalog_editions
        WHERE reado_isbn IN ({ACTIVE_WISHLIST_ISBNS_SQL})
          AND memorize_status IN ('added', 'already_listed')
          AND media_numbers IS NOT NULL AND media_numbers != ''
        """
    ).fetchall()
    missing = [
        (str(reado_isbn), str(isbn), str(title or isbn))
        for reado_isbn, isbn, title, numbers in rows
        if media_numbers_on_merkliste.isdisjoint(str(numbers).split())
    ]
    with connection:
        connection.executemany(
            """
            UPDATE catalog_editions SET memorize_status = NULL, memorize_checked_at = NULL
            WHERE reado_isbn = ? AND isbn = ?
            """,
            [(reado_isbn, isbn) for reado_isbn, isbn, _ in missing],
        )
    return [title for _, _, title in missing]


def save_edition_memorize_result(
    connection: sqlite3.Connection,
    reado_isbn: str,
    isbn: str,
    status: str,
    catalog_title: str | None,
    media_numbers: list[str],
    checked_at: str,
) -> int:
    """Store the result of a Merkliste attempt. Returns the failed attempts in a row
    (0 unless `status` is 'failed')."""
    with connection:
        connection.execute(
            """
            UPDATE catalog_editions
            SET memorize_status = ?, catalog_title = COALESCE(?, catalog_title),
                media_numbers = COALESCE(?, media_numbers), memorize_checked_at = ?,
                memorize_failures = CASE WHEN ? = 'failed' THEN memorize_failures + 1 ELSE 0 END
            WHERE reado_isbn = ? AND isbn = ?
            """,
            (
                status,
                catalog_title,
                " ".join(media_numbers) or None,
                checked_at,
                status,
                reado_isbn,
                isbn,
            ),
        )
        row = connection.execute(
            "SELECT memorize_failures FROM catalog_editions WHERE reado_isbn = ? AND isbn = ?",
            (reado_isbn, isbn),
        ).fetchone()
        # Keep the first match's status in sync for the match report.
        connection.execute(
            """
            UPDATE library_matches
            SET memorize_status = ?, catalog_title = COALESCE(?, catalog_title),
                memorize_checked_at = ?
            WHERE reado_isbn = ? AND matched_isbn = ?
            """,
            (status, catalog_title, checked_at, reado_isbn, isbn),
        )
    return int(row[0]) if row else 0


def get_active_wishlist_lists(connection: sqlite3.Connection) -> dict[str, frozenset[str]]:
    """isbn13 -> wishlists (`wishlist`, `second_wishlist`) the book is on now."""
    lists: dict[str, set[str]] = {}
    for isbn13, list_type in connection.execute(
        f"""
        SELECT isbn13, list_type FROM reado_list_memberships
        WHERE list_type IN {WISHLIST_TYPES_SQL} AND is_active = 1
        """
    ):
        lists.setdefault(str(isbn13), set()).add(str(list_type))
    return {isbn13: frozenset(types) for isbn13, types in lists.items()}


def get_edition_statuses(connection: sqlite3.Connection) -> dict[str, list[str | None]]:
    """reado_isbn -> Merkliste status of every catalog edition found for the book
    (None = not tried yet), including the first match of older databases."""
    statuses: dict[str, list[str | None]] = {}
    for reado_isbn, status in connection.execute(
        """
        SELECT reado_isbn, memorize_status FROM catalog_editions
        UNION ALL
        SELECT lm.reado_isbn, lm.memorize_status FROM library_matches AS lm
        WHERE NOT EXISTS (
            SELECT 1 FROM catalog_editions AS ce
            WHERE ce.reado_isbn = lm.reado_isbn AND ce.isbn = lm.matched_isbn
        )
        """
    ):
        statuses.setdefault(str(reado_isbn), []).append(None if status is None else str(status))
    return statuses


def get_wishlist_owners(connection: sqlite3.Connection) -> dict[str, frozenset[str]]:
    """Wishlists (`wishlist`, `second_wishlist`) behind each catalog title, keyed by
    `book_key_text`. Wishlists that have the book now count; for a book that is on
    no wishlist any more (e.g. removed from the Merkliste), the ones it was on."""
    memberships: dict[str, tuple[set[str], set[str]]] = {}
    for isbn13, list_type, is_active in connection.execute(
        f"""
        SELECT isbn13, list_type, is_active FROM reado_list_memberships
        WHERE list_type IN {WISHLIST_TYPES_SQL}
        """
    ):
        active, ever = memberships.setdefault(str(isbn13), (set(), set()))
        ever.add(str(list_type))
        if is_active:
            active.add(str(list_type))

    owners: dict[str, set[str]] = {}
    for title, isbn13 in connection.execute(
        """
        SELECT catalog_title, reado_isbn FROM library_matches WHERE catalog_title IS NOT NULL
        UNION
        SELECT catalog_title, reado_isbn FROM catalog_editions WHERE catalog_title IS NOT NULL
        """
    ):
        active, ever = memberships.get(str(isbn13), (set(), set()))
        owners.setdefault(book_key_text(str(title)), set()).update(active or ever)
    return {key: frozenset(lists) for key, lists in owners.items() if lists}


def _slug_words(reado_url: str | None, authors: list[str]) -> str | None:
    """Words of the READO URL slug ('/book/westwell-adam-valerie-lena-kiefer/...')
    without the author names."""
    match = re.search(r"/book/([^/]+)/", reado_url or "")
    if not match:
        return None
    author_words = {word for author in authors for word in re.findall(r"\w+", author.casefold())}
    words = [word for word in match.group(1).split("-") if word and word not in author_words]
    return " ".join(words) or None


def get_book_titles(connection: sqlite3.Connection) -> dict[str, tuple[list[str], bool]]:
    """reado_isbn -> (known titles of the book, Open Library work linked by title)
    for every book with catalog editions.

    DNB editions are always found by title and author, Open Library editions only when
    the work was linked by title (`openlibrary_title`). Such searches also find other
    books of the same series ("Westwell - hot & cold" for "Westwell - Adam & Valerie"),
    so their catalog titles are compared with these titles (see `subtitle_conflict`)."""
    books: dict[str, tuple[list[str], bool]] = {}
    for (
        isbn13,
        reado_url,
        ol_source,
        ol_title,
        gb_title,
        dnb_title,
        authors_json,
    ) in connection.execute(
        """
            SELECT rb.isbn13, rb.reado_url, br.source, ow.title, gbv.title, dl.title,
                   COALESCE(dl.authors_json, gbv.authors_json)
            FROM reado_books AS rb
            LEFT JOIN bibliographic_resolutions AS br ON br.isbn13 = rb.isbn13
            LEFT JOIN openlibrary_works AS ow ON ow.work_key = br.work_key
            LEFT JOIN google_books_resolutions AS gbr ON gbr.isbn13 = rb.isbn13
            LEFT JOIN google_books_volumes AS gbv ON gbv.volume_id = gbr.volume_id
            LEFT JOIN dnb_lookups AS dl ON dl.isbn13 = rb.isbn13
            WHERE rb.isbn13 IN (SELECT reado_isbn FROM catalog_editions)
            """
    ):
        try:
            authors = [str(author) for author in json.loads(authors_json or "[]")]
        except (TypeError, ValueError):
            authors = []
        titles = [str(title) for title in (ol_title, gb_title, dnb_title) if title]
        if slug := _slug_words(reado_url, authors):
            titles.append(slug)
        books[str(isbn13)] = (titles, ol_source == "openlibrary_title")
    return books


def get_edition_sources(connection: sqlite3.Connection) -> dict[tuple[str, str], str]:
    """(reado_isbn, edition isbn) -> where the edition's ISBN came from."""
    return {
        (str(reado_isbn), str(isbn)): str(source)
        for reado_isbn, isbn, source in connection.execute(
            "SELECT reado_isbn, isbn, source FROM catalog_editions"
        )
    }


def get_titled_editions(
    connection: sqlite3.Connection,
) -> list[tuple[str, str, str, str, list[str], str | None]]:
    """(reado_isbn, isbn, source, catalog title, copy numbers, Merkliste status) of every
    catalog edition with a known catalog title that is not rejected yet."""
    return [
        (
            str(reado_isbn),
            str(isbn),
            str(source),
            str(title),
            str(numbers or "").split(),
            None if status is None else str(status),
        )
        for reado_isbn, isbn, source, title, numbers, status in connection.execute(
            """
            SELECT reado_isbn, isbn, source, catalog_title, media_numbers, memorize_status
            FROM catalog_editions
            WHERE catalog_title IS NOT NULL
              AND (memorize_status IS NULL OR memorize_status != 'other_title')
            """
        )
    ]
