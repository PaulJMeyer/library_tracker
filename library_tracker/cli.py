from __future__ import annotations

import argparse
import html
import time
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from library_tracker.bookmarklet import bookmarklet_source, bookmarklet_url
from library_tracker.bot_replies import (
    DEFAULT_TOP,
    MAX_TOP,
    format_missing_books,
    format_status_reply,
    format_top_reply,
)
from library_tracker.clients.dnb import DnbError
from library_tracker.clients.googlebooks import GoogleBooksError
from library_tracker.clients.library import LibraryClient, LibraryClientError
from library_tracker.clients.openlibrary import OpenLibraryError
from library_tracker.clients.reado import ReadoError
from library_tracker.clients.telegram import Buttons, TelegramClient, TelegramError
from library_tracker.config import (
    LOCAL_TIMEZONE,
    ConfigurationError,
    get_telegram_settings,
    pickup_branch,
    second_wishlist_heading,
    second_wishlist_owner,
    weekly_report_weekday,
)
from library_tracker.database import DatabaseVersionError, open_database
from library_tracker.logging_config import configure_logging, get_logger, log_run
from library_tracker.models import Loan, ReadoListType
from library_tracker.order_messages import (
    format_order_list,
    format_order_preview,
    format_order_refused,
    format_order_result,
)
from library_tracker.output import (
    format_database_status,
    format_history_line,
    format_loan_statistics,
    format_match_report,
    print_scrape_result,
)
from library_tracker.repositories.availability import get_copy_history
from library_tracker.repositories.library_matches import get_wishlist_owners
from library_tracker.repositories.reado import last_reado_read
from library_tracker.repositories.status import finish_sync_run, get_database_status, start_sync_run
from library_tracker.repositories.telegram_overviews import (
    get_last_books,
    get_last_fingerprint,
    overview_fingerprint,
    save_fingerprint,
)
from library_tracker.repositories.weekly_reports import get_last_report, save_report_week
from library_tracker.services.branch_orders import (
    OrderRefused,
    get_orderable_books,
    login_for_orders,
    place_order,
    prepare_order,
)
from library_tracker.services.library_matching import (
    add_matches_to_merkliste,
    build_match_report,
    build_missing_report,
    match_wishlist_book,
    match_wishlist_books,
    search_catalog,
)
from library_tracker.services.library_scrape import scrape_library
from library_tracker.services.loan_statistics import get_loan_statistics, get_rare_chance_books
from library_tracker.services.merkliste_cleanup import (
    clean_up_merkliste,
)
from library_tracker.services.metadata import (
    link_googlebooks_titles,
    lookup_dnb_editions,
    resolve_googlebooks,
    resolve_openlibrary,
    sync_openlibrary_editions,
)
from library_tracker.services.reado_lists import plan_reado_lists
from library_tracker.services.reado_sync import sync_lists
from library_tracker.services.sync import run_sync
from library_tracker.services.unlisted_entries import (
    UnlistedRefused,
    find_unlisted_in_database,
    remove_unlisted,
)
from library_tracker.services.weekly_report import (
    build_weekly_report,
    report_week,
    weekly_report_due,
)
from library_tracker.services.wishlist_import import (
    IMPORT_LIST_TYPES,
    ImportListType,
    WishlistImportError,
    format_import_reply,
    parse_isbns,
    preview_import,
    write_list_file,
)
from library_tracker.telegram_messages import (
    format_telegram_message,
    format_weekly_report,
    overview_book_keys,
)
from library_tracker.unlisted_messages import (
    CHANGED_INTRO,
    format_unlisted_list,
    format_unlisted_refused,
    format_unlisted_removal,
)

