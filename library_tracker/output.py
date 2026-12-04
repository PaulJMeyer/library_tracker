from __future__ import annotations

import datetime
import html
import re
from pathlib import Path

from library_tracker.config import READO_LIST_LABELS
from library_tracker.models import (
    AvailabilitySnapshot,
    Copy,
    DatabaseStatus,
    Item,
    Loan,
    LoanStatistic,
    MatchReportRow,
    ScrapeResult,
    WeeklyReport,
)
from library_tracker.titles import (
    book_key,
    book_key_text,
    merkliste_title_key,
    strip_sort_markers,
)

STATUS_LABELS = {
    "ausleihbar": "Ausleihbar",
    "bestellbar": "Bestellbar",
    "entliehen": "Entliehen",
    "bestellt": "Bestellt",
    "unbekannt": "Unbekannt",
}
RESULTS_PATH = Path("results.md")
SUMMARY_STATUSES = ("ausleihbar", "bestellbar")
STATUS_RANK = {status: rank for rank, status in enumerate(STATUS_LABELS)}


def merge_duplicate_items(items: list[Item]) -> list[Item]:
    """Show a book once when several editions or copies of it are on the Merkliste.

    The merged entry takes the best status of its editions (Ausleihbar before
    Bestellbar), the title and page count of that edition, and the copies of all
    editions, so the overview lists every shelf or branch it can be fetched from.
    """
    groups: dict[tuple[str, tuple[str, ...]], list[Item]] = {}
    for item in items:
        groups.setdefault(book_key(item["title"]), []).append(item)

    merged: list[Item] = []
    for group in groups.values():
        if len(group) == 1:
            merged.append(group[0])
            continue
        best = min(group, key=lambda item: STATUS_RANK.get(item["overall_status"], 99))
        copies = best["copies"] + [c for item in group if item is not best for c in item["copies"]]
        merged_item: Item = {
            "title": best["title"],
            "overall_status": best["overall_status"],
            "copies": copies,
        }
        if "pages" in best:
            merged_item["pages"] = best["pages"]
        merged.append(merged_item)
    return merged


def format_copy_line(copy: Copy) -> str:
    line = f"{copy['branch']} | {copy['status_text']}"
    if copy["due_date"] and copy["due_date"] not in copy["status_text"]:
        line += f" (fällig bis {copy['due_date']})"
    return line


def format_status_summary(items: list[Item]) -> list[str]:
    items = merge_duplicate_items(items)
    lines: list[str] = []
    for status in SUMMARY_STATUSES:
        titles = [item["title"] for item in items if item["overall_status"] == status]
        lines.append(f"{STATUS_LABELS[status]} ({len(titles)}):")
        lines.extend(f"  - {title}" for title in titles)
        if not titles:
            lines.append("  - (keine)")
    return lines


def format_results_markdown(items: list[Item]) -> str:
    timestamp = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Merkliste – Verfügbarkeit",
        "",
        f"Zuletzt aktualisiert: {timestamp}",
        "",
        "## Übersicht",
        "",
    ]

    for status in SUMMARY_STATUSES:
        titles = [
            item["title"]
            for item in merge_duplicate_items(items)
            if item["overall_status"] == status
        ]
        lines.append(f"**{STATUS_LABELS[status]} ({len(titles)}):**")
        lines.extend(f"- {title}" for title in titles)
        if not titles:
            lines.append("- (keine)")
        lines.append("")

    lines.extend(["## Details", ""])
    for item in items:
        lines.append(f"## [{STATUS_LABELS[item['overall_status']]}] {item['title']}")
        lines.extend(f"- {format_copy_line(copy)}" for copy in item["copies"])
        lines.append("")
    return "\n".join(lines)


def write_results_markdown(items: list[Item], path: Path = RESULTS_PATH) -> None:
    path.write_text(format_results_markdown(items), encoding="utf-8")


