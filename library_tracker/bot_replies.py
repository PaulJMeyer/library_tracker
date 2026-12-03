"""Telegram replies to bot commands (/status, /top).

The commands arrive through the Cloudflare Worker in `cloudflare-worker/`, which
starts a workflow in the private runner; that workflow calls
`library-tracker status --telegram` or `library-tracker loan-stats --telegram`.
Formatting only, no network or database access."""

from __future__ import annotations

import html

from library_tracker.models import DatabaseStatus, LoanStatistic
from library_tracker.output import format_database_status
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
