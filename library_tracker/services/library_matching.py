from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime, timedelta
from typing import cast

from library_tracker.clients.library import LibraryClient, LibraryClientError
from library_tracker.database import open_database
from library_tracker.models import (
    Copy,
    LibraryIsbnCandidate,
    LibraryIsbnCandidateSource,
    LibraryMatchAttempt,
    LibraryMatchResult,
    MatchReportRow,
    MerklisteEntry,
    MissingBookCategory,
    MissingBookRow,
)
from library_tracker.parsers.library import (
    is_ebook_only,
    parse_copies_html,
    parse_exemplar_tab_url,
    parse_page_count,
    parse_single_hit,
)
from library_tracker.progress import log
from library_tracker.repositories.library_matches import (
    forget_editions_missing_from_merkliste,
    get_active_wishlist_lists,
    get_book_titles,
    get_catalog_hits,
    get_edition_isbns,
    get_edition_sources,
    get_edition_statuses,
    get_editions_to_memorize,
    get_match_states,
    get_recent_misses,
    get_searched_isbns,
    get_titled_editions,
    get_wishlist_isbns_for_search,
    save_catalog_edition,
    save_catalog_search,
    save_edition_memorize_result,
    save_library_match,
)
from library_tracker.repositories.matching import (
    get_wishlist_isbn_candidates,
    get_wishlist_metadata_states,
)
from library_tracker.titles import merkliste_title_key, strip_sort_markers, subtitle_conflict

# Catalog searches per book and run.
PER_BOOK_SEARCH_LIMIT = 15
# ISBNs without a hit are searched again after this many days.
RECHECK_MISSES_AFTER_DAYS = 30
# Books that already have a catalog hit keep looking for further editions, but
# books without any hit get the catalog searches first.
EXTRA_EDITION_SEARCHES_PER_RUN = 150
# ISBN candidates per book for the single-book search (`library-match`).
MAX_GERMAN_CANDIDATES = 12
MAX_ENGLISH_CANDIDATES = 3
# A single volume of a multi-volume edition ("Faust ..., Band 3") is usually not the
# wanted book, so such hits are reported for manual review instead of being added.
VOLUME_PATTERN = re.compile(r"\b(?:band|bd|vol|volume|teilband)\.?\s*\d+\b", re.IGNORECASE)


def is_single_volume(title: str) -> bool:
    return VOLUME_PATTERN.search(title) is not None


# An alternative edition that is a graphic novel, comic or manga, or that has fewer
# pages than this, is an adaptation (e.g. a 47-page graphic novel of a classic
# novel), not the wishlist book.
ADAPTATION_PATTERN = re.compile(r"\b(?:graphic[\s-]*novel|comic|manga)s?\b", re.IGNORECASE)
MIN_EDITION_PAGES = 80


def is_adaptation(title: str, pages: int | None) -> bool:
    return ADAPTATION_PATTERN.search(title) is not None or (
        pages is not None and pages < MIN_EDITION_PAGES
    )


BookTitles = dict[str, tuple[list[str], bool]]


def is_other_book(
    books: BookTitles, reado_isbn: str, edition_isbn: str, source: str, catalog_title: str
) -> bool:
    """True when an alternative edition found by a title search is another book of the
    same series ("Westwell - hot & cold" for "Westwell - Adam & Valerie").

    Only editions from title searches are checked: DNB editions and Open Library
    editions of a work linked by title. Editions of a work found by ISBN may be
    translations with another subtitle and stay untouched."""
    if edition_isbn == reado_isbn or source == "reado":
        return False
    titles, work_linked_by_title = books.get(reado_isbn, ([], False))
    from_title_search = source == "dnb" or (
        source.startswith("openlibrary") and work_linked_by_title
    )
    return from_title_search and subtitle_conflict(titles, catalog_title)


def find_other_books(
    connection: sqlite3.Connection,
) -> list[tuple[str, str, str, list[str], str | None]]:
    """Stored editions that turn out to be another book of the series (see
    `is_other_book`): (reado_isbn, isbn, catalog title, copy numbers, status)."""
    books = get_book_titles(connection)
    return [
        (reado_isbn, isbn, title, media_numbers, status)
        for reado_isbn, isbn, source, title, media_numbers, status in get_titled_editions(
            connection
        )
        if is_other_book(books, reado_isbn, isbn, source, title)
    ]


