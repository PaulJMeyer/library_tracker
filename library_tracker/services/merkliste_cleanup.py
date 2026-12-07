"""Remove books from the library Merkliste once they are on a finished READO list,
e-books, which the overview does not show, other books of a series that a title
search wrongly took for the wishlist book, and graphic novels or very short
alternative editions that were added before they were skipped."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from library_tracker.clients.library import LibraryClient, LibraryClientError
from library_tracker.database import open_database
from library_tracker.models import MerklisteEntry
from library_tracker.parsers.library import parse_single_hit
from library_tracker.progress import log
from library_tracker.repositories.library_matches import save_edition_memorize_result
from library_tracker.repositories.merkliste_removals import (
    forget_removals_of_wishlist_books,
    get_finished_books_to_check,
    get_wishlist_merkliste_keys,
    save_removal_result,
)
from library_tracker.services.library_matching import find_adaptations, find_other_books
from library_tracker.titles import merkliste_title_key, strip_sort_markers

# Books without a stored catalog title need one catalog search each, so the first
# run with a long "completed" list is spread over several days.
CATALOG_LOOKUPS_PER_RUN = 30


def _catalog_title(client: LibraryClient, isbn13: str) -> str | None:
    hits = client.search_catalog_by_isbn(isbn13)
    if not hits:
        return None
    html, page_url = client.get_page(hits[0])
    title, _ = parse_single_hit(html, page_url)
    return strip_sort_markers(title)


def _matches(entry: MerklisteEntry, titles: set[str], media_numbers: set[str]) -> bool:
    return merkliste_title_key(entry["title"]) in titles or not media_numbers.isdisjoint(
        entry.get("media_numbers", [])
    )


def remove_ebooks_from_merkliste(
    entries: list[MerklisteEntry],
    client: LibraryClient,
    *,
    progress: Callable[[str], None] = log,
) -> list[tuple[str, str, str]]:
    """Removes Merkliste entries whose copies are all e-books of the online branch.

    Returns [("", title, status)] with status removed/failed, one row per entry."""
    results: list[tuple[str, str, str]] = []
    for entry in entries:
        if not entry.get("ebook"):
            continue
        try:
            removed = client.remove_entries([entry["uuid"]])
            if not removed:
                progress(f"  Löschen ignoriert, Eintrag noch da: {entry['title']}")
        except LibraryClientError as exc:
            progress(f"  Entfernen-Fehler bei {entry['title']}: {exc}")
            removed = False
        results.append(("", entry["title"], "removed" if removed else "failed"))
    return results


def remove_other_books_from_merkliste(
    entries: list[MerklisteEntry],
    client: LibraryClient,
    *,
    progress: Callable[[str], None] = log,
) -> list[tuple[str, str, str]]:
    """Stored editions that are another book of the same series, or an alternative
    edition that is a graphic novel/comic/manga or very short (see `find_adaptations`),
    get the status 'other_title'; the ones library-tracker put on the Merkliste are removed again
    (matched by copy number, or by title without copy numbers), unless another
    edition of a wishlist book is the same catalog record.

    An edition whose entry could not be removed keeps its status and is retried by
    the next run. Returns [(reado_isbn, title, status)] with status removed/failed,
    one row per Merkliste entry."""
    results: list[tuple[str, str, str]] = []
    with open_database() as connection:
        series = find_other_books(connection)
        seen = {(reado_isbn, isbn) for reado_isbn, isbn, *_ in series}
        adaptations = [
            edition
            for edition in find_adaptations(connection, entries)
            if (edition[0], edition[1]) not in seen
        ]
        other_books = series + adaptations
        if not other_books:
            return results
        for reado_isbn, isbn, title, _, _ in other_books:
            reason = "Anderes Buch der Reihe" if (reado_isbn, isbn) in seen else "Kurzausgabe"
            progress(f"  {reason}, nicht {reado_isbn}: {title}")
            save_edition_memorize_result(
                connection,
                reado_isbn,
                isbn,
                "other_title",
                None,
                [],
                datetime.now(UTC).isoformat(timespec="seconds"),
            )
        wanted_titles, wanted_media = get_wishlist_merkliste_keys(connection)
        wanted = {merkliste_title_key(title) for title in wanted_titles}
        for reado_isbn, isbn, title, media_numbers, status in other_books:
            if status != "added":
                continue  # not put there by library-tracker
            keys = {merkliste_title_key(title)} if not media_numbers else set()
            matching = [
                entry
                for entry in entries
                if _matches(entry, keys, set(media_numbers))
                and not _matches(entry, wanted, wanted_media)
            ]
            for entry in matching:
                try:
                    removed = client.remove_entries([entry["uuid"]])
                except LibraryClientError as exc:
                    progress(f"  Entfernen-Fehler bei {entry['title']}: {exc}")
                    removed = False
                if not removed:
                    progress(f"  Löschen ignoriert, Eintrag noch da: {entry['title']}")
                    # Retried by the next run.
                    save_edition_memorize_result(
                        connection,
                        reado_isbn,
                        isbn,
                        "added",
                        None,
                        [],
                        datetime.now(UTC).isoformat(timespec="seconds"),
                    )
                results.append((reado_isbn, entry["title"], "removed" if removed else "failed"))
            entries = [entry for entry in entries if entry not in matching]
    return results


def remove_finished_from_merkliste(
    entries: list[MerklisteEntry],
    client: LibraryClient,
    *,
    lookup_limit: int = CATALOG_LOOKUPS_PER_RUN,
    progress: Callable[[str], None] = log,
) -> list[tuple[str, str, str]]:
    """Removes every edition of a finished book (matched by title or copy number).

    Returns [(isbn13, title, status)] with status removed/not_on_merkliste/
    not_in_catalog/failed, one row per removed Merkliste entry and one per book
    otherwise. Each book is checked once; failures are retried."""
    remaining = list(entries)
    results: list[tuple[str, str, str]] = []
    lookups = 0
    with open_database() as connection:
        forget_removals_of_wishlist_books(connection)
        # Entries that belong to a wishlist book are never removed.
        wishlist_titles, wishlist_media = get_wishlist_merkliste_keys(connection)
        wishlist_wanted = {merkliste_title_key(title) for title in wishlist_titles}
        remaining = [e for e in remaining if not _matches(e, wishlist_wanted, wishlist_media)]
        for isbn13, titles, media_numbers in get_finished_books_to_check(connection):
            status: str
            matching: list[MerklisteEntry] = []
            try:
                if not titles and not media_numbers:
                    if lookups >= lookup_limit:
                        continue
                    lookups += 1
                    looked_up = _catalog_title(client, isbn13)
                    titles = [looked_up] if looked_up is not None else []
                if not titles and not media_numbers:
                    status = "not_in_catalog"
                else:
                    wanted = {merkliste_title_key(title) for title in titles}
                    matching = [e for e in remaining if _matches(e, wanted, media_numbers)]
                    remaining = [e for e in remaining if not _matches(e, wanted, media_numbers)]
                    if not matching:
                        status = "not_on_merkliste"
                    else:
                        still_there = [
                            entry["title"]
                            for entry in matching
                            if not client.remove_entries([entry["uuid"]])
                        ]
                        for still in still_there:
                            progress(f"  Löschen ignoriert, Eintrag noch da: {still}")
                        status = "failed" if still_there else "removed"
            except LibraryClientError as exc:
                progress(f"  Entfernen-Fehler bei {isbn13}: {exc}")
                status = "failed"
            title = titles[0] if titles else None
            save_removal_result(
                connection, isbn13, status, title, datetime.now(UTC).isoformat(timespec="seconds")
            )
            if status == "removed":
                results.extend((isbn13, entry["title"], status) for entry in matching)
            else:
                results.append((isbn13, title or isbn13, status))
        return results


def clean_up_merkliste(
    entries: list[MerklisteEntry], client: LibraryClient
) -> list[tuple[str, str, str]]:
    """E-books first, then other books of a series that were taken for a wishlist book
    and graphic novels or very short alternative editions, then books on a finished
    READO list."""
    ebooks = remove_ebooks_from_merkliste(entries, client)
    others = [entry for entry in entries if not entry.get("ebook")]
    wrong = remove_other_books_from_merkliste(others, client)
    removed = {title for _, title, status in wrong if status == "removed"}
    others = [entry for entry in others if entry["title"] not in removed]
    return ebooks + wrong + remove_finished_from_merkliste(others, client)
