import datetime
import json
import sqlite3
from typing import Any
from unittest.mock import Mock, patch

import pytest
import requests

from library_tracker.cli import main
from library_tracker.clients.library import (
    LibraryClient,
    LibraryClientError,
    pickup_start_url,
)
from library_tracker.clients.telegram import TelegramClient, inline_keyboard
from library_tracker.models import Copy, Item
from library_tracker.order_messages import (
    format_order_list,
    format_order_preview,
    format_order_result,
)
from library_tracker.parsers.branch_order import (
    OrderForm,
    OrderPageError,
    is_order_url,
    parse_availability_action,
    parse_availability_tab_url,
    parse_order_form,
    parse_order_result,
)
from library_tracker.repositories.availability import persist_items
from library_tracker.services import branch_orders
from library_tracker.services.branch_orders import (
    OrderableBook,
    OrderPreview,
    OrderRefused,
    PlacedOrder,
    confirm_data,
    get_orderable_books,
    place_order,
    prepare_order,
)

BASE = "https://opac.stabi-hb.de/webOPACClient/"
ORDER_LINK = (
    "/webOPACClient/availability.do?methodToCall=doBestellung&amp;katkey=1&amp;"
    "title=Testbuch&amp;context=hitlist"
)
RESERVATION_LINK = "/webOPACClient/availability.do?methodToCall=doVormerkung&amp;katkey=2"
TAB_MENU = (
    '<a href="/webOPACClient/singleHit.do?methodToCall=activateTab&amp;'
    'tab=showAvailabilityActive">Bestellung (kostenlos)/Vormerkung (1,- Euro)</a>'
)


def availability_tab(state: str, link: str | None) -> str:
    """Shape of the real 'Bestellung/Vormerkung' tab (December 2026)."""
    action = f'<a href="{link}" class="dbutton">ausw&auml;hlen</a>' if link else "&nbsp;"
    return f"""<html><body><main>{TAB_MENU}
    <div class="row border-bottom py-1"><div>Lokaler Bibliotheksbestand</div>
    <div><!-- START jsp/result/availabilitystate.jsp -->
    {state}
    <!-- END of jsp/result/availabilitystate.jsp --></div>
    <div><!-- START jsp/result/availabilityaction.jsp -->{action}
    <!-- END of jsp/result/availabilityaction.jsp --></div></div>
    </main><div id="right"><h2>Vormerkungen (kostenpflichtig)</h2>1 Euro</div></body></html>"""


def order_page(form_body: str, extra: str = "") -> str:
    return f"""<html><body><main>{TAB_MENU}<h2>Bestellung</h2>{extra}
    <form action="/webOPACClient/availability.do" method="post">
    <input type="hidden" name="methodToCall" value="requestItem">
    <input type="hidden" name="CSId" value="abc">
    {form_body}
    </form></main></body></html>"""


PICKUP_SELECT = """<select name="location">
<option value="61">Lesum</option><option value="10" selected>Zentralbibliothek</option>
</select>"""
SUBMIT = '<input type="submit" name="submitOrder" value="Bestellen">'
CANCEL = '<input type="submit" name="cancel" value="Abbrechen">'


# --- Parsers -------------------------------------------------------------------


def test_availability_action_tells_order_and_reservation_apart() -> None:
    order = parse_availability_action(availability_tab("bestellbar", ORDER_LINK), BASE)
    assert order.state == "bestellbar"
    assert order.is_order and not order.is_reservation
    assert order.url is not None and order.url.startswith(BASE + "availability.do?")

    reservation = parse_availability_action(
        availability_tab("entliehen (gesamte Vormerkungen: 0)", RESERVATION_LINK), BASE
    )
    assert reservation.is_reservation and not reservation.is_order

    nothing = parse_availability_action(
        availability_tab("Ein oder mehrere Exemplare … ausleihbar.", None), BASE
    )
    assert nothing.url is None and not nothing.is_order


def test_is_order_url_refuses_anything_with_a_reservation() -> None:
    assert is_order_url(BASE + "availability.do?methodToCall=doBestellung&katkey=1")
    assert not is_order_url(BASE + "availability.do?methodToCall=doVormerkung&katkey=1")
    assert not is_order_url(BASE + "availability.do?methodToCall=doBestellung&x=Vormerkung")
    assert not is_order_url(BASE + "singleHit.do?methodToCall=showHit")