_logger = get_logger("cli")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="library-tracker",
        description="Synchronize READO data and match books with Stadtbibliothek Bremen.",
    )
    commands = parser.add_subparsers(dest="command")
    scrape = commands.add_parser("scrape", help="Scrape the current library wish list.")
    scrape.add_argument(
        "--telegram",
        action="store_true",
        help="Send the available/orderable overview via Telegram.",
    )
    commands.add_parser("telegram-test", help="Send a Telegram test message.")
    status = commands.add_parser("status", help="Show database statistics and the last sync run.")
    status.add_argument(
        "--telegram",
        action="store_true",
        help="Send the statistics via Telegram (bot command /status).",
    )
    demo = commands.add_parser(
        "demo",
        help="Try the daily pipeline offline with fictional sample data (no accounts needed).",
    )
    demo.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Keep the demo database at this path (default: a temporary file).",
    )

    history = commands.add_parser("history", help="Show stored history for one copy.")
    history.add_argument("media_number")

    loan_stats = commands.add_parser(
        "loan-stats",
        help="Show the loan quota per Merkliste title from the stored daily snapshots.",
    )
    loan_stats.add_argument(
        "--top", type=int, default=None, help="Only show the N most loaned titles."
    )
    loan_stats.add_argument(
        "--min-days",
        type=int,
        default=1,
        help="Only titles observed on at least this many days (default: 1).",
    )
    loan_stats.add_argument(
        "--telegram",
        action="store_true",
        help=f"Send the list via Telegram (bot command /top, default {DEFAULT_TOP} titles).",
    )

    for name, help_text in (
        ("reado-wishlist", "Synchronize the configured READO wishlist."),
        ("reado-sync", "Synchronize all configured READO lists."),
    ):
        subparser = commands.add_parser(name, help=help_text)
        subparser.add_argument("--headless", action="store_true")

    commands.add_parser("openlibrary-resolve", help="Resolve uncached READO ISBNs.")
    commands.add_parser("googlebooks-resolve", help="Resolve Open Library fallback ISBNs.")
    commands.add_parser(
        "dnb-editions",
        help="Find German print editions in the Deutsche Nationalbibliothek.",
    )
    commands.add_parser(
        "openlibrary-link-titles",
        help="Find Open Library works by title/author for Google-Books-only ISBNs.",
    )
    editions = commands.add_parser(
        "openlibrary-editions", help="Cache DE/EN editions for wishlist works."
    )
    editions.add_argument(
        "--refresh",
        action="store_true",
        help="Reload editions for already synced works too.",
    )

    library_search = commands.add_parser("library-search", help="Search Bremen catalog by ISBN.")
    library_search.add_argument("isbn")

    library_match = commands.add_parser(
        "library-match",
        help="Match one READO wishlist book using prioritized German ISBNs.",
    )
    library_match.add_argument("isbn")

    commands.add_parser(
        "match-report",
        help="Show for every READO wishlist book whether and how it matches the catalog.",
    )
    missing = commands.add_parser(
        "missing-books",
        help="List wishlist books that are not on the Merkliste, with the reason (to check by hand).",
    )
    missing.add_argument(
        "--telegram",
        action="store_true",
        help="Send the list via Telegram (bot command /fehlend).",
    )
    commands.add_parser(
        "match-books",
        help="Search the catalog for unmatched wishlist books (continues where the last run stopped).",
    )
    commands.add_parser(
        "merkliste-add",
        help="Put matched wishlist books on the library Merkliste (never orders or reservations).",
    )
    commands.add_parser(
        "merkliste-cleanup",
        help="Remove e-books, other books of a series, short alternative editions and books that "
        "left a wishlist (or are on a finished READO list) from the Merkliste.",
    )
    unlisted = commands.add_parser(
        "unlisted-entries",
        help="List Merkliste entries that belong to no wishlist book (bot command /alt).",
    )
    unlisted.add_argument(
        "--telegram", action="store_true", help="Send the list with a remove button."
    )
    unlisted_remove = commands.add_parser(
        "unlisted-remove",
        help="Remove the Merkliste entries without a wishlist book shown by unlisted-entries. "
        "Needs --confirm.",
    )
    unlisted_remove.add_argument(
        "fingerprint", help="Fingerprint of the shown list (set by the Telegram button)."
    )
    unlisted_remove.add_argument(
        "--confirm", action="store_true", help="Required: really remove the entries."
    )
    unlisted_remove.add_argument(
        "--telegram", action="store_true", help="Report the result via Telegram."
    )
    order_list = commands.add_parser(
        "order-list",
        help="List books that can be ordered for free from another branch (bot command /bestellen).",
    )
    order_list.add_argument(
        "--telegram", action="store_true", help="Send the list with one button per book."
    )
    order_preview = commands.add_parser(
        "order-preview",
        help="Check a free branch order for one copy and show the confirmation; sends nothing.",
    )
    order_preview.add_argument("media_number", help="Copy number of a Bestellbar book.")
    order_preview.add_argument(
        "--telegram", action="store_true", help="Send the check with a confirm button."
    )
    order = commands.add_parser(
        "order",
        help="Place a FREE branch order for one copy (never a paid reservation). Needs --confirm.",
    )
    order.add_argument("media_number", help="Copy number of a Bestellbar book.")
    order.add_argument(
        "--confirm", action="store_true", help="Required: really send the free order."
    )
    order.add_argument("--telegram", action="store_true", help="Report the result via Telegram.")
    weekly = commands.add_parser(
        "weekly-report",
        help="Show the weekly summary of the last 7 days from the database.",
    )
    weekly.add_argument("--telegram", action="store_true", help="Send the summary via Telegram.")
    wishlist_import = commands.add_parser(
        "wishlist-import",
        help="Check a wishlist sent to the bot (/wunschliste, /wunschliste2) against the "
        "database and write it as a list file for the daily run.",
    )
    wishlist_import.add_argument("list", choices=IMPORT_LIST_TYPES)
    wishlist_import.add_argument(
        "--isbns", required=True, help="The ISBNs of the list (any separators)."
    )
    wishlist_import.add_argument(
        "--out", type=Path, required=True, help="List file to write (read by the daily run)."
    )
    wishlist_import.add_argument(
        "--telegram", action="store_true", help="Answer in Telegram instead of printing."
    )
    bookmarklet = commands.add_parser(
        "bookmarklet",
        help="Print the bookmarklet that sends an open READO wishlist to the bot.",
    )
    bookmarklet.add_argument("list", choices=IMPORT_LIST_TYPES)
    bookmarklet.add_argument(
        "--source", action="store_true", help="Readable JavaScript instead of the bookmark."
    )
    sync = commands.add_parser(
        "sync",
        help="Daily pipeline: READO, metadata, catalog matches, Merkliste, overview.",
    )
    sync.add_argument(
        "--telegram",
        action="store_true",
        help="Send the overview via Telegram, but only if it changed since the last message.",
    )
    sync.add_argument(
        "--always",
        action="store_true",
        help="With --telegram: send the overview even if nothing changed.",
    )
    return parser