def print_results_console(items: list[Item]) -> None:
    print("\n=== Übersicht ===")
    for line in format_status_summary(items):
        print(line)

    print("\n=== Details ===")
    for item in items:
        print(f"\n[{item['overall_status'].upper()}] {item['title']}")
        for copy in item["copies"]:
            print(f"  - {format_copy_line(copy)}")


def print_loans_console(loans: list[Loan]) -> None:
    print(f"\n=== Kontoübersicht: Ausgeliehene Medien ({len(loans)}) ===")
    for loan in loans:
        print(f"\n{loan['title']} ({loan['author']})")
        print(f"  {loan['signature']} | {loan['branch']}")
        print(
            f"  Ausgeliehen seit: {loan['borrowed_since'] or '?'} | "
            f"Fällig: {loan['due_date'] or '?'}"
        )
        print(f"  {loan['renewal_note']}")


def print_scrape_result(result: ScrapeResult) -> None:
    print(f"Gefundene Medien: {result['total_entries']}")
    print_results_console(result["items"])
    write_results_markdown(result["items"])
    print_loans_console(result["loans"])


def format_history_line(snapshot: AvailabilitySnapshot) -> str:
    due_suffix = f" | due: {snapshot['due_date']}" if snapshot["due_date"] else ""
    return (
        f"{snapshot['checked_at']} | {snapshot['status']} | {snapshot['status_text']}{due_suffix}"
    )


TELEGRAM_HEADINGS = {
    "ausleihbar": "Ausleihbar in der Zentralbibliothek",
    "bestellbar": "Bestellbar aus anderen Zweigstellen",
}
NEW_MARKER = "🆕"
RARE_MARKER = "⭐"
RARE_LEGEND = f"<i>{RARE_MARKER} seltene Chance: sonst meist nicht verfügbar</i>"
SUBTITLE_PATTERN = re.compile(r"\s*:.*$")


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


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


def short_title(title: str) -> str:
    """Title without sort markers and without a subtitle after ':'."""
    stripped = strip_sort_markers(title)
    return SUBTITLE_PATTERN.sub("", stripped) or stripped


def format_telegram_item(item: Item, *, new: bool = False, rare: bool = False) -> str:
    title = html.escape(short_title(item["title"]))
    marker = (f"{NEW_MARKER} " if new else "") + (f"{RARE_MARKER} " if rare else "")
    pages = f" · {item['pages']} S." if item.get("pages") else ""
    return f"• {marker}{title}{pages}"


def _page_sort_key(item: Item) -> tuple[int, int]:
    """Shortest books first, books without page count last."""
    pages = item.get("pages")
    return (0, pages) if pages else (1, 0)


def origin_label(owners: frozenset[str] | None, second_owner: str | None) -> str:
    """Whose wishlist a book comes from, e.g. ' (Alex)' or ' (du + Alex)'.

    Empty for books only on the own wishlist (or of unknown origin), so nothing
    changes without a second READO account."""
    if not owners or "second_wishlist" not in owners:
        return ""
    if "wishlist" in owners:
        return f" (du + {second_owner})" if second_owner else " (beide Wunschlisten)"
    return f" ({second_owner})" if second_owner else " (zweite Wunschliste)"


def _with_origin(
    title: str, owners: dict[str, frozenset[str]] | None, second_owner: str | None
) -> str:
    label = origin_label((owners or {}).get(book_key_text(title)), second_owner)
    return strip_sort_markers(title) + label


def _format_status_sections(
    items: list[Item],
    previous_books: set[str] | None = None,
    rare_books: set[str] | None = None,
) -> list[str]:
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


LOAN_REMINDER_DAYS = 3


