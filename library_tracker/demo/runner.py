"""Demo mode: the daily pipeline with fictional data, offline and without accounts."""

from __future__ import annotations

import html
import re
import tempfile
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

from library_tracker.config import READO_LIST_LABELS
from library_tracker.database import open_database, use_database
from library_tracker.demo.opac import DemoLibraryClient
from library_tracker.demo.sample_data import BOOKS
from library_tracker.models import ReadoListEntry, ReadoListType
from library_tracker.repositories.metadata import save_dnb_lookup
from library_tracker.repositories.reado import sync_reado_list
from library_tracker.services.sync import SyncReport, run_library_steps
from library_tracker.telegram_messages import format_telegram_message

READO_BOOK_URL = "https://reado.app/de/book/{slug}/{isbn}"


def _seed_reado_and_metadata() -> None:
    """Steps 1-3 of the daily run (READO lists, ISBNs of other editions), as if done."""
    now = datetime.now(UTC).isoformat(timespec="seconds")
    lists: dict[ReadoListType, list[ReadoListEntry]] = {}
    for book in BOOKS:
        lists.setdefault(book.list_type, []).append(
            {
                "isbn13": book.isbn,
                "reado_url": READO_BOOK_URL.format(slug=book.slug, isbn=book.isbn),
            }
        )
    with open_database() as connection:
        for list_type, entries in lists.items():
            sync_reado_list(connection, entries, list_type, now)
        for book in BOOKS:
            if book.editions:
                save_dnb_lookup(
                    connection,
                    book.isbn,
                    title=book.editions[0][1],
                    authors=[],
                    editions=list(book.editions),
                    found=True,
                    searched_at=now,
                )


def telegram_preview(message: str) -> str:
    """The Telegram HTML message as plain console text."""
    return html.unescape(re.sub(r"</?(b|i)>", "", message))


def run_demo(
    database: Path | None = None,
    *,
    today: date | None = None,
    log: Callable[[str], None] = print,
) -> tuple[SyncReport, str]:
    """Run catalog search, Merkliste cleanup and additions against the offline catalog.

    Uses a temporary database unless `database` is given. Returns the report and the
    Telegram message the daily run would send."""
    with tempfile.TemporaryDirectory() as tmp:
        with use_database(database or Path(tmp) / "demo.db"):
            log("READO-Listen und Ausgaben (Beispieldaten):")
            for book in BOOKS:
                log(f"  {READO_LIST_LABELS[book.list_type]:<13} {book.title} – {book.rule}")
            _seed_reado_and_metadata()

            library = DemoLibraryClient(today=today)
            report = SyncReport()
            run_library_steps(report, library, fresh_login=lambda: library, log=log)

    items = report.scrape["items"] if report.scrape else []
    message = format_telegram_message(
        items,
        today,
        added_titles=report.added_titles,
        warnings=report.warnings,
        review_titles=report.review_titles,
        removed_titles=report.removed_titles,
    )
    return report, message