def _run_history(media_number: str) -> int:
    with open_database() as connection:
        history = get_copy_history(connection, media_number)

    if not history:
        print(f"No history found for copy {media_number}.")
        return 1

    print(f"Availability history for copy {media_number}:")
    for snapshot in history:
        print(format_history_line(snapshot))
    return 0


def _run_loan_stats(*, top: int | None, min_days: int, telegram: bool = False) -> int:
    statistics = get_loan_statistics(min_days=min_days)
    if telegram:
        count = min(max(top or DEFAULT_TOP, 1), MAX_TOP)
        _telegram_client().send_message(format_top_reply(statistics, top=count))
        print("Telegram reply sent.")
        return 0
    print(format_loan_statistics(statistics, top=top))
    return 0


def _run_reado(*, headless: bool, wishlist_only: bool) -> int:
    plan = plan_reado_lists()
    for note in plan.notes + plan.warnings:
        print(note)
    if wishlist_only:
        plan.urls = {key: url for key, url in plan.urls.items() if key == "wishlist"}
    list_types: tuple[ReadoListType, ...] = tuple(list_type for list_type, _ in plan.ordered())
    if "wishlist" not in list_types:
        return 1
    entries, results = sync_lists(headless=headless, list_types=list_types, urls=plan.urls)
    total_new = {entry["isbn13"] for result in results.values() for entry in result["new_entries"]}

    for list_type in list_types:
        result = results[list_type]
        print(f"READO {list_type}: {len(entries[list_type])} books")
        print(f"  New to cache: {len(result['new_entries'])}")
        print(f"  Removed from list: {len(result['removed_isbns'])}")

    if wishlist_only:
        for entry in entries["wishlist"]:
            print(f"{entry['isbn13']} | {entry['reado_url']}")
    else:
        print(f"Total new books: {len(total_new)}")
    return 0