def find_adaptations(
    connection: sqlite3.Connection, entries: list[MerklisteEntry]
) -> list[tuple[str, str, str, list[str], str | None]]:
    """Stored alternative editions whose Merkliste entry turns out to be a graphic
    novel, comic or manga or shorter than MIN_EDITION_PAGES pages (see `is_adaptation`):
    (reado_isbn, isbn, catalog title, copy numbers, status).

    Such editions are no longer added since December 2026, but ones added before stay
    on the Merkliste. The page count comes from the Merkliste entry, so only editions
    with stored copy numbers that are on the Merkliste now are checked. The exact
    READO ISBN is never one of them: it is what the user asked for."""
    found = []
    for reado_isbn, isbn, source, title, media_numbers, status in get_titled_editions(connection):
        if isbn == reado_isbn or source == "reado" or not media_numbers:
            continue
        if any(
            not set(media_numbers).isdisjoint(entry.get("media_numbers", []))
            and (is_adaptation(entry["title"], entry.get("pages")) or is_adaptation(title, None))
            for entry in entries
        ):
            found.append((reado_isbn, isbn, title, media_numbers, status))
    return found


def _now() -> datetime:
    return datetime.now(UTC)


def _timestamp() -> str:
    return _now().isoformat(timespec="seconds")


def search_catalog(isbn: str, client: LibraryClient | None = None) -> list[str]:
    return (client or LibraryClient.login()).search_catalog_by_isbn(isbn)


def limit_candidates(candidates: list[LibraryIsbnCandidate]) -> list[LibraryIsbnCandidate]:
    """Keep catalog searches per book bounded; popular works have hundreds of editions."""
    german = [c for c in candidates if c["source"] != "openlibrary_english"]
    english = [c for c in candidates if c["source"] == "openlibrary_english"]
    return german[:MAX_GERMAN_CANDIDATES] + english[:MAX_ENGLISH_CANDIDATES]


def match_wishlist_book(
    reado_isbn: str,
    client: LibraryClient | None = None,
) -> LibraryMatchResult:
    with open_database() as connection:
        candidates = limit_candidates(get_wishlist_isbn_candidates(connection, reado_isbn))

    if not candidates:
        return {"reado_isbn": reado_isbn, "attempts": [], "match": None}

    client = client or LibraryClient.login()
    attempts: list[LibraryMatchAttempt] = []
    for candidate in candidates:
        hits = client.search_catalog_by_isbn(candidate["isbn"])
        attempts.append({**candidate, "hit_count": len(hits)})
        if hits:
            return {
                "reado_isbn": reado_isbn,
                "attempts": attempts,
                "match": candidate,
            }

    return {"reado_isbn": reado_isbn, "attempts": attempts, "match": None}


def _title_from_reado_url(url: str | None) -> str:
    match = re.search(r"/book/([^/]+)/", url or "")
    return match.group(1).replace("-", " ") if match else "?"


def _display_title(state: dict[str, str | None]) -> str:
    """Title of the READO edition: the DNB title first, because Open Library and Google
    Books often name the work by its original (English) title."""
    return (
        state.get("dnb_title")
        or state["ol_title"]
        or state["gb_title"]
        or _title_from_reado_url(state["reado_url"])
    )


def describe_metadata(state: dict[str, str | None]) -> tuple[str, str | None]:
    """Return (metadata source label, reason why no alternative editions exist)."""
    ol_status, ol_source = state["ol_status"], state["ol_source"]
    dnb_found = state.get("dnb_status") == "found"
    dnb_pending = state.get("dnb_status") is None

    if ol_status is None:
        return "nicht abgefragt", "Metadaten noch nicht abgefragt (openlibrary-resolve)"
    if ol_status == "resolved":
        label = "Open Library (über Titel)" if ol_source == "openlibrary_title" else "Open Library"
        if dnb_found:
            label += " + DNB"
        if state["editions"] is None:
            return label, "Ausgaben noch nicht geladen (openlibrary-editions)"
        return label, None
    if dnb_found:
        return "DNB", None
    if ol_status in {"ambiguous", "failed"}:
        label, reason = "Open Library", f"Open Library: {ol_status}"
    elif state["gb_status"] is None:
        return "nicht gefunden", "Google-Books-Abfrage ausstehend (googlebooks-resolve)"
    elif state["gb_status"] != "found":
        label, reason = (
            "nicht gefunden",
            "Weder Open Library, Google Books noch DNB kennen die ISBN",
        )
    elif state["title_link"] is None:
        return "nur Google Books", "Titelsuche ausstehend (openlibrary-link-titles)"
    else:
        label, reason = "nur Google Books", "Kein passendes Open-Library-Werk über Titel/Autor"
    if dnb_pending:
        return label, "DNB-Abfrage ausstehend (dnb-editions)"
    return label, reason


