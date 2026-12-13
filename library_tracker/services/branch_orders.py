"""Free branch orders ("Bestellung") from Telegram, always with a confirmation step.

Flow (each step is one run of the private runner's command workflow, started by a
Telegram button through the Cloudflare Worker):

1. ``order-list``: the Bestellbar books from the last daily run, one button each
   (``ob:<copy number>``).
2. ``order-preview <copy number>``: log in with the pickup library, open the book's
   Merkliste entry, check that the OPAC offers the free order ("doBestellung", state
   "bestellbar"), open the order page *without sending it* and show what the
   library shows, with a confirm button (``ok:<copy number>:<time>``) and a cancel
   button. The Worker ignores confirm buttons older than 30 minutes.
3. ``order <copy number> --confirm``: repeat every check of step 2 and only then
   send the confirmation form; report the OPAC's answer.

A paid reservation ("Vormerkung", 1 Euro) is never sent: a book that is loaned
everywhere only offers "doVormerkung" and is refused in step 2 and 3, and the
library client refuses every link or form that mentions a reservation or a fee.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass

from library_tracker.clients.library import LibraryClient, LibraryClientError, pickup_start_url
from library_tracker.logging_config import get_logger
from library_tracker.models import Copy, CopyStatus
from library_tracker.parsers.branch_order import (
    OrderForm,
    OrderPageError,
    describe_form,
    parse_availability_action,
    parse_availability_tab_url,
    parse_order_form,
    parse_order_result,
)
from library_tracker.parsers.library import (
    classify_item,
    is_ebook_only,
    is_orderable,
    parse_availability_page,
)
from library_tracker.telegram_messages import short_title

_logger = get_logger("orders")

CHECK_PREFIX = "ob"
CONFIRM_PREFIX = "ok"
CANCEL_DATA = "x"


class OrderRefused(RuntimeError):
    """The order was not sent; the message says why (shown in Telegram)."""


@dataclass(frozen=True)
class OrderableBook:
    title: str
    media_number: str


@dataclass(frozen=True)
class OrderPreview:
    title: str
    media_number: str
    form: OrderForm


@dataclass(frozen=True)
class PlacedOrder:
    title: str
    ok: bool
    message: str


def check_data(media_number: str) -> str:
    return f"{CHECK_PREFIX}:{media_number}"


def confirm_data(media_number: str, now: float | None = None) -> str:
    """Confirm button data with the creation minute (base 36), so the Worker can
    ignore old confirm buttons."""
    minute = int((time.time() if now is None else now) // 60)
    return f"{CONFIRM_PREFIX}:{media_number}:{_base36(minute)}"


def _base36(number: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    text = ""
    while True:
        number, remainder = divmod(number, 36)
        text = digits[remainder] + text
        if number == 0:
            return text


def valid_media_number(value: str) -> bool:
    return value.isdigit() and 4 <= len(value) <= 20


# --- Step 1: Bestellbar books from the database ------------------------------


def get_orderable_books(connection: sqlite3.Connection) -> list[OrderableBook]:
    """Books that were Bestellbar in the last daily run (latest snapshot per copy of
    every copy seen in that run), one entry per title, sorted by title."""
    rows = connection.execute(
        """
        WITH last_run AS (SELECT MAX(last_seen_at) AS seen FROM copies),
        latest AS (
            SELECT media_number, status, status_text, due_date,
                   ROW_NUMBER() OVER (
                       PARTITION BY media_number ORDER BY checked_at DESC, id DESC
                   ) AS position
            FROM availability_snapshots
        )
        SELECT copies.title, copies.media_number, copies.signature, copies.branch,
               copies.is_central, latest.status, latest.status_text, latest.due_date
        FROM copies
        JOIN last_run ON copies.last_seen_at = last_run.seen
        JOIN latest ON latest.media_number = copies.media_number AND latest.position = 1
        ORDER BY copies.title, copies.media_number
        """
    ).fetchall()
    by_title: dict[str, list[Copy]] = {}
    for title, media_number, signature, branch, is_central, status, status_text, due in rows:
        by_title.setdefault(str(title), []).append(
            {
                "media_number": str(media_number),
                "signature": str(signature),
                "branch": str(branch),
                "status_text": str(status_text),
                "status": _copy_status(str(status)),
                "due_date": due,
                "is_central": bool(is_central),
            }
        )
    books: list[OrderableBook] = []
    seen: set[str] = set()
    for title, copies in sorted(by_title.items(), key=lambda pair: short_title(pair[0]).lower()):
        if is_ebook_only(copies) or classify_item(copies) != "bestellbar":
            continue
        label = short_title(title)
        if label in seen:
            continue
        seen.add(label)
        orderable = next(copy for copy in copies if is_orderable(copy))
        books.append(OrderableBook(title=title, media_number=orderable["media_number"]))
    return books


def _copy_status(status: str) -> CopyStatus:
    known: tuple[CopyStatus, ...] = ("ausleihbar", "bestellbar", "entliehen", "bestellt")
    return next((value for value in known if value == status), "unbekannt")


# --- Step 2 and 3: the live OPAC ---------------------------------------------


def login_for_orders(pickup: str) -> LibraryClient:
    return LibraryClient.login(start_url=pickup_start_url(pickup))


def find_order_link(client: LibraryClient, media_number: str) -> tuple[str, str]:
    """(title, free order URL) of the Merkliste entry that holds this copy.

    Raises OrderRefused when the entry is gone, the book is not Bestellbar right now
    or the OPAC offers only a (paid) reservation."""
    for page in client.get_all_memorize_pages():
        for entry in page["entries"]:
            details_html, copies_html = client.get_availability_pages(entry["availability_link"])
            item = parse_availability_page(copies_html)
            if media_number not in {copy["media_number"] for copy in item["copies"]}:
                continue
            title = item["title"]
            status = item["overall_status"]
            if status == "ausleihbar":
                raise OrderRefused(
                    f"„{short_title(title)}“ ist gerade in der Zentralbibliothek ausleihbar, "
                    "eine Bestellung ist nicht nötig."
                )
            if status == "bestellt":
                raise OrderRefused(f"„{short_title(title)}“ ist schon bestellt.")
            if status != "bestellbar":
                raise OrderRefused(
                    f"„{short_title(title)}“ hat gerade kein freies Exemplar in einer "
                    "Zweigstelle. Möglich wäre nur eine Vormerkung (1 €), die "
                    "library-tracker nie auslöst."
                )
            tab_url = parse_availability_tab_url(
                details_html, entry["availability_link"]
            ) or parse_availability_tab_url(copies_html, entry["availability_link"])
            if tab_url is None:
                raise OrderRefused("Die Bibliothek zeigt keinen Bestell-Reiter.")
            tab_html, tab_page_url = client.get_page(tab_url)
            action = parse_availability_action(tab_html, tab_page_url)
            if action.is_reservation:
                raise OrderRefused(
                    f"Die Bibliothek bietet für „{short_title(title)}“ nur eine "
                    "Vormerkung (1 €) an. Nichts bestellt."
                )
            if not action.is_order or action.url is None:
                state = f" (Bibliothek: {action.state})" if action.state else ""
                raise OrderRefused(
                    f"Die Bibliothek bietet für „{short_title(title)}“ gerade keine "
                    f"kostenlose Bestellung an{state}."
                )
            return title, action.url
    raise OrderRefused("Das Buch ist nicht mehr auf der Merkliste.")


def _open_order_form(client: LibraryClient, media_number: str, pickup: str) -> OrderPreview:
    if not valid_media_number(media_number):
        raise OrderRefused("Ungültige Exemplarnummer.")
    title, order_url = find_order_link(client, media_number)
    html, page_url = client.open_order_page(order_url)
    try:
        form = parse_order_form(html, page_url, pickup)
    except OrderPageError as exc:
        # The structure (not the values) goes to the private Actions log, to adapt
        # the parser if the library changes the page.
        _logger.warning("Bestellseite nicht erkannt: %s\n%s", exc, describe_form(html))
        raise OrderRefused(f"Bestellseite nicht erkannt: {exc} Nichts bestellt.") from exc
    return OrderPreview(title=title, media_number=media_number, form=form)


def prepare_order(client: LibraryClient, media_number: str, pickup: str) -> OrderPreview:
    """Everything up to the confirmation page; sends nothing."""
    return _open_order_form(client, media_number, pickup)


def place_order(client: LibraryClient, media_number: str, pickup: str) -> PlacedOrder:
    """Repeat every check of prepare_order, then send the free order."""
    preview = _open_order_form(client, media_number, pickup)
    try:
        html = client.submit_order(preview.form)
    except LibraryClientError as exc:
        raise OrderRefused(f"{exc} Nichts bestellt.") from exc
    result = parse_order_result(html)
    if not result.ok:
        _logger.warning("Bestellung nicht bestätigt: %s", result.message)
    return PlacedOrder(title=preview.title, ok=result.ok, message=result.message)
