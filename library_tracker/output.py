from __future__ import annotations

import datetime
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
)
from library_tracker.titles import (
    book_key,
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


def _titles_by_status(items: list[Item]) -> dict[str, list[str]]:
    """Titles under Ausleihbar and Bestellbar, each book once."""
    merged = merge_duplicate_items(items)
    return {
        status: [item["title"] for item in merged if item["overall_status"] == status]
        for status in SUMMARY_STATUSES
    }


def format_status_summary(items: list[Item]) -> list[str]:
    lines: list[str] = []
    for status, titles in _titles_by_status(items).items():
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

    for status, titles in _titles_by_status(items).items():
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
    "other_title": "nicht hinzugefügt: anderes Buch derselben Reihe (Titelsuche) oder Graphic Novel/Kurzfassung",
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