def match_wishlist_books(
    client: LibraryClient | None = None,
    *,
    per_book_limit: int = PER_BOOK_SEARCH_LIMIT,
    recheck_days: int = RECHECK_MISSES_AFTER_DAYS,
    extra_edition_searches: int = EXTRA_EDITION_SEARCHES_PER_RUN,
    progress: Callable[[str], None] = log,
) -> dict[str, int]:
    """Search the catalog for every known edition of the wishlist books, a bounded batch
    of ISBNs per book and run.

    Books without any hit come first. Books that already have a hit keep searching for
    further editions, limited to `extra_edition_searches` ISBNs per run in total.
    ISBNs without a hit are remembered and skipped for `recheck_days`, found ISBNs
    are never searched again, so each run continues with the next candidates.
    """
    summary = {"books": 0, "searched": 0, "new_matches": 0, "new_editions": 0, "errors": 0}
    with open_database() as connection:
        since = (_now() - timedelta(days=recheck_days)).isoformat(timespec="seconds")
        books = get_wishlist_isbns_for_search(connection)
        summary["books"] = len(books)
        extra_budget = extra_edition_searches
        # Loaded once and kept up to date below: several books can share an ISBN.
        misses = get_recent_misses(connection, since)
        known_hits = get_catalog_hits(connection)
        for index, (reado_isbn, matched) in enumerate(books, start=1):
            editions = get_edition_isbns(connection, reado_isbn)

            def record_hit(candidate: LibraryIsbnCandidate) -> None:
                nonlocal matched
                now = _timestamp()
                save_catalog_edition(
                    connection, reado_isbn, candidate["isbn"], candidate["source"], now
                )
                summary["new_editions"] += 1
                if not matched:
                    save_library_match(
                        connection, reado_isbn, candidate["isbn"], candidate["source"], now
                    )
                    summary["new_matches"] += 1
                    matched = True

            todo: list[LibraryIsbnCandidate] = []
            for candidate in get_wishlist_isbn_candidates(connection, reado_isbn):
                if candidate["isbn"] in editions:
                    continue
                if candidate["isbn"] in known_hits:
                    record_hit(candidate)  # found before, no new search needed
                elif candidate["isbn"] not in misses:
                    todo.append(candidate)
            todo = todo[: per_book_limit if not matched else min(per_book_limit, extra_budget)]
            if matched:
                extra_budget -= len(todo)
            if not todo:
                continue
            client = client or LibraryClient.login()
            progress(f"[{index}/{len(books)}] {reado_isbn}: {len(todo)} ISBN(s) im Katalog suchen")
            for candidate in todo:
                try:
                    hits = client.search_catalog_by_isbn(candidate["isbn"])
                except LibraryClientError as exc:
                    summary["errors"] += 1
                    progress(f"  Fehler: {exc}")
                    break
                summary["searched"] += 1
                now = _timestamp()
                save_catalog_search(connection, candidate["isbn"], hits[0] if hits else None, now)
                if hits:
                    known_hits.add(candidate["isbn"])
                    record_hit(candidate)
                else:
                    misses.add(candidate["isbn"])
        return summary


def _hit_copies(
    client: LibraryClient, hit_url: str, html: str, page_url: str
) -> tuple[list[Copy], str]:
    """Copies of a catalog hit and the (possibly re-read) hit page.

    If the hit page itself lists no copies, its copies tab is opened; the hit page
    is then read again so that its 'in die Merkliste' link belongs to the hit.
    """
    copies = parse_copies_html(html)
    if copies:
        return copies, html
    tab_url = parse_exemplar_tab_url(html, page_url)
    if tab_url is None:
        return [], html
    tab_html, _ = client.get_page(tab_url)
    copies = parse_copies_html(tab_html)
    html, _ = client.get_page(hit_url)
    return copies, html