def test_availability_tab_url_is_found_on_the_title_page() -> None:
    assert parse_availability_tab_url(f"<html>{TAB_MENU}</html>", BASE) == (
        BASE + "singleHit.do?methodToCall=activateTab&tab=showAvailabilityActive"
    )
    assert parse_availability_tab_url("<html></html>", BASE) is None


def test_order_form_picks_the_pickup_library_and_the_order_button() -> None:
    form = parse_order_form(order_page(PICKUP_SELECT + SUBMIT + CANCEL), BASE, "Zentralbibliothek")
    assert form.action == BASE + "availability.do"
    assert form.method == "post"
    assert form.fields == {
        "methodToCall": "requestItem",
        "CSId": "abc",
        "location": "10",
        "submitOrder": "Bestellen",
    }
    assert form.button == "Bestellen"
    assert form.pickup == "Zentralbibliothek"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (PICKUP_SELECT + SUBMIT + "<p>Vormerkgebühr: 1,- Euro</p>", "Vormerkung oder Kosten"),
        ('<select name="location"><option>Lesum</option></select>' + SUBMIT, "Abholort"),
        (PICKUP_SELECT + CANCEL, "genau einem"),
        (PICKUP_SELECT + SUBMIT + '<input type="submit" name="b" value="Senden">', "genau einem"),
    ],
)
def test_order_form_refuses_unclear_pages(body: str, message: str) -> None:
    with pytest.raises(OrderPageError, match=message):
        parse_order_form(order_page(body), BASE, "Zentralbibliothek")


def test_order_form_refuses_a_login_page_and_pages_without_a_form() -> None:
    login = '<main><form action="/webOPACClient/login.do"><input type="password" name="p"></form></main>'
    with pytest.raises(OrderPageError, match="Login"):
        parse_order_form(login, BASE, "Zentralbibliothek")
    with pytest.raises(OrderPageError, match="Keine Bestellmaske"):
        parse_order_form("<main><p>Fehler</p></main>", BASE, "Zentralbibliothek")


def test_order_result_needs_a_success_message() -> None:
    ok = parse_order_result(
        '<main><div class="alert">Die Bestellung wurde erfolgreich durchgeführt.</div></main>'
    )
    assert ok.ok and "erfolgreich" in ok.message
    failed = parse_order_result(
        '<main><div class="error">Bestellung nicht möglich: Medium bereits bestellt.</div></main>'
    )
    assert not failed.ok
    unclear = parse_order_result("<main><p>Merkliste</p></main>")
    assert not unclear.ok


# --- Library client guards --------------------------------------------------------


def test_pickup_start_url() -> None:
    assert pickup_start_url("Zentralbibliothek").endswith("start.do?Login=opacex10")
    with pytest.raises(LibraryClientError, match="Abholbibliothek"):
        pickup_start_url("Mond")


def test_client_never_opens_or_submits_a_reservation() -> None:
    session = Mock(spec=requests.Session)
    client = LibraryClient(session, "abc")
    with pytest.raises(LibraryClientError):
        client.open_order_page(BASE + "availability.do?methodToCall=doVormerkung&katkey=1")
    for form in (
        OrderForm(action=BASE + "availability.do?methodToCall=doVormerkung", method="post"),
        OrderForm(action=BASE + "availability.do", method="post", fields={"fee": "1 Euro"}),
    ):
        with pytest.raises(LibraryClientError):
            client.submit_order(form)
    session.get.assert_not_called()
    session.post.assert_not_called()


def test_login_starts_in_the_pickup_profile() -> None:
    login_page = Mock(text='<input name="CSId" value="abc">', status_code=200)
    logged_in = Mock(text="methodToCall=logout", status_code=200)
    session = Mock(spec=requests.Session)
    session.get.return_value = login_page
    session.post.return_value = logged_in
    with (
        patch("library_tracker.clients.library.requests.Session", return_value=session),
        patch.dict("os.environ", {"LIBRARY_USERNAME": "u", "LIBRARY_PASSWORD": "p"}),
    ):
        LibraryClient.login(start_url=pickup_start_url("Zentralbibliothek"))
    opened = [call.args[0] for call in session.get.call_args_list]
    assert len(opened) == 1 and opened[0].endswith("Login=opacex10")


