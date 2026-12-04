"""Telegram replies to bot commands (/status, /top, /fehlend).

The commands arrive through the Cloudflare Worker in `cloudflare-worker/`, which
starts a workflow in the private runner; that workflow calls
`library-tracker status --telegram`, `library-tracker loan-stats --telegram` or
`library-tracker missing-books --telegram`.
Formatting only, no network or database access."""

from __future__ import annotations

import html

from library_tracker.models import (
    DatabaseStatus,
    LoanStatistic,
    MissingBookCategory,
    MissingBookRow,
)
from library_tracker.output import format_database_status
from library_tracker.telegram_messages import origin_label
from library_tracker.titles import strip_sort_markers

DEFAULT_TOP = 10
MAX_TOP = 50


def format_status_reply(status: DatabaseStatus) -> str:
    """Same counts as the `status` command (no titles), as Telegram HTML."""
    return "📊 <b>Status</b>\n\n" + html.escape(format_database_status(status))


def format_top_reply(statistics: list[LoanStatistic], *, top: int = DEFAULT_TOP) -> str:
    """Compact, phone-friendly list of the most loaned Merkliste titles."""
    if not statistics:
        return "📈 Noch keine Verfügbarkeitsdaten. Die Liste füllt sich mit den täglichen Läufen."
    shown = statistics[:top]
    lines = [
        f"📈 <b>Top {len(shown)}: am häufigsten ausgeliehen</b>",
        f"<i>von {len(statistics)} Titeln, Quote = Anteil der Exemplar-Tage verliehen</i>",
        "",
    ]
    for index, stat in enumerate(shown, start=1):
        today = "✅ heute frei" if stat["available_on_last_day"] else "verliehen"
        lines.append(
            f"{index}. <b>{stat['loan_quota']:.0%}</b> "
            f"{html.escape(strip_sort_markers(stat['title']))} "
            f"({stat['copies']} Ex., {stat['days']} Tage, {today})"
        )
    return "\n".join(lines)


MISSING_SECTIONS: tuple[tuple[MissingBookCategory, str], ...] = (
    ("not_found", "❌ Nicht im Katalog gefunden"),
    ("ebook_only", "📱 Nur als E-Book (zählt nicht)"),
    ("needs_review", "🔎 Nur Einzelband gefunden, bitte prüfen"),
    ("searching", "⏳ Suche läuft noch"),
    ("pending", "⚠️ Gefunden, kommt mit dem nächsten Lauf auf die Merkliste"),
)


def format_missing_books(
    rows: list[MissingBookRow],
    *,
    wishlist_books: int,
    second_owner: str | None = None,
    markup: bool = True,
) -> str:
    """Wishlist books that are not on the Merkliste, grouped by reason, so they can be
    checked by hand in the catalog. `markup=False` gives plain text for the console."""
    escape = html.escape if markup else str

    def bold(text: str) -> str:
        return f"<b>{text}</b>" if markup else text

    def italic(text: str) -> str:
        return f"<i>{text}</i>" if markup else text

    if not rows:
        return f"✅ Alle {wishlist_books} Wunschlisten-Bücher stehen auf der Merkliste."
    lines = [
        bold(f"🔍 Nicht auf der Merkliste: {len(rows)} von {wishlist_books} Wunschlisten-Büchern"),
        italic("Ohne Namen: deine Wunschliste. ISBN zum Nachsuchen im Katalog."),
    ]
    for category, heading in MISSING_SECTIONS:
        books = [row for row in rows if row["category"] == category]
        if not books:
            continue
        lines += ["", bold(f"{heading} ({len(books)}):")]
        for row in books:
            author = (
                f" – {strip_sort_markers(', '.join(row['authors'][:2]))}" if row["authors"] else ""
            )
            owner = origin_label(row["lists"], second_owner)
            lines.append(f"• {escape(row['title'] + author + owner)}")
            details = [f"ISBN {row['isbn13']}"]
            if category in {"not_found", "searching"}:
                details.append(f"{row['searched_count']}/{row['candidate_count']} ISBNs gesucht")
                if row["reason"]:
                    details.append(row["reason"])
            lines.append("  " + italic(escape(" · ".join(details))))
    return "\n".join(lines)