def due_soon_loans(
    loans: list[Loan], today: datetime.date, days: int = LOAN_REMINDER_DAYS
) -> list[tuple[Loan, datetime.date]]:
    """Loans due within `days` days from `today` (overdue ones included), earliest first.
    Loans without a readable due date are skipped."""
    due: list[tuple[Loan, datetime.date]] = []
    for loan in loans:
        if not loan["due_date"]:
            continue
        try:
            due_date = datetime.datetime.strptime(loan["due_date"], "%d.%m.%Y").date()
        except ValueError:
            continue
        if (due_date - today).days <= days:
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
    owners: dict[str, frozenset[str]] | None = None,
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
    own_items = items
    second_items: list[Item] = []
    if second_wishlist_titles is not None:
        second = {merkliste_title_key(title) for title in second_wishlist_titles}
        own = {merkliste_title_key(title) for title in own_wishlist_titles or []}
        # Books on both wishlists are listed in both sections.
        own_items = [
            item
            for item in items
            if merkliste_title_key(item["title"]) in own
            or merkliste_title_key(item["title"]) not in second
        ]
        second_items = [item for item in items if merkliste_title_key(item["title"]) in second]
    lines.extend(_format_status_sections(own_items, previous_books, rare_books))
    if second_wishlist_titles is not None:
        lines.extend(["", f"<b>{html.escape(second_wishlist_heading)}</b>"])
        lines.extend(_format_status_sections(second_items, previous_books, rare_books))
    if any(line.startswith("• ") and f"{RARE_MARKER} " in line for line in lines):
        lines.extend(["", RARE_LEGEND])
    for heading, titles in (
        ("Neu auf der Merkliste", added_titles),
        ("Von der Merkliste entfernt", removed_titles),
        ("Bitte prüfen, nicht hinzugefügt", review_titles),
    ):
        # Several editions of one book: listed once.
        unique = _unique([_with_origin(title, owners, second_owner) for title in titles or []])
        if unique:
            lines.extend(["", f"<b>{heading} ({len(unique)})</b>"])
            lines.extend(f"• {html.escape(title)}" for title in unique)
    if warnings:
        lines.extend(["", "⚠️ <i>" + html.escape("; ".join(warnings)) + "</i>"])
    return "\n".join(lines)


CANDIDATE_SOURCE_LABELS = {
    "reado": "READO-ISBN",
    "openlibrary_confirmed": "deutsche Druckausgabe",
    "openlibrary_unknown": "deutsche Ausgabe, Format unbekannt",
    "openlibrary_english": "englische Ausgabe",
    "dnb": "deutsche Druckausgabe laut DNB",
}


MEMORIZE_STATUS_LABELS = {
    "added": "von library-tracker hinzugefügt",
    "already_listed": "stand schon drauf",
    "failed": "Hinzufügen fehlgeschlagen, wird erneut versucht",
    "needs_review": "nicht hinzugefügt: Einzelband einer mehrbändigen Ausgabe, bitte prüfen",
    "ebook": "nicht hinzugefügt: nur als E-Book (Online-Zweigstelle)",
}


def format_match_report(rows: list[MatchReportRow]) -> str:
    lines = [f"Abgleich READO-Wunschliste: {len(rows)} Bücher", ""]
    for row in rows:
        lines.append(f"{row['isbn13']} | {strip_sort_markers(row['title'])}")
        lines.append(
            f"  Metadaten: {row['metadata']} | ISBN-Kandidaten: {row['candidate_count']}"
            f" | im Katalog geprüft: {row['searched_count']}"
        )
        if row["match"] is not None:
            source = CANDIDATE_SOURCE_LABELS.get(row["match"]["source"], row["match"]["source"])
            lines.append(f"  Katalog: gefunden mit {row['match']['isbn']} ({source})")
            if row["memorize_status"]:
                lines.append(
                    f"  Merkliste: {MEMORIZE_STATUS_LABELS.get(row['memorize_status'], row['memorize_status'])}"
                )
            else:
                lines.append("  Merkliste: noch nicht eingetragen (merkliste-add)")
        elif row["searched_count"] < row["candidate_count"]:
            lines.append(
                f"  Katalog: noch nicht gefunden, {row['candidate_count'] - row['searched_count']}"
                " ISBN(s) offen (match-books)"
            )
        else:
            lines.append("  Katalog: nicht gefunden")
        if row["reason"] and row["match"] is None:
            lines.append(f"  Hinweis: {row['reason']}")
        lines.append("")

    found = sum(row["match"] is not None for row in rows)
    pending = sum(
        row["match"] is None and row["searched_count"] < row["candidate_count"] for row in rows
    )
    lines.append("Zusammenfassung:")
    lines.append(f"  Im Katalog gefunden: {found}/{len(rows)}")
    if pending:
        lines.append(f"  Noch ISBNs offen: {pending} Bücher")
    reasons: dict[str, int] = {}
    for row in rows:
        if row["match"] is None and row["reason"]:
            reasons[row["reason"]] = reasons.get(row["reason"], 0) + 1
    for reason, count in sorted(reasons.items(), key=lambda item: -item[1]):
        lines.append(f"  {count}x {reason}")
    return "\n".join(lines)


