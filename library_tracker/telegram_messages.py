"""Telegram HTML messages: the daily overview and the weekly summary.

Formatting only; the content comes from the scrape (`Item`, `Loan`) and from
`services.weekly_report`. Console and Markdown output stays in `output.py`."""

from __future__ import annotations

import datetime
import html
import re

from library_tracker.models import Item, Loan, WeeklyReport
from library_tracker.output import SUMMARY_STATUSES, merge_duplicate_items
from library_tracker.parsers.library import parse_german_date
from library_tracker.titles import book_key_text, merkliste_title_key, strip_sort_markers

Owners = dict[str, frozenset[str]]

TELEGRAM_HEADINGS = {
    "ausleihbar": "Ausleihbar in der Zentralbibliothek",
    "bestellbar": "Bestellbar aus anderen Zweigstellen",
}
NEW_MARKER = "🆕"
RARE_MARKER = "⭐"
RARE_LEGEND = f"<i>{RARE_MARKER} seltene Chance: sonst meist nicht verfügbar</i>"
ORDERABLE_SUFFIX = " (bestellbar)"
SUBTITLE_PATTERN = re.compile(r"\s*:.*$")
SHORT_DATE_PATTERN = re.compile(r"\d{2}\.\d{2}\.\d{4}")
LOAN_REMINDER_DAYS = 3
NO_CHANGES = "– keine Änderungen –"


# --- Titles ---------------------------------------------------------------


def short_title(title: str) -> str:
    """Title without sort markers and without a subtitle after ':'."""
    stripped = strip_sort_markers(title)
    return SUBTITLE_PATTERN.sub("", stripped) or stripped


def overview_book_key(item: Item) -> str:
    """Key of a book in one section of the overview, e.g. 'ausleihbar|zeitmaschine|'.

    The status is part of the key, so a book moving from Bestellbar to Ausleihbar
    counts as new in the overview."""
    return f"{item['overall_status']}|{book_key_text(item['title'])}"


def overview_book_keys(items: list[Item]) -> list[str]:
    """Keys of all books shown under Ausleihbar or Bestellbar, sorted."""
    return sorted(
        {
            overview_book_key(item)
            for item in merge_duplicate_items(items)
            if item["overall_status"] in SUMMARY_STATUSES
        }
    )


def origin_label(owners: frozenset[str] | None, second_owner: str | None) -> str:
    """Whose wishlist a book comes from, e.g. ' (Alex)' or ' (du + Alex)'.

    Empty for books only on the own wishlist (or of unknown origin), so nothing
    changes without a second READO account."""
    if not owners or "second_wishlist" not in owners:
        return ""
    if "wishlist" in owners:
        return f" (du + {second_owner})" if second_owner else " (beide Wunschlisten)"
    return f" ({second_owner})" if second_owner else " (zweite Wunschliste)"


def _owner_label(title: str, owners: Owners | None, second_owner: str | None) -> str:
    return origin_label((owners or {}).get(book_key_text(title)), second_owner)


def _bullets(texts: list[str]) -> list[str]:
    return [f"• {html.escape(text)}" for text in texts]


def _short_date(date: str) -> str:
    """'08.12.2026' -> '08.12.', like the daily loan reminder; other texts unchanged."""
    return date[:6] if SHORT_DATE_PATTERN.fullmatch(date) else date


# --- Daily overview -------------------------------------------------------


def format_telegram_item(item: Item, *, new: bool = False, rare: bool = False) -> str:
    title = html.escape(short_title(item["title"]))
    marker = (f"{NEW_MARKER} " if new else "") + (f"{RARE_MARKER} " if rare else "")
    pages = f" · {item['pages']} S." if item.get("pages") else ""
    return f"• {marker}{title}{pages}"


def _page_sort_key(item: Item) -> tuple[int, int]:
    """Shortest books first, books without page count last."""
    pages = item.get("pages")
    return (0, pages) if pages else (1, 0)


def _format_status_sections(
    items: list[Item],
    previous_books: set[str] | None = None,
    rare_books: set[str] | None = None,
) -> list[str]:
    """Ausleihbar and Bestellbar sections, each sorted by page count."""
    lines: list[str] = []
    for status in SUMMARY_STATUSES:
        matching = sorted(
            (item for item in items if item["overall_status"] == status), key=_page_sort_key
        )
        lines.extend(["", f"<b>{TELEGRAM_HEADINGS[status]} ({len(matching)})</b>"])
        lines.extend(
            format_telegram_item(
                item,
                new=previous_books is not None and overview_book_key(item) not in previous_books,
                rare=rare_books is not None and book_key_text(item["title"]) in rare_books,
            )
            for item in matching
        )
        if not matching:
            lines.append("– keine –")
    return lines


def _split_by_wishlist(
    items: list[Item], second_titles: list[str], own_titles: list[str]
) -> tuple[list[Item], list[Item]]:
    """(items of the own wishlist, items of the second wishlist).

    Books on both wishlists are in both lists; books on neither (unknown origin)
    count as own."""
    second = {merkliste_title_key(title) for title in second_titles}
    own = {merkliste_title_key(title) for title in own_titles}
    own_items = [
        item
        for item in items
        if merkliste_title_key(item["title"]) in own
        or merkliste_title_key(item["title"]) not in second
    ]
    second_items = [item for item in items if merkliste_title_key(item["title"]) in second]
    return own_items, second_items