def _print_resolution_summary(label: str, total: int, statuses: list[str]) -> None:
    print(f"{label}: {total}")
    for status, count in sorted(Counter(statuses).items()):
        print(f"{status.replace('_', ' ').title()}: {count}")


def _run_openlibrary_resolve() -> int:
    total, resolutions = resolve_openlibrary()
    _print_resolution_summary(
        "Unresolved ISBNs",
        total,
        [resolution["status"] for resolution in resolutions],
    )
    return 0


def _run_googlebooks_resolve() -> int:
    total, resolutions = resolve_googlebooks()
    _print_resolution_summary(
        "Google Books fallback ISBNs",
        total,
        [resolution["status"] for resolution in resolutions],
    )
    return 0


def _run_openlibrary_link_titles() -> int:
    results = link_googlebooks_titles()
    linked = sum(work_key is not None for _, work_key in results)
    print(f"Google-Books-only ISBNs searched by title: {len(results)}")
    print(f"Linked to Open Library works: {linked}")
    for isbn, work_key in results:
        print(f"{isbn} -> {work_key or 'no match'}")
    return 0


def _run_dnb_editions() -> int:
    results, failed = lookup_dnb_editions()
    print(f"Wishlist books looked up in DNB: {len(results)}")
    print(f"Found in DNB: {sum(found for _, found, _ in results)}")
    print(f"German print editions cached: {sum(count for _, _, count in results)}")
    for isbn, found, count in results:
        print(f"{isbn}: {'found' if found else 'not found'}, {count} edition(s)")
    if failed:
        print(f"Failed (will be retried next run): {', '.join(failed)}")
    return 0


def _run_match_report() -> int:
    print(format_match_report(build_match_report()))
    return 0


def _run_missing_books(*, telegram: bool = False) -> int:
    rows, wishlist_books = build_missing_report()
    owner = second_wishlist_owner()
    if telegram:
        _telegram_client().send_message(
            format_missing_books(rows, wishlist_books=wishlist_books, second_owner=owner)
        )
        print(f"Telegram reply sent ({len(rows)} books).")
        return 0
    print(
        format_missing_books(rows, wishlist_books=wishlist_books, second_owner=owner, markup=False)
    )
    return 0


def _run_unlisted_entries(*, telegram: bool) -> int:
    client = _telegram_client() if telegram else None
    with open_database() as connection:
        try:
            entries = find_unlisted_in_database(connection)
        except UnlistedRefused as exc:
            if client is not None:
                client.send_message(format_unlisted_refused(str(exc)))
            print(f"Not checked: {exc}")
            return 0 if client is not None else 1
        last_read = last_reado_read(connection)
    if client is not None:
        text, buttons = format_unlisted_list(entries, last_read)
        client.send_message(text, buttons=buttons)
        print(f"Telegram reply sent ({len(entries)} entries).")
        return 0
    for entry in entries:
        print(entry.title)
    print(f"{len(entries)} Merkliste entries belong to no wishlist book.")
    return 0