def _local_time(timestamp: str | None) -> str:
    """ISO timestamp (stored in UTC) in the computer's local time, or "nie"."""
    if not timestamp:
        return "nie"
    return datetime.datetime.fromisoformat(timestamp).astimezone().strftime("%d.%m.%Y %H:%M")


def format_database_status(status: DatabaseStatus) -> str:
    lines = ["READO-Listen (aktive Bücher):"]
    if status["lists"]:
        for list_type, count in status["lists"].items():
            label = READO_LIST_LABELS.get(list_type, list_type)  # type: ignore[call-overload]
            lines.append(f"  {label}: {count}")
    else:
        lines.append("  noch keine Liste gelesen")
    lines += [
        "",
        f"Wunschlisten: {status['wishlist_books']} Bücher",
        f"  im Katalog gefunden: {status['matched_books']} ({status['catalog_editions']} Ausgaben)",
        f"  noch offene ISBNs: {status['open_isbns']} bei {status['books_with_open_isbns']} Büchern",
        f"Katalogsuche: {status['searched_isbns']} ISBNs gesucht, {status['catalog_hits']} Treffer",
        "",
    ]
    run = status["last_run"]
    if run is None:
        lines.append("Letzter Lauf: nie")
    elif run["finished_at"] is None:
        lines.append(f"Letzter Lauf: {_local_time(run['started_at'])}, nicht zu Ende gelaufen")
    else:
        result = f"{len(run['warnings'])} Warnung(en)" if run["warnings"] else "ohne Warnungen"
        lines.append(
            f"Letzter Lauf: {_local_time(run['started_at'])} bis {_local_time(run['finished_at'])}, {result}"
        )
        lines += [f"  - {warning}" for warning in run["warnings"]]
    lines.append(f"Merkliste zuletzt gelesen: {_local_time(status['merkliste_checked_at'])}")
    lines.append(f"Telegram zuletzt gesendet: {_local_time(status['telegram_sent_at'])}")

    return "\n".join(lines)


def format_loan_statistics(statistics: list[LoanStatistic], *, top: int | None = None) -> str:
    if not statistics:
        return "Noch keine Verfügbarkeitsdaten (erst nach dem ersten Lauf von scrape/sync)."
    shown = statistics[:top] if top else statistics
    lines = [
        f"Ausleihquote pro Titel ({len(shown)} von {len(statistics)} Titeln, höchste zuerst)",
        "Quote = Anteil der Exemplar-Tage verliehen/bestellt; "
        "nicht verfügbar = Anteil der Tage ohne freies Exemplar",
        "",
    ]
    for index, stat in enumerate(shown, start=1):
        today = "frei" if stat["available_on_last_day"] else "verliehen"
        lines.append(
            f"{index:>3}. {stat['loan_quota']:>4.0%} | nicht verfügbar {stat['unavailable_quota']:>4.0%}"
            f" | {stat['days']} Tag(e), {stat['copies']} Ex. | {stat['last_day']}: {today}"
            f" | {strip_sort_markers(stat['title'])}"
        )
    return "\n".join(lines)