def _change_sections(
    sections: list[tuple[str, list[str] | None]],
    owners: Owners | None,
    second_owner: str | None,
) -> list[str]:
    """Added, removed and review titles; several editions of one book listed once."""
    lines: list[str] = []
    for heading, titles in sections:
        labelled = [
            strip_sort_markers(title) + _owner_label(title, owners, second_owner)
            for title in titles or []
        ]
        unique = list(dict.fromkeys(title for title in labelled if title))
        if unique:
            lines.extend(["", f"<b>{heading} ({len(unique)})</b>", *_bullets(unique)])
    return lines


def due_soon_loans(
    loans: list[Loan], today: datetime.date, days: int = LOAN_REMINDER_DAYS
) -> list[tuple[Loan, datetime.date]]:
    """Loans due within `days` days from `today` (overdue ones included), earliest first.
    Loans without a readable due date are skipped."""
    due: list[tuple[Loan, datetime.date]] = []
    for loan in loans:
        due_date = parse_german_date(loan["due_date"])
        if due_date is not None and (due_date - today).days <= days:
            due.append((loan, due_date))
    return sorted(due, key=lambda entry: entry[1])


def _due_label(due_date: datetime.date, today: datetime.date) -> str:
    remaining = (due_date - today).days
    date = due_date.strftime("%d.%m.")
    if remaining < 0:
        return f"überfällig seit {date}"
    if remaining == 0:
        return f"fällig heute ({date})"
    if remaining == 1:
        return f"fällig morgen ({date})"
    return f"fällig in {remaining} Tagen ({date})"


def format_loan_reminders(loans: list[Loan], today: datetime.date) -> list[str]:
    """Telegram lines for loans due soon; empty when nothing is due.

    The label counts down every day ("in 3 Tagen", "morgen", ...), so the overview
    differs from the previous one and is sent daily while something is due."""
    due = due_soon_loans(loans, today)
    if not due:
        return []
    lines = ["", f"<b>⏰ Bald zurückgeben ({len(due)})</b>"]
    lines.extend(
        f"• {html.escape(strip_sort_markers(loan['title']))} – {_due_label(due_date, today)}"
        for loan, due_date in due
    )
    return lines


def format_telegram_message(
    items: list[Item],
    today: datetime.date | None = None,
    *,
    loans: list[Loan] | None = None,
    added_titles: list[str] | None = None,
    warnings: list[str] | None = None,
    review_titles: list[str] | None = None,
    removed_titles: list[str] | None = None,
    second_wishlist_titles: list[str] | None = None,
    own_wishlist_titles: list[str] | None = None,
    second_wishlist_heading: str = "Von der zweiten Wunschliste:",
    previous_books: set[str] | None = None,
    rare_books: set[str] | None = None,
    owners: Owners | None = None,
    second_owner: str | None = None,
) -> str:
    """Telegram overview of available Merkliste titles.

    With `second_wishlist_titles` (catalog titles of books on the second READO
    wishlist) those titles get their own section under `second_wishlist_heading`.
    They stay in the main section too when they are in `own_wishlist_titles`.
    Loans due in the next days (`loans`) are listed first as a reminder.
    Books whose `overview_book_key` is not in `previous_books` (the books of the
    last sent overview) are marked as new; without `previous_books` nothing is.
    Books whose `book_key_text` is in `rare_books` (usually unavailable, see
    `services.loan_statistics.rare_chance_books`) get the "seltene Chance" marker.
    With `owners` (`get_wishlist_owners`), added, removed and review titles from the
    second wishlist name their owner (`second_owner`), see `origin_label`."""
    today = today or datetime.date.today()
    lines = [f"<b>📚 Merkliste – {today.strftime('%d.%m.%Y')}</b>"]
    lines.extend(format_loan_reminders(loans or [], today))

    items = merge_duplicate_items(items)
    if second_wishlist_titles is None:
        lines.extend(_format_status_sections(items, previous_books, rare_books))
    else:
        own_items, second_items = _split_by_wishlist(
            items, second_wishlist_titles, own_wishlist_titles or []
        )
        lines.extend(_format_status_sections(own_items, previous_books, rare_books))
        lines.extend(["", f"<b>{html.escape(second_wishlist_heading)}</b>"])
        lines.extend(_format_status_sections(second_items, previous_books, rare_books))
    if any(line.startswith("• ") and f"{RARE_MARKER} " in line for line in lines):
        lines.extend(["", RARE_LEGEND])

    lines.extend(
        _change_sections(
            [
                ("Neu auf der Merkliste", added_titles),
                ("Von der Merkliste entfernt", removed_titles),
                ("Bitte prüfen, nicht hinzugefügt", review_titles),
            ],
            owners,
            second_owner,
        )
    )
    if warnings:
        lines.extend(["", "⚠️ <i>" + html.escape("; ".join(warnings)) + "</i>"])
    return "\n".join(lines)