def _run_unlisted_remove(fingerprint: str, *, telegram: bool) -> int:
    client = _telegram_client() if telegram else None

    def reply(text: str, buttons: Buttons | None = None) -> None:
        if client is not None:
            client.send_message(text, buttons=buttons)

    try:
        library = LibraryClient.login()
        entries = scrape_library(library)["entries"]
        with open_database() as connection:
            result = remove_unlisted(connection, library, entries, fingerprint)
            last_read = last_reado_read(connection)
    except (UnlistedRefused, LibraryClientError) as exc:
        reply(format_unlisted_refused(str(exc)))
        print(f"Nothing removed: {exc}")
        return 0 if client is not None else 1
    if result.changed is not None:
        text, buttons = format_unlisted_list(
            result.changed, last_read, intro=CHANGED_INTRO, live=True
        )
        reply(text, buttons)
        print("The entries changed since the list was shown; nothing removed.")
        return 0 if client is not None else 1
    reply(format_unlisted_removal(result))
    print(f"Removed: {len(result.removed)}, not removed: {len(result.failed)}")
    return 0 if not result.failed or client is not None else 1


def _run_order_list(*, telegram: bool) -> int:
    pickup = pickup_branch()
    with open_database() as connection:
        books = get_orderable_books(connection)
    if telegram:
        text, buttons = format_order_list(books, pickup)
        _telegram_client().send_message(text, buttons=buttons)
        print(f"Telegram reply sent ({len(books)} books).")
        return 0
    for book in books:
        print(f"{book.media_number}  {book.title}")
    print(f"{len(books)} books can be ordered for free to {pickup}.")
    return 0


def _run_order(media_number: str, *, confirm: bool, telegram: bool) -> int:
    """order-preview (confirm=False) and order --confirm (confirm=True)."""
    pickup = pickup_branch()
    client = _telegram_client() if telegram else None

    def reply(text: str, buttons: Buttons | None = None) -> None:
        if client is not None:
            client.send_message(text, buttons=buttons)

    try:
        library = login_for_orders(pickup)
        if not confirm:
            preview = prepare_order(library, media_number)
            text, buttons = format_order_preview(preview, pickup)
            reply(text, buttons)
            print(f"Order checked, nothing ordered: {preview.title} -> {pickup}")
            return 0
        placed = place_order(library, media_number)
    except (OrderRefused, LibraryClientError) as exc:
        reply(format_order_refused(str(exc)))
        print(f"Not ordered: {exc}")
        # Already explained in Telegram; a failed workflow would only add a second warning.
        return 0 if client is not None else 1
    reply(format_order_result(placed))
    print(f"{'Ordered' if placed.ok else 'Order unclear'}: {placed.title} ({placed.message})")
    return 0 if placed.ok or client is not None else 1


def _run_match_books() -> int:
    summary = match_wishlist_books()
    print(
        f"Wishlist books checked: {summary['books']} | ISBNs searched: {summary['searched']}"
        f" | new matches: {summary['new_matches']} | new editions: {summary['new_editions']}"
        f" | errors: {summary['errors']}"
    )
    return 0


def _run_merkliste_add() -> int:
    scrape = scrape_library()
    results = add_matches_to_merkliste(
        scrape["all_titles"],
        existing_media_numbers=[
            number for entry in scrape["entries"] for number in entry.get("media_numbers", [])
        ],
    )
    for reado_isbn, title, status in results:
        print(f"{reado_isbn} | {title} | {status}")
    print(f"Added to Merkliste: {sum(status == 'added' for _, _, status in results)}")
    return 0


def _run_merkliste_cleanup() -> int:
    client = LibraryClient.login()
    entries = scrape_library(client)["entries"]
    results = clean_up_merkliste(entries, client)
    for isbn13, title, status in results:
        print(f"{isbn13} | {title} | {status}")
    print(f"Removed from Merkliste: {sum(status == 'removed' for _, _, status in results)}")
    return 0


def _send_overview_if_changed(
    client: TelegramClient,
    render: Callable[[set[str] | None], str],
    books: list[str],
    *,
    always: bool,
) -> bool:
    """Send the overview unless it equals the last one sent (ignoring the date).

    `render(previous_books)` builds the message; books not in the last sent overview
    are marked new. The fingerprint is taken from the message without markers, so
    the marker alone never makes an overview count as changed.
    Messages with warnings are always sent. Returns whether a message was sent."""
    fingerprint = overview_fingerprint(render(None))
    with open_database() as connection:
        if not always and get_last_fingerprint(connection, client.chat_id) == fingerprint:
            return False
        client.send_message(render(get_last_books(connection, client.chat_id)))
        save_fingerprint(connection, client.chat_id, fingerprint, books)
    return True