# --- Service ------------------------------------------------------------------------


def copy(number: str, branch: str, status: str, *, central: bool = False) -> Copy:
    return {
        "media_number": number,
        "signature": "S",
        "branch": branch,
        "status_text": status,
        "status": status,  # type: ignore[typeddict-item]
        "due_date": None,
        "is_central": central,
    }


def item(title: str, copies: list[Copy], status: str) -> Item:
    return {"title": title, "overall_status": status, "copies": copies}  # type: ignore[typeddict-item]


ORDERABLE = item(
    "Testbuch : Roman",
    [
        copy("1001", "10-Zentralbibliothek", "entliehen", central=True),
        copy("1002", "61-Lesum", "ausleihbar"),
    ],
    "bestellbar",
)
LOANED = item("Verliehen", [copy("2001", "61-Lesum", "entliehen")], "entliehen")
CENTRAL = item(
    "Hier", [copy("3001", "10-Zentralbibliothek", "ausleihbar", central=True)], "ausleihbar"
)


def test_orderable_books_come_from_the_last_run(connection: sqlite3.Connection) -> None:
    old = datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC)
    new = datetime.datetime(2026, 12, 7, tzinfo=datetime.UTC)
    gone = item("Weg", [copy("4001", "61-Lesum", "ausleihbar")], "bestellbar")
    ebook = item("E-Buch", [copy("5001", "Online-Zweigstelle", "ausleihbar")], "bestellbar")
    persist_items(connection, [gone, ORDERABLE], checked_at=old)
    persist_items(connection, [ORDERABLE, LOANED, CENTRAL, ebook], checked_at=new)

    assert get_orderable_books(connection) == [
        OrderableBook(title="Testbuch : Roman", media_number="1002")
    ]


class FakeOpac:
    """Merkliste with one entry per item; records every request."""

    def __init__(self, items: list[Item], tab: str, page: str, answer: str = "") -> None:
        self.items = items
        self.tab = tab
        self.page = page
        self.answer = answer
        self.opened: list[str] = []
        self.submitted: list[OrderForm] = []

    def get_all_memorize_pages(self) -> list[dict[str, Any]]:
        entries = [
            {"uuid": str(i), "availability_link": f"{BASE}hit{i}"} for i in range(len(self.items))
        ]
        return [{"entries": entries}]

    def get_availability_pages(self, link: str) -> tuple[str, str]:
        return TAB_MENU, link

    def get_page(self, url: str) -> tuple[str, str]:
        return self.tab, url

    def open_order_page(self, url: str) -> tuple[str, str]:
        self.opened.append(url)
        return self.page, url

    def submit_order(self, form: OrderForm) -> str:
        self.submitted.append(form)
        return self.answer


def run(opac: FakeOpac, media_number: str, *, confirm: bool) -> Any:
    by_link = {f"{BASE}hit{i}": value for i, value in enumerate(opac.items)}
    with patch.object(branch_orders, "parse_availability_page", side_effect=by_link.__getitem__):
        action = place_order if confirm else prepare_order
        return action(opac, media_number, "Zentralbibliothek")  # type: ignore[arg-type]


GOOD_PAGE = order_page(PICKUP_SELECT + SUBMIT + CANCEL)
SUCCESS = '<main><div class="alert">Ihre Bestellung wurde erfolgreich durchgeführt.</div></main>'


def test_preview_opens_the_order_page_but_sends_nothing() -> None:
    opac = FakeOpac([LOANED, ORDERABLE], availability_tab("bestellbar", ORDER_LINK), GOOD_PAGE)
    preview = run(opac, "1002", confirm=False)
    assert preview.title == "Testbuch : Roman"
    assert preview.form.pickup == "Zentralbibliothek"
    assert len(opac.opened) == 1 and not opac.submitted


