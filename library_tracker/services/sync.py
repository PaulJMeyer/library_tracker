"""Daily pipeline: READO lists -> metadata -> catalog matches -> Merkliste -> overview."""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import partial
from typing import TypeVar

from library_tracker.clients.dnb import DnbError
from library_tracker.clients.googlebooks import GoogleBooksError
from library_tracker.clients.library import LibraryClient, LibraryClientError
from library_tracker.clients.openlibrary import OpenLibraryError
from library_tracker.clients.reado import ReadoBlockedError, ReadoError
from library_tracker.config import READO_LIST_LABELS, ConfigurationError
from library_tracker.database import open_database
from library_tracker.logging_config import get_logger, log_step
from library_tracker.models import ReadoListType, ScrapeResult
from library_tracker.progress import log
from library_tracker.repositories.library_matches import get_wishlist_catalog_titles
from library_tracker.repositories.reado import last_reado_read
from library_tracker.services.library_matching import (
    add_matches_to_merkliste,
    match_wishlist_books,
)
from library_tracker.services.library_scrape import scrape_library
from library_tracker.services.merkliste_cleanup import clean_up_merkliste
from library_tracker.services.metadata import (
    link_googlebooks_titles,
    lookup_dnb_editions,
    resolve_googlebooks,
    resolve_openlibrary,
    sync_openlibrary_editions,
)
from library_tracker.services.reado_lists import plan_reado_lists
from library_tracker.services.reado_sync import sync_lists
from library_tracker.titles import merkliste_title_key

EXPECTED_ERRORS = (
    ConfigurationError,
    ReadoError,
    OpenLibraryError,
    GoogleBooksError,
    DnbError,
    LibraryClientError,
)
T = TypeVar("T")

_logger = get_logger("sync")


class SyncReport:
    def __init__(self) -> None:
        self.warnings: list[str] = []
        self.added_titles: list[str] = []
        self.review_titles: list[str] = []
        self.removed_titles: list[str] = []
        self.scrape: ScrapeResult | None = None
        # None: no second wishlist configured, so the overview has no extra section.
        self.second_wishlist_titles: list[str] | None = None
        self.own_wishlist_titles: list[str] = []

    def step(self, name: str, action: Callable[[], T]) -> T | None:
        """Run one pipeline step; an expected error becomes a warning, the run goes on.

        Every log record inside the step carries its name; start, end, duration and
        outcome are logged, so a slow or failing step is easy to find in the run log."""
        with log_step(name):
            _logger.info("Schritt gestartet")
            started = time.monotonic()
            try:
                result = action()
            except EXPECTED_ERRORS as exc:
                _logger.warning(
                    "Schritt fehlgeschlagen: %s",
                    exc,
                    extra={
                        "error": type(exc).__name__,
                        "duration_s": round(time.monotonic() - started, 1),
                    },
                )
                self.warnings.append(f"{name} fehlgeschlagen")
                return None
            except Exception:
                _logger.exception(
                    "Schritt mit unerwartetem Fehler abgebrochen",
                    extra={"duration_s": round(time.monotonic() - started, 1)},
                )
                raise
            _logger.info(
                "Schritt beendet", extra={"duration_s": round(time.monotonic() - started, 1)}
            )
            return result


def _sync_list(list_type: ReadoListType, url: str) -> int | None:
    """Sync one READO list. Returns how many books left it when it is now empty."""
    entries, results = sync_lists(headless=True, list_types=(list_type,), urls={list_type: url})
    if entries[list_type]:
        return None
    log(f"   Liste ist leer ({len(results[list_type]['removed_isbns'])} Bücher entfernt)")
    return len(results[list_type]["removed_isbns"])


_BLOCKED = object()


def _try_sync_list(list_type: ReadoListType, url: str) -> int | None | object:
    """Like _sync_list, but a READO bot check returns _BLOCKED instead of a warning,
    so the remaining lists are skipped and the run reports it once."""
    try:
        return _sync_list(list_type, url)
    except ReadoBlockedError as exc:
        _logger.warning("READO blockiert: %s", exc)
        return _BLOCKED


def _blocked_warning() -> str:
    """One warning for a READO bot check, with the date of the lists still in use."""
    with open_database() as connection:
        last_read = last_reado_read(connection)
    since = f", verwende Listen vom {last_read:%d.%m.}" if last_read else ""
    return f"READO blockiert gerade den automatischen Zugriff (Cloudflare-Prüfung){since}"


def _wishlist_titles() -> tuple[list[str], list[str]]:
    """Catalog titles on the own and on the second wishlist."""
    with open_database() as connection:
        return (
            get_wishlist_catalog_titles(connection, "wishlist"),
            get_wishlist_catalog_titles(connection, "second_wishlist"),
        )