def _timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _run_demo(database: Path | None) -> int:
    from library_tracker.demo.runner import run_demo, telegram_preview

    report, message = run_demo(database)
    print("\nSo sähe die Telegram-Nachricht aus:\n")
    print(telegram_preview(message))
    return 1 if report.warnings else 0


def _run_status(*, telegram: bool = False) -> int:
    with open_database() as connection:
        status = get_database_status(connection)
    if telegram:
        _telegram_client().send_message(format_status_reply(status))
        print("Telegram reply sent.")
        return 0
    print(format_database_status(status))
    return 0


def _run_sync(*, telegram: bool, always: bool = False) -> int:
    client = _telegram_client() if telegram else None
    with open_database() as connection:
        run_id = start_sync_run(connection, _timestamp())
    with log_run(run_id):
        return _run_logged_sync(run_id, client, always=always)


def _run_logged_sync(run_id: int, client: TelegramClient | None, *, always: bool) -> int:
    started = time.monotonic()
    _logger.info("Täglicher Lauf gestartet")
    report = run_sync()
    with open_database() as connection:
        finish_sync_run(connection, run_id, _timestamp(), report.warnings)
    for warning in report.warnings:
        _logger.warning("Warnung: %s", warning)
    _logger.info(
        "Täglicher Lauf beendet",
        extra={
            "duration_s": round(time.monotonic() - started, 1),
            "warnings": len(report.warnings),
            "added": len(report.added_titles),
            "removed": len(report.removed_titles),
        },
    )
    if report.scrape is not None:
        print_scrape_result(report.scrape)
    if report.added_titles:
        print(f"\nNeu auf der Merkliste: {', '.join(report.added_titles)}")
    if report.removed_titles:
        print(f"\nVon der Merkliste entfernt: {', '.join(report.removed_titles)}")
    if report.review_titles:
        print(f"\nBitte prüfen (nicht hinzugefügt): {', '.join(report.review_titles)}")
    if report.warnings:
        print(f"\nWarnungen: {'; '.join(report.warnings)}")
    if client is not None:
        if report.scrape is None:
            client.send_message(
                "⚠️ library-tracker: Die Merkliste konnte heute nicht gelesen werden ("
                + "; ".join(report.warnings)
                + ")."
            )
            print("Telegram warning sent.")
        else:
            scrape = report.scrape
            rare_books = _rare_chance_books()
            with open_database() as connection:
                owners = get_wishlist_owners(connection)

            def render(previous_books: set[str] | None) -> str:
                return format_telegram_message(
                    scrape["items"],
                    loans=scrape["loans"],
                    added_titles=report.added_titles,
                    warnings=report.warnings,
                    review_titles=report.review_titles,
                    removed_titles=report.removed_titles,
                    second_wishlist_titles=report.second_wishlist_titles,
                    own_wishlist_titles=report.own_wishlist_titles,
                    second_wishlist_heading=second_wishlist_heading(),
                    previous_books=previous_books,
                    rare_books=rare_books,
                    owners=owners,
                    second_owner=second_wishlist_owner(),
                )

            if _send_overview_if_changed(
                client,
                render,
                overview_book_keys(scrape["items"]),
                always=always or bool(report.warnings),
            ):
                print("Telegram overview sent.")
            else:
                print("Overview unchanged since the last Telegram message, nothing sent.")
            _send_weekly_report_if_due(client, scrape["loans"])
    return 1 if report.warnings else 0


def _local_today() -> date:
    return datetime.now(ZoneInfo(LOCAL_TIMEZONE)).date()


