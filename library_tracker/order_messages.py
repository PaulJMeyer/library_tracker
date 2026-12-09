"""Telegram messages and buttons for free branch orders (/bestellen).

Formatting only; the flow is described in services/branch_orders.py."""

from __future__ import annotations

import html

from library_tracker.clients.telegram import Buttons
from library_tracker.services.branch_orders import (
    CANCEL_DATA,
    OrderableBook,
    OrderPreview,
    PlacedOrder,
    check_data,
    confirm_data,
)
from library_tracker.telegram_messages import short_title

MAX_BUTTON_LABEL = 40
FREE_NOTE = "Kostenlos, keine Vormerkung."


def _label(title: str) -> str:
    text = short_title(title)
    return text if len(text) <= MAX_BUTTON_LABEL else text[: MAX_BUTTON_LABEL - 1] + "…"


def format_order_list(books: list[OrderableBook], pickup: str) -> tuple[str, Buttons]:
    if not books:
        return "📦 <b>Bestellen</b>\n\nGerade ist kein Buch bestellbar.", []
    text = (
        "📦 <b>Bestellen</b>\n\n"
        f"Diese Bücher sind in einer Zweigstelle frei und können kostenlos in die "
        f"{html.escape(pickup)} bestellt werden (Stand: letzter täglicher Lauf). "
        "Tippe auf ein Buch: library-tracker prüft die Bestellung bei der Bibliothek "
        "und fragt dann noch einmal nach. Vormerkungen (1 €) löst es nie aus."
    )
    buttons = [[(f"📦 {_label(book.title)}", check_data(book.media_number))] for book in books]
    return text, buttons


def format_order_preview(
    preview: OrderPreview, pickup: str, *, now: float | None = None
) -> tuple[str, Buttons]:
    form = preview.form
    lines = [
        "📦 <b>Bestellung bestätigen</b>",
        "",
        f"<b>{html.escape(short_title(preview.title))}</b>",
        f"Abholung: {html.escape(form.pickup or pickup)}",
        f"{FREE_NOTE} Der Button gilt 30 Minuten.",
    ]
    if form.button:
        lines.append(f"<i>(Bibliothek: „{html.escape(form.button)}“)</i>")
    buttons = [
        [
            ("✅ Ja, kostenlos bestellen", confirm_data(preview.media_number, now)),
            ("✖️ Abbrechen", CANCEL_DATA),
        ]
    ]
    return "\n".join(lines), buttons


def format_order_result(order: PlacedOrder) -> str:
    title = html.escape(short_title(order.title))
    message = html.escape(order.message)
    if order.ok:
        return f"✅ <b>Bestellt:</b> {title}\nDie Bibliothek meldet: {message}"
    return (
        f"⚠️ <b>Bestellung unklar:</b> {title}\n"
        f"Die Bibliothek meldet: {message}\n"
        "Bitte im Konto der Bibliothek nachsehen."
    )


def format_order_refused(reason: str) -> str:
    return f"⚠️ <b>Nicht bestellt.</b> {html.escape(reason)}"