# --- Weekly summary -------------------------------------------------------


def _short_unique_titles(
    titles: list[str],
    owners: Owners | None = None,
    second_owner: str | None = None,
    orderable: list[str] | None = None,
) -> list[str]:
    """Short titles, each book once (several editions share one line), with the
    owner of the second wishlist where `owners` says so. Books in `orderable` (free
    only outside the Zentralbibliothek) get " (bestellbar)"."""
    orderable_keys = {book_key_text(title) for title in orderable or []}
    seen: dict[str, str] = {}
    for title in titles:
        key = book_key_text(title)
        suffix = ORDERABLE_SUFFIX if key in orderable_keys else ""
        seen.setdefault(
            key, short_title(title) + suffix + _owner_label(title, owners, second_owner)
        )
    return list(seen.values())


def _weekly_section(
    heading: str,
    titles: list[str],
    owners: Owners | None = None,
    second_owner: str | None = None,
    orderable: list[str] | None = None,
) -> list[str]:
    unique = _short_unique_titles(titles, owners, second_owner, orderable)
    if not unique:
        return []
    return [f"<i>{heading} ({len(unique)})</i>", *_bullets(unique)]


def _weekly_merkliste(report: WeeklyReport, second_owner: str | None) -> list[str]:
    owners = report["owners"]
    lines = [
        *_weekly_section("Neu auf der Merkliste", report["added_titles"], owners, second_owner),
        *_weekly_section(
            "Von der Merkliste entfernt", report["removed_titles"], owners, second_owner
        ),
    ]
    new_books = report["new_wishlist_books"]
    if new_books:
        books = "neues Buch" if new_books == 1 else "neue Bücher"
        lines.insert(0, f"• {new_books} {books} auf der Wunschliste")
    return ["", "<b>Merkliste</b>", *(lines or [NO_CHANGES])]


def _weekly_availability(report: WeeklyReport, second_owner: str | None) -> list[str]:
    owners = report["owners"]
    lines = [
        *_weekly_section(
            "Wieder ausleihbar oder bestellbar",
            report["became_available"],
            owners,
            second_owner,
            report["orderable_only"],
        ),
        *_weekly_section("Jetzt verliehen", report["became_unavailable"], owners, second_owner),
    ]
    return ["", "<b>Verfügbarkeit</b>", *(lines or [NO_CHANGES])]


def _weekly_rare_chances(report: WeeklyReport, second_owner: str | None) -> list[str]:
    if not report["rare_chances"]:
        return []
    titles = _short_unique_titles(report["rare_chances"], report["owners"], second_owner)
    return ["", f"<b>{RARE_MARKER} Seltene Chancen der Woche</b>", *_bullets(titles)]


def _weekly_most_loaned(report: WeeklyReport) -> list[str]:
    if not report["most_loaned"]:
        return []
    return [
        "",
        "<b>Am häufigsten verliehen</b>",
        *(
            f"{index}. {html.escape(short_title(stat['title']))} – {stat['loan_quota']:.0%}"
            for index, stat in enumerate(report["most_loaned"], start=1)
        ),
    ]


def _weekly_loans(report: WeeklyReport) -> list[str]:
    loans = report["loans"]
    if loans is None:  # loans unknown, see `WeeklyReport`
        return []
    lines = [
        f"• {html.escape(short_title(loan['title']))}"
        + (f" – bis {_short_date(loan['due_date'])}" if loan["due_date"] else "")
        for loan in loans
    ]
    return ["", f"<b>Ausgeliehen ({len(loans)})</b>", *(lines or ["– nichts –"])]


def _weekly_status(report: WeeklyReport) -> list[str]:
    lines = [
        "",
        "<b>Stand</b>",
        f"• Wunschliste: {report['wishlist_books']} Bücher, "
        f"{report['matched_books']} im Katalog gefunden",
    ]
    if report["open_isbns"]:
        isbns = "ISBN" if report["open_isbns"] == 1 else "ISBNs"
        lines.append(f"• Noch {report['open_isbns']} {isbns} zu suchen")
    runs = f"{report['runs']} Läufe"
    if report["runs_with_warnings"]:
        runs += f", {report['runs_with_warnings']} mit Warnungen"
    lines.append(f"• {runs} diese Woche")
    return lines


def format_weekly_report(report: WeeklyReport, *, second_owner: str | None = None) -> str:
    """Telegram HTML message of the weekly summary; empty sections are left out.
    Titles from the second wishlist name their owner (`second_owner`)."""
    start = datetime.date.fromisoformat(report["start"])
    end = datetime.date.fromisoformat(report["end"])
    lines = [
        f"<b>📊 Wochenbericht {start.strftime('%d.%m.')}–{end.strftime('%d.%m.%Y')}</b>",
        *_weekly_merkliste(report, second_owner),
        *_weekly_availability(report, second_owner),
        *_weekly_rare_chances(report, second_owner),
        *_weekly_most_loaned(report),
        *_weekly_loans(report),
        *_weekly_status(report),
    ]
    return "\n".join(lines)