def _send_weekly_report_if_due(client: TelegramClient, loans: list[Loan]) -> None:
    """Send the weekly summary on the configured weekday; a failure is only logged,
    so the daily run (and its overview) still counts as successful."""
    try:
        today = _local_today()
        with open_database() as connection:
            last = get_last_report(connection, client.chat_id)
            if not weekly_report_due(last, today, weekly_report_weekday()):
                return
            message = format_weekly_report(
                build_weekly_report(connection, today, loans=loans),
                second_owner=second_wishlist_owner(),
            )
            client.send_message(message)
            save_report_week(
                connection,
                client.chat_id,
                report_week(today),
                f"{today.isoformat()}T{datetime.now(ZoneInfo(LOCAL_TIMEZONE)):%H:%M:%S}",
            )
        print("Telegram weekly report sent.")
    except Exception as error:  # noqa: BLE001 - the daily overview matters more
        _logger.warning("Wochenbericht konnte nicht gesendet werden: %s", error, exc_info=True)


def _run_weekly_report(*, telegram: bool) -> int:
    today = _local_today()
    with open_database() as connection:
        message = format_weekly_report(
            build_weekly_report(connection, today), second_owner=second_wishlist_owner()
        )
    if telegram:
        _telegram_client().send_message(message)
        print("Telegram weekly report sent.")
        return 0
    print(message)
    return 0


def _rare_chance_books() -> set[str]:
    """Books for the "seltene Chance" marker; a failure only drops the marker."""
    try:
        return get_rare_chance_books()
    except Exception as error:  # noqa: BLE001 - the overview matters more than the marker
        _logger.warning("Seltene Chance konnte nicht berechnet werden: %s", error, exc_info=True)
        return set()


def _run_openlibrary_editions(*, refresh: bool = False) -> int:
    summary = sync_openlibrary_editions(refresh=refresh)
    print(f"Wishlist works needing editions: {len(summary)}")
    total = 0
    for index, (work_key, count) in enumerate(summary, start=1):
        total += count
        print(f"[{index}/{len(summary)}] {work_key}: {count} relevant editions")
    print(f"Relevant editions cached: {total}")
    return 0


def _run_library_search(isbn: str) -> int:
    hits = search_catalog(isbn)
    print(f"ISBN: {isbn}")
    print(f"Catalog hits: {len(hits)}")
    for hit in hits:
        print(hit)
    return 0


def _run_library_match(isbn: str) -> int:
    result = match_wishlist_book(isbn)
    if not result["attempts"]:
        print(f"No active READO wishlist entry found for ISBN {isbn}.")
        return 1

    print(f"ISBN candidates for {isbn}: {len(result['attempts'])}")
    for index, attempt in enumerate(result["attempts"], start=1):
        print(
            f"[{index}/{len(result['attempts'])}] {attempt['isbn']} "
            f"({attempt['source']}) -> {attempt['hit_count']} hit(s)"
        )

    if result["match"] is None:
        print("\nNo library match found.")
        return 0

    print("\nLibrary match found.")
    print(f"READO ISBN: {isbn}")
    print(f"Matched ISBN: {result['match']['isbn']}")
    print(f"Source: {result['match']['source']}")
    return 0


def _run_wishlist_import(
    list_type: ImportListType, isbn_text: str, out: Path, *, telegram: bool
) -> int:
    """The database stays unchanged: the daily run applies the list file."""
    isbns = parse_isbns(isbn_text)
    try:
        with open_database() as connection:
            preview = preview_import(connection, list_type, isbns)
    except WishlistImportError as exc:
        reply = f"⚠️ {html.escape(str(exc))} Nichts gespeichert."
        if telegram:
            _telegram_client().send_message(reply)
        print(reply)
        return 1
    write_list_file(out, isbns, datetime.now(UTC))
    reply = format_import_reply(preview)
    if telegram:
        _telegram_client().send_message(reply)
        print("Telegram reply sent.")
    else:
        print(reply)
    return 0


def _telegram_client() -> TelegramClient:
    token, chat_id = get_telegram_settings()
    return TelegramClient(token, chat_id)