def run_sync(
    *,
    client: LibraryClient | None = None,
    fresh_login: Callable[[], LibraryClient] = LibraryClient.login,
    log: Callable[[str], None] = log,
) -> SyncReport:
    report = SyncReport()

    # Each list on its own: one list that fails to load must not
    # keep the others from being updated.
    with log_step("READO-Listen bestimmen"):
        plan = plan_reado_lists()
        for note in plan.notes:
            log(note)
        for warning in plan.warnings:
            _logger.warning(warning)
    report.warnings.extend(plan.warnings)
    blocked = plan.blocked
    for list_type, url in plan.ordered():
        if blocked:
            break
        label = READO_LIST_LABELS[list_type]
        outcome = report.step(f"READO-Liste {label}", partial(_try_sync_list, list_type, url))
        if outcome is _BLOCKED:
            blocked = True
            continue
        emptied = outcome
        if emptied:
            # A list that really is empty is fine, but one that just lost all its
            # books is worth a look (once: the next run starts from the empty list).
            report.warnings.append(f"READO-Liste {label} ist jetzt leer (vorher {emptied} Bücher)")
    if blocked:
        report.warnings.append(_blocked_warning())
    report.step("Open Library", resolve_openlibrary)
    report.step("Google Books", resolve_googlebooks)
    report.step("Titelsuche Open Library", link_googlebooks_titles)
    report.step("Open-Library-Ausgaben", sync_openlibrary_editions)
    report.step("DNB", lookup_dnb_editions)

    library = report.step("Bibliothek-Login", lambda: client or LibraryClient.login())
    if library is None:
        return report
    run_library_steps(report, library, fresh_login=fresh_login, log=log)
    if report.scrape is None:
        return report

    if "second_wishlist" in plan.urls:
        titles = report.step("Zweite Wunschliste zuordnen", _wishlist_titles)
        if titles is not None:
            report.own_wishlist_titles, report.second_wishlist_titles = titles
    return report


def run_library_steps(
    report: SyncReport,
    library: LibraryClient,
    *,
    fresh_login: Callable[[], LibraryClient],
    log: Callable[[str], None] = log,
) -> None:
    """Catalog search, Merkliste read, cleanup and additions with a logged-in library.

    Fills `report`; `report.scrape` stays None when the Merkliste could not be read.
    The demo mode runs these steps against an offline catalog."""
    summary = report.step("Katalogsuche", lambda: match_wishlist_books(library))
    if summary:
        log(
            f"   {summary['new_matches']} neue Treffer, {summary.get('new_editions', 0)} neue Ausgaben, "
            f"{summary['searched']} ISBNs gesucht"
        )
        if summary["errors"]:
            report.warnings.append(f"Katalogsuche: {summary['errors']} Fehler")

    report.scrape = report.step("Merkliste lesen", lambda: scrape_library(library))
    if report.scrape is None:
        return

    # Removing before adding: the cleanup works on the Merkliste as just read, in the
    # same OPAC session, because the entries' checkbox values change with every login
    # (see LibraryClient.remove_entries).
    scrape = report.scrape
    removals = report.step(
        "Merkliste aufräumen", lambda: clean_up_merkliste(scrape["entries"], library)
    )
    if removals:
        report.removed_titles = [title for _, title, status in removals if status == "removed"]
        failed_removals = [title for _, title, status in removals if status == "failed"]
        if failed_removals:
            report.warnings.append(
                f"{len(failed_removals)} Titel nicht von der Merkliste entfernt: "
                + ", ".join(failed_removals)
            )

    removed = {merkliste_title_key(title) for title in report.removed_titles}
    existing = [
        title for title in scrape["all_titles"] if merkliste_title_key(title) not in removed
    ]
    existing_media = [
        number
        for entry in scrape["entries"]
        if merkliste_title_key(entry["title"]) not in removed
        for number in entry.get("media_numbers", [])
    ]
    results = report.step(
        "Merkliste ergänzen",
        lambda: add_matches_to_merkliste(existing, library, existing_media_numbers=existing_media),
    )
    if results:
        report.added_titles = [title for _, title, status in results if status == "added"]
        report.review_titles = [title for _, title, status in results if status == "needs_review"]
        # Only new failures warn; repeated ones ("failed_again") are retried with growing
        # pauses and stay quiet, so they do not force a Telegram message every day.
        failed = [title for _, title, status in results if status == "failed"]
        if failed:
            report.warnings.append(
                f"{len(failed)} Titel nicht auf die Merkliste gesetzt: "
                + ", ".join(failed)
                + " (neuer Versuch morgen, danach seltener)"
            )

    if report.added_titles or report.removed_titles:
        # A fresh session: after adding or removing entries, paging through the
        # Merkliste in the same OPAC session only returned the first page.
        rescrape = report.step("Merkliste neu lesen", lambda: scrape_library(fresh_login()))
        expected = scrape["total_entries"] - len(report.removed_titles) + len(report.added_titles)
        if rescrape is not None and rescrape["total_entries"] >= expected:
            report.scrape = rescrape
        elif rescrape is not None:
            log(
                f"   Nur {rescrape['total_entries']} von mindestens {expected} Einträgen gelesen, "
                "verwende die erste Lesung."
            )
            report.warnings.append("Merkliste nach dem Ergänzen unvollständig gelesen")