def test_order_sends_the_form_after_all_checks() -> None:
    opac = FakeOpac([ORDERABLE], availability_tab("bestellbar", ORDER_LINK), GOOD_PAGE, SUCCESS)
    placed = run(opac, "1002", confirm=True)
    assert placed.ok and "erfolgreich" in placed.message
    assert opac.submitted[0].fields["location"] == "10"


@pytest.mark.parametrize(
    ("items", "tab", "number", "message"),
    [
        ([LOANED], availability_tab("entliehen", RESERVATION_LINK), "2001", "Vormerkung"),
        (
            [ORDERABLE],
            availability_tab("entliehen", RESERVATION_LINK),
            "1002",
            "nur eine Vormerkung",
        ),
        ([ORDERABLE], availability_tab("x", None), "1002", "keine kostenlose Bestellung"),
        ([CENTRAL], availability_tab("x", None), "3001", "ausleihbar"),
        (
            [ORDERABLE],
            availability_tab("bestellbar", ORDER_LINK),
            "9999",
            "nicht mehr auf der Merkliste",
        ),
        ([ORDERABLE], availability_tab("bestellbar", ORDER_LINK), "12;3", "Ungültige"),
    ],
)
def test_order_is_refused_without_a_free_order(
    items: list[Item], tab: str, number: str, message: str
) -> None:
    opac = FakeOpac(items, tab, GOOD_PAGE, SUCCESS)
    with pytest.raises(OrderRefused, match=message):
        run(opac, number, confirm=True)
    assert not opac.submitted


def test_unknown_order_page_is_refused_and_not_sent() -> None:
    page = order_page(PICKUP_SELECT + SUBMIT, extra="")
    page = page.replace("requestItem", "Vormerkung")
    opac = FakeOpac([ORDERABLE], availability_tab("bestellbar", ORDER_LINK), page, SUCCESS)
    with pytest.raises(OrderRefused, match="nicht erkannt"):
        run(opac, "1002", confirm=True)
    assert not opac.submitted


# --- Telegram -----------------------------------------------------------------------


def test_order_list_has_one_button_per_book() -> None:
    text, buttons = format_order_list(
        [OrderableBook("¬Der Testbuch : Roman", "1002")], "Zentralbibliothek"
    )
    assert "kostenlos" in text and "Vormerkungen (1 €) löst es nie aus" in text
    assert buttons == [[("📦 Der Testbuch", "ob:1002")]]
    assert format_order_list([], "Zentralbibliothek") == (
        "📦 <b>Bestellen</b>\n\nGerade ist kein Buch bestellbar.",
        [],
    )


def test_order_preview_has_a_dated_confirm_and_a_cancel_button() -> None:
    form = OrderForm(action=BASE, method="post", button="Bestellen", pickup="Zentralbibliothek")
    now = 1_765_130_400.0
    text, buttons = format_order_preview(OrderPreview("Testbuch", "1002", form), "Z", now=now)
    assert "Kostenlos, keine Vormerkung" in text and "Zentralbibliothek" in text
    assert buttons == [
        [("✅ Ja, kostenlos bestellen", confirm_data("1002", now)), ("✖️ Abbrechen", "x")]
    ]
    assert int(confirm_data("1002", now).split(":")[2], 36) == int(now // 60)


def test_order_result_messages() -> None:
    assert "✅" in format_order_result(PlacedOrder("Testbuch", True, "erfolgreich"))
    assert "nachsehen" in format_order_result(PlacedOrder("Testbuch", False, "?"))


def test_buttons_are_sent_below_the_last_message_part() -> None:
    session = Mock(spec=requests.Session)
    session.post.return_value = Mock(status_code=200)
    TelegramClient("t", "42", session=session).send_message("Hi", buttons=[[("A", "ob:1234")]])
    markup = json.loads(session.post.call_args.kwargs["data"]["reply_markup"])
    assert markup == {"inline_keyboard": [[{"text": "A", "callback_data": "ob:1234"}]]}
    with pytest.raises(ValueError):
        inline_keyboard([[("A", "x" * 65)]])


def test_order_command_needs_confirm(capsys: pytest.CaptureFixture[str]) -> None:
    with patch("library_tracker.cli.place_order") as place:
        assert main(["order", "1002"]) == 2
    place.assert_not_called()
    assert "--confirm" in capsys.readouterr().out