def _printed_hit(client: LibraryClient, hits: list[str]) -> tuple[list[Copy], str, str]:
    """(copies, hit page html, page url) of the first hit that is not e-book only.

    One ISBN can find several catalog records, for example a print edition and an
    e-book that lists the print ISBN as well. The e-book must never be put on the
    Merkliste, so the print record is used; only when every hit is an e-book, the
    last one is returned (and then reported as 'ebook'). The returned hit is the one
    opened last, so its 'in die Merkliste' link belongs to it."""
    for hit in hits:
        html, page_url = client.get_page(hit)
        copies, html = _hit_copies(client, hit, html, page_url)
        if not is_ebook_only(copies):
            break
    return copies, html, page_url


def _editions_to_memorize(connection: sqlite3.Connection) -> Iterator[tuple[str, str]]:
    """Every edition to put on the Merkliste, each once per run.

    Asks again after each round: an edition that turned out to be e-book only can make
    an English edition of the same book eligible in the same run."""
    seen: set[tuple[str, str]] = set()
    while True:
        todo = [
            edition
            for edition in get_editions_to_memorize(connection, _now())
            if edition not in seen
        ]
        if not todo:
            return
        for edition in todo:
            seen.add(edition)
            yield edition


def add_matches_to_merkliste(
    existing_titles: list[str],
    client: LibraryClient | None = None,
    *,
    existing_media_numbers: Iterable[str] = (),
    progress: Callable[[str], None] = log,
) -> list[tuple[str, str, str]]:
    """Put every catalog edition of the wishlist books on the library Merkliste.

    Uses only the catalog's 'in die Merkliste' link (never orders or paid reservations).
    An edition counts as already listed when one of its copy numbers is on the Merkliste
    (same catalog record); without copy numbers the title is compared instead.
    Returns [(reado_isbn, catalog_title, status)] with status added/already_listed/failed
    (first failure)/failed_again (failed before as well; stored as 'failed', retried
    after a growing pause, see `retry_delay`)/needs_review (an alternative edition that is a single volume of a multi-volume
    edition, not added)/ebook (only e-books of the online branch, not added)/
    other_title (another book of the same series, found by a title search, or an
    alternative edition that is a graphic novel/comic/manga or shorter than
    MIN_EDITION_PAGES pages; not added).
    """
    known_titles = {merkliste_title_key(title) for title in existing_titles}
    known_media = set(existing_media_numbers)
    results: list[tuple[str, str, str]] = []
    with open_database() as connection:
        books = get_book_titles(connection)
        sources = get_edition_sources(connection)
        if known_media:
            # An edition that was added once but is gone from the Merkliste (deleted by
            # hand or by mistake) is added again. Skipped when the Merkliste read shows
            # no copy numbers at all, which rather means the read went wrong.
            for missing in forget_editions_missing_from_merkliste(connection, known_media):
                progress(f"  Nicht mehr auf der Merkliste, wird neu gesetzt: {missing}")
        for reado_isbn, edition_isbn in _editions_to_memorize(connection):
            client = client or LibraryClient.login()
            title: str | None = None
            media_numbers: list[str] = []
            try:
                hits = client.search_catalog_by_isbn(edition_isbn)
                if not hits:
                    status = "failed"
                else:
                    copies, html, page_url = _printed_hit(client, hits)
                    media_numbers = [copy["media_number"] for copy in copies]
                    raw_title, memorize_url = parse_single_hit(html, page_url)
                    title = strip_sort_markers(raw_title)
                    if media_numbers:
                        listed = not known_media.isdisjoint(media_numbers)
                    else:
                        listed = merkliste_title_key(title) in known_titles
                    if is_ebook_only(copies):
                        status = "ebook"  # e-books are never put on the Merkliste
                    elif is_other_book(
                        books,
                        reado_isbn,
                        edition_isbn,
                        sources.get((reado_isbn, edition_isbn), ""),
                        title,
                    ) or (
                        # Only alternative editions: the exact READO ISBN is what the
                        # user asked for, even if it is a graphic novel.
                        edition_isbn != reado_isbn and is_adaptation(title, parse_page_count(html))
                    ):
                        status = "other_title"
                    elif listed:
                        status = "already_listed"
                    elif memorize_url is None:
                        status = "failed"
                    elif edition_isbn != reado_isbn and is_single_volume(title):
                        # Only alternative editions are checked: the exact READO ISBN
                        # (e.g. "Band 1" of a series) is what the user asked for.
                        status = "needs_review"
                    else:
                        client.add_to_memorize_list(memorize_url)
                        known_titles.add(merkliste_title_key(title))
                        known_media.update(media_numbers)
                        status = "added"
            except LibraryClientError as exc:
                progress(f"  Merkliste-Fehler bei {edition_isbn}: {exc}")
                status = "failed"
            failures = save_edition_memorize_result(
                connection,
                reado_isbn,
                edition_isbn,
                status,
                title,
                media_numbers,
                _timestamp(),
            )
            if failures > 1:
                # Already reported when it failed the first time: no new warning.
                progress(f"  {title or edition_isbn}: {failures}. Fehlversuch in Folge")
                status = "failed_again"
            results.append((reado_isbn, title or edition_isbn, status))
        return results