ORDERABLE_SUFFIX = " (bestellbar)"


def _short_unique_titles(
    titles: list[str],
    owners: dict[str, frozenset[str]] | None = None,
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
        label = origin_label((owners or {}).get(key), second_owner)
        seen.setdefault(key, short_title(title) + suffix + label)
    return list(seen.values())


def _weekly_section(
    heading: str,
    titles: list[str],
    owners: dict[str, frozenset[str]] | None = None,
    second_owner: str | None = None,
    orderable: list[str] | None = None,
) -> list[str]:
    unique = _short_unique_titles(titles, owners, second_owner, orderable)
    if not unique:
        return []
    return [f"<i>{heading} ({len(unique)})</i>", *(f"• {html.escape(t)}" for t in unique)]


def _short_date(date: str) -> str:
    """'08.12.2026' -> '08.12.', like the daily loan reminder; other texts unchanged."""
    return date[:6] if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", date) else date


def format_weekly_report(report: WeeklyReport, *, second_owner: str | None = None) -> str:
    """Telegram HTML message of the weekly summary; empty sections are left out.
    Titles from the second wishlist name their owner (`second_owner`)."""
    owners = report["owners"]
    start = datetime.date.fromisoformat(report["start"])
    end = datetime.date.fromisoformat(report["end"])
    lines = [f"<b>📊 Wochenbericht {start.strftime('%d.%m.')}–{end.strftime('%d.%m.%Y')}</b>"]

    merkliste = [
        *_weekly_section("Neu auf der Merkliste", report["added_titles"], owners, second_owner),
        *_weekly_section(
            "Von der Merkliste entfernt", report["removed_titles"], owners, second_owner
        ),
    ]
    new_books = report["new_wishlist_books"]
    if new_books:
        books = "neues Buch" if new_books == 1 else "neue Bücher"
        merkliste.insert(0, f"• {new_books} {books} auf der Wunschliste")
    lines += ["", "<b>Merkliste</b>", *(merkliste or ["– keine Änderungen –"])]

    availability = [
        *_weekly_section(
            "Wieder ausleihbar oder bestellbar",
            report["became_available"],
            owners,
            second_owner,
            report["orderable_only"],
        ),
        *_weekly_section("Jetzt verliehen", report["became_unavailable"], owners, second_owner),
    ]
    lines += ["", "<b>Verfügbarkeit</b>", *(availability or ["– keine Änderungen –"])]

    if report["rare_chances"]:
        lines += ["", f"<b>{RARE_MARKER} Seltene Chancen der Woche</b>"]
        lines += [
            f"• {html.escape(t)}"
            for t in _short_unique_titles(report["rare_chances"], owners, second_owner)
        ]

    if report["most_loaned"]:
        lines += ["", "<b>Am häufigsten verliehen</b>"]
        lines += [
            f"{index}. {html.escape(short_title(stat['title']))} – {stat['loan_quota']:.0%}"
            for index, stat in enumerate(report["most_loaned"], start=1)
        ]

    if report["loans"] is not None:
        lines += ["", f"<b>Ausgeliehen ({len(report['loans'])})</b>"]
        lines += [
            f"• {html.escape(short_title(loan['title']))}"
            + (f" – bis {_short_date(loan['due_date'])}" if loan["due_date"] else "")
            for loan in report["loans"]
        ] or ["– nichts –"]

    runs = f"{report['runs']} Läufe"
    if report["runs_with_warnings"]:
        runs += f", {report['runs_with_warnings']} mit Warnungen"
    lines += [
        "",
        "<b>Stand</b>",
        f"• Wunschliste: {report['wishlist_books']} Bücher, "
        f"{report['matched_books']} im Katalog gefunden",
    ]
    if report["open_isbns"]:
        isbns = "ISBN" if report["open_isbns"] == 1 else "ISBNs"
        lines.append(f"• Noch {report['open_isbns']} {isbns} zu suchen")
    lines.append(f"• {runs} diese Woche")
    return "\n".join(lines)