def _run_scrape(*, telegram: bool) -> int:
    client = _telegram_client() if telegram else None
    result = scrape_library()
    print_scrape_result(result)
    if client is not None:
        client.send_message(format_telegram_message(result["items"], loans=result["loans"]))
        print("Telegram overview sent.")
    return 0


def _run_telegram_test() -> int:
    _telegram_client().send_message("✅ library-tracker kann dir Nachrichten schicken.")
    print("Telegram test message sent.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging()
    try:
        return _dispatch(args)
    except (
        ConfigurationError,
        DatabaseVersionError,
        LibraryClientError,
        ReadoError,
        OpenLibraryError,
        GoogleBooksError,
        DnbError,
        TelegramError,
    ) as exc:
        _logger.error("%s", exc, extra={"error": type(exc).__name__})
        print(f"Error: {exc}")
        return 1
    except Exception:
        # Unexpected errors keep their traceback, now with time, run id and step.
        _logger.exception("Unerwarteter Fehler in '%s'", args.command or "scrape")
        raise


def _dispatch(args: argparse.Namespace) -> int:
    if args.command in (None, "scrape"):
        return _run_scrape(telegram=bool(getattr(args, "telegram", False)))
    if args.command == "wishlist-import":
        return _run_wishlist_import(
            args.list, str(args.isbns), args.out, telegram=bool(args.telegram)
        )
    if args.command == "bookmarklet":
        print(bookmarklet_source(args.list) if args.source else bookmarklet_url(args.list))
        return 0
    if args.command == "telegram-test":
        return _run_telegram_test()
    if args.command == "status":
        return _run_status(telegram=bool(args.telegram))
    if args.command == "demo":
        return _run_demo(args.db)
    if args.command == "history":
        return _run_history(str(args.media_number))
    if args.command == "loan-stats":
        return _run_loan_stats(
            top=args.top, min_days=int(args.min_days), telegram=bool(args.telegram)
        )
    if args.command == "reado-wishlist":
        return _run_reado(headless=bool(args.headless), wishlist_only=True)
    if args.command == "reado-sync":
        return _run_reado(headless=bool(args.headless), wishlist_only=False)
    if args.command == "openlibrary-resolve":
        return _run_openlibrary_resolve()
    if args.command == "googlebooks-resolve":
        return _run_googlebooks_resolve()
    if args.command == "dnb-editions":
        return _run_dnb_editions()
    if args.command == "openlibrary-link-titles":
        return _run_openlibrary_link_titles()
    if args.command == "openlibrary-editions":
        return _run_openlibrary_editions(refresh=bool(args.refresh))
    if args.command == "match-report":
        return _run_match_report()
    if args.command == "missing-books":
        return _run_missing_books(telegram=bool(args.telegram))
    if args.command == "match-books":
        return _run_match_books()
    if args.command == "merkliste-add":
        return _run_merkliste_add()
    if args.command == "merkliste-cleanup":
        return _run_merkliste_cleanup()
    if args.command == "unlisted-entries":
        return _run_unlisted_entries(telegram=bool(args.telegram))
    if args.command == "unlisted-remove":
        if not args.confirm:
            print("Removing Merkliste entries needs --confirm (unlisted-entries only lists them).")
            return 2
        return _run_unlisted_remove(str(args.fingerprint), telegram=bool(args.telegram))
    if args.command == "order-list":
        return _run_order_list(telegram=bool(args.telegram))
    if args.command == "order-preview":
        return _run_order(str(args.media_number), confirm=False, telegram=bool(args.telegram))
    if args.command == "order":
        if not args.confirm:
            print("A free branch order needs --confirm (use order-preview to only check it).")
            return 2
        return _run_order(str(args.media_number), confirm=True, telegram=bool(args.telegram))
    if args.command == "weekly-report":
        return _run_weekly_report(telegram=bool(args.telegram))
    if args.command == "sync":
        return _run_sync(telegram=bool(args.telegram), always=bool(args.always))
    if args.command == "library-search":
        return _run_library_search(str(args.isbn))
    if args.command == "library-match":
        return _run_library_match(str(args.isbn))
    return 2