def build_match_report() -> list[MatchReportRow]:
    """Per active wishlist book: metadata state, candidates, stored catalog result."""
    with open_database() as connection:
        states = get_wishlist_metadata_states(connection)
        matches = get_match_states(connection)
        searched = get_searched_isbns(connection)
        candidates = {
            str(state["isbn13"]): get_wishlist_isbn_candidates(connection, str(state["isbn13"]))
            for state in states
        }

    rows: list[MatchReportRow] = []
    for state in states:
        isbn = str(state["isbn13"])
        metadata, reason = describe_metadata(state)
        book_candidates = candidates[isbn]
        if reason is None and len(book_candidates) <= 1:
            reason = (
                "DNB-Abfrage ausstehend (dnb-editions)"
                if state.get("dnb_status") is None
                else "Keine weiteren deutschen oder englischen Ausgaben bekannt"
            )
        stored = matches.get(isbn)
        rows.append(
            {
                "isbn13": isbn,
                "title": _display_title(state),
                "metadata": metadata,
                "reason": reason,
                "candidate_count": len(book_candidates),
                "searched_count": sum(c["isbn"] in searched for c in book_candidates),
                "match": (
                    {"isbn": stored[0], "source": cast(LibraryIsbnCandidateSource, stored[1])}
                    if stored
                    else None
                ),
                "memorize_status": stored[2] if stored else None,
            }
        )
    return rows


def _missing_category(
    statuses: list[str | None], searched: int, candidates: int
) -> MissingBookCategory | None:
    """Why a wishlist book is not on the Merkliste; None if it is (or will be)."""
    # Other books of the same series do not count as found.
    statuses = [status for status in statuses if status != "other_title"]
    if not statuses:
        return "searching" if searched < candidates else "not_found"
    if any(status in {"added", "already_listed"} for status in statuses):
        return None
    if "needs_review" in statuses:
        return "needs_review"
    if all(status == "ebook" for status in statuses):
        return "ebook_only"
    # Found, but adding failed or has not run yet (retried by the next run).
    return "pending"


def _authors(state: dict[str, str | None]) -> list[str]:
    try:
        authors = json.loads(state.get("authors_json") or "[]")
    except ValueError:
        return []
    return [str(author) for author in authors] if isinstance(authors, list) else []


def build_missing_report() -> tuple[list[MissingBookRow], int]:
    """Active wishlist books (both wishlists) that are not on the Merkliste, with the
    reason: never found in the catalog, still searching, only as e-book (never counts
    as found), a single volume to check, or adding still pending. Also returns the
    number of active wishlist books."""
    with open_database() as connection:
        states = get_wishlist_metadata_states(connection)
        searched = get_searched_isbns(connection)
        statuses = get_edition_statuses(connection)
        lists = get_active_wishlist_lists(connection)
        candidates = {
            str(state["isbn13"]): get_wishlist_isbn_candidates(connection, str(state["isbn13"]))
            for state in states
        }

    rows: list[MissingBookRow] = []
    for state in states:
        isbn = str(state["isbn13"])
        book_candidates = candidates[isbn]
        searched_count = sum(c["isbn"] in searched for c in book_candidates)
        category = _missing_category(statuses.get(isbn, []), searched_count, len(book_candidates))
        if category is None:
            continue
        _, reason = describe_metadata(state)
        if reason is None and len(book_candidates) <= 1:
            reason = "Nur die READO-ISBN bekannt, keine weiteren Ausgaben"
        rows.append(
            {
                "isbn13": isbn,
                "title": strip_sort_markers(_display_title(state)),
                "authors": _authors(state),
                "lists": lists.get(isbn, frozenset()),
                "category": category,
                "candidate_count": len(book_candidates),
                "searched_count": searched_count,
                "reason": reason,
            }
        )
    return sorted(rows, key=lambda row: row["title"].casefold()), len(states)
