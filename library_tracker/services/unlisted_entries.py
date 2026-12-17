"""Merkliste entries that belong to no book on a READO wishlist (/alt).

The Merkliste is meant to hold only wishlist books. Entries from before
library-tracker (or put there by hand) stay until they are removed on purpose:

1. ``unlisted-entries``: lists them from the last daily run (no library login) with
   a button that removes all of them (``ar:<fingerprint>:<time>``). The Worker
   ignores that button after 30 minutes.
2. ``unlisted-remove <fingerprint> --confirm``: logs in, reads the Merkliste again
   and removes the entries only if they are still exactly the ones that were shown
   (same fingerprint). Otherwise nothing is removed and the new list is sent.

A book that should stay goes on a READO wishlist instead: from the next daily run
on it belongs to the wishlist and is no longer listed here.
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass, field

from library_tracker.clients.library import LibraryClient
from library_tracker.config import ACTIVE_WISHLIST_ISBNS_SQL
from library_tracker.models import MerklisteEntry
from library_tracker.parsers.library import ONLINE_BRANCH_KEYWORD
from library_tracker.repositories.merkliste_removals import get_wishlist_merkliste_keys
from library_tracker.services.branch_orders import _base36
from library_tracker.telegram_messages import short_title
from library_tracker.titles import merkliste_title_key

REMOVE_PREFIX = "ar"
FINGERPRINT_DIGITS = 10


class UnlistedRefused(RuntimeError):
    """Nothing was removed; the message says why (shown in Telegram)."""


@dataclass(frozen=True)
class UnlistedEntry:
    title: str
    media_numbers: tuple[str, ...] = ()


@dataclass
class UnlistedRemoval:
    removed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    # Set when the Merkliste changed since the list was shown: nothing was removed.
    changed: list[UnlistedEntry] | None = None


def fingerprint(entries: Iterable[UnlistedEntry]) -> str:
    """Digits that identify a set of entries by their titles (order and duplicates
    do not matter), so the remove button removes exactly what was shown."""
    keys = sorted({merkliste_title_key(entry.title) for entry in entries})
    digest = hashlib.sha256("\n".join(keys).encode()).hexdigest()
    return str(int(digest, 16) % 10**FINGERPRINT_DIGITS).zfill(FINGERPRINT_DIGITS)


def remove_data(entries: list[UnlistedEntry], now: float | None = None) -> str:
    """Remove button data with the creation minute (base 36), like the order confirm."""
    minute = int((time.time() if now is None else now) // 60)
    return f"{REMOVE_PREFIX}:{fingerprint(entries)}:{_base36(minute)}"


def valid_fingerprint(value: str) -> bool:
    return value.isdigit() and len(value) == FINGERPRINT_DIGITS


def _wishlist_keys(connection: sqlite3.Connection) -> tuple[set[str], set[str]]:
    """(title keys, copy numbers) of every wishlist book's editions.

    Raises UnlistedRefused while no wishlist has a book: then every entry would look
    unlisted (rather a failed READO read than a wish to empty the Merkliste)."""
    if (
        connection.execute(f"SELECT 1 FROM ({ACTIVE_WISHLIST_ISBNS_SQL}) LIMIT 1").fetchone()
        is None
    ):
        raise UnlistedRefused("Keine READO-Wunschliste hat gerade ein Buch, nichts geprüft.")
    titles, media_numbers = get_wishlist_merkliste_keys(connection)
    return {merkliste_title_key(title) for title in titles}, media_numbers


def _is_unlisted(title: str, media_numbers: Iterable[str], keys: tuple[set[str], set[str]]) -> bool:
    wanted_titles, wanted_media = keys
    return merkliste_title_key(title) not in wanted_titles and wanted_media.isdisjoint(
        media_numbers
    )


def _sorted(entries: dict[str, UnlistedEntry]) -> list[UnlistedEntry]:
    return sorted(entries.values(), key=lambda entry: short_title(entry.title).lower())


def find_unlisted_in_database(connection: sqlite3.Connection) -> list[UnlistedEntry]:
    """Unlisted entries of the Merkliste as read by the last daily run, one per title.

    E-books are left out: the daily run removes them anyway."""
    keys = _wishlist_keys(connection)
    copies: dict[str, list[tuple[str, str]]] = {}
    for title, media_number, branch in connection.execute(
        """
        SELECT title, media_number, branch FROM copies
        WHERE last_seen_at = (SELECT MAX(last_seen_at) FROM copies)
        """
    ):
        copies.setdefault(str(title), []).append((str(media_number), str(branch)))
    found: dict[str, UnlistedEntry] = {}
    for title, rows in copies.items():
        numbers = [number for number, _ in rows]
        if all(ONLINE_BRANCH_KEYWORD in branch for _, branch in rows):
            continue
        if _is_unlisted(title, numbers, keys):
            found.setdefault(merkliste_title_key(title), UnlistedEntry(title, tuple(numbers)))
    return _sorted(found)


def find_unlisted_entries(
    connection: sqlite3.Connection, entries: list[MerklisteEntry]
) -> list[MerklisteEntry]:
    """The live Merkliste entries that belong to no wishlist book (no e-books)."""
    keys = _wishlist_keys(connection)
    return [
        entry
        for entry in entries
        if not entry.get("ebook")
        and _is_unlisted(entry["title"], entry.get("media_numbers", []), keys)
    ]


def as_unlisted(entries: list[MerklisteEntry]) -> list[UnlistedEntry]:
    found: dict[str, UnlistedEntry] = {}
    for entry in entries:
        found.setdefault(
            merkliste_title_key(entry["title"]),
            UnlistedEntry(entry["title"], tuple(entry.get("media_numbers", []))),
        )
    return _sorted(found)


def remove_unlisted(
    connection: sqlite3.Connection,
    client: LibraryClient,
    entries: list[MerklisteEntry],
    expected: str,
) -> UnlistedRemoval:
    """Remove the unlisted entries of the Merkliste `entries` (read by `client` in
    this session) if they are still the ones with fingerprint `expected`."""
    if not valid_fingerprint(expected):
        raise UnlistedRefused("Ungültiger Button.")
    unlisted = find_unlisted_entries(connection, entries)
    current = as_unlisted(unlisted)
    if fingerprint(current) != expected:
        return UnlistedRemoval(changed=current)
    result = UnlistedRemoval()
    if not unlisted:
        return result
    # One delete run in this session (checkbox values change with every login).
    client.remove_entries([entry["uuid"] for entry in unlisted])
    remaining = {
        entry["uuid"] for page in client.get_all_memorize_pages() for entry in page["entries"]
    }
    for entry in unlisted:
        (result.failed if entry["uuid"] in remaining else result.removed).append(entry["title"])
    return result
