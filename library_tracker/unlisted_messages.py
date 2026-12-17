"""Telegram messages and buttons for Merkliste entries without a wishlist book (/alt).

Formatting only; the flow is described in services/unlisted_entries.py."""

from __future__ import annotations

import html
from datetime import datetime
from zoneinfo import ZoneInfo

from library_tracker.clients.telegram import Buttons
from library_tracker.config import LOCAL_TIMEZONE
from library_tracker.services.branch_orders import CANCEL_DATA
from library_tracker.services.unlisted_entries import (
    UnlistedEntry,
    UnlistedRemoval,
    remove_data,
)
from library_tracker.telegram_messages import short_title

HEADING = "🗂 <b>Merkliste ohne Wunschliste</b>"


def _since(last_reado_read: datetime | None) -> str:
    if last_reado_read is None:
        return ""
    return f", Wunschlisten vom {last_reado_read.astimezone(ZoneInfo(LOCAL_TIMEZONE)):%d.%m.}"


def _titles(entries: list[UnlistedEntry]) -> list[str]:
    return [f"• {html.escape(short_title(entry.title))}" for entry in entries]


def format_unlisted_list(
    entries: list[UnlistedEntry],
    last_reado_read: datetime | None,
    *,
    intro: str | None = None,
    live: bool = False,
    now: float | None = None,
) -> tuple[str, Buttons]:
    lines = [HEADING, ""]
    if intro:
        lines += [intro, ""]
    if not entries:
        lines.append(
            "Jeder Eintrag der Merkliste gehört zu einem Buch auf einer READO-Wunschliste."
        )
        return "\n".join(lines), []
    count = len(entries)
    lines += [
        f"{count} {'Eintrag gehört' if count == 1 else 'Einträge gehören'} zu keinem Buch "
        f"auf einer READO-Wunschliste (Stand: {'gerade gelesen' if live else 'letzter täglicher Lauf'}"
        f"{_since(last_reado_read)}):",
        "",
        *_titles(entries),
        "",
        "Behalten: das Buch auf deine READO-Wunschliste setzen, ab dem nächsten Lauf "
        "fehlt es hier. 🗑 entfernt alle genannten Einträge von der Merkliste "
        "(vorher wird die Merkliste noch einmal geprüft). Der Button gilt 30 Minuten.",
    ]
    buttons = [
        [
            (f"🗑 Alle {count} entfernen", remove_data(entries, now)),
            ("✖️ Abbrechen", CANCEL_DATA),
        ]
    ]
    return "\n".join(lines), buttons


def format_unlisted_removal(result: UnlistedRemoval) -> str:
    lines = [HEADING, ""]
    if result.removed:
        lines.append(f"🗑 Von der Merkliste entfernt ({len(result.removed)}):")
        lines += [f"• {html.escape(short_title(title))}" for title in result.removed]
    if result.failed:
        if result.removed:
            lines.append("")
        lines.append(f"⚠️ Nicht entfernt ({len(result.failed)}), bitte selbst löschen:")
        lines += [f"• {html.escape(short_title(title))}" for title in result.failed]
    if not result.removed and not result.failed:
        lines.append("Nichts zu entfernen.")
    return "\n".join(lines)


CHANGED_INTRO = (
    "⚠️ Die Merkliste oder die Wunschlisten haben sich seit der Liste geändert, "
    "deshalb wurde nichts entfernt. So sieht es jetzt aus:"
)


def format_unlisted_refused(reason: str) -> str:
    return f"⚠️ <b>Nichts entfernt.</b> {html.escape(reason)}"
