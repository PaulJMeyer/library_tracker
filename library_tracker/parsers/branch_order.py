"""Parsing of the OPAC pages for a free branch order ("Bestellung").

The Bremen OPAC shows both actions under one tab, "Bestellung (kostenlos)/Vormerkung
(1,- Euro)", and both buttons are labelled "auswählen". Only the link target tells
them apart:

- ``availability.do?methodToCall=doBestellung`` — free order of a copy that is free
  in another branch (state "bestellbar"),
- ``availability.do?methodToCall=doVormerkung`` — paid reservation of a loaned copy.

Everything here is strict: a page that does not look exactly like a free order is
refused, and nothing is ever sent for a reservation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from library_tracker.parsers.library import clean_text

ORDER_ACTION = "methodToCall=doBestellung"
# Words that must never appear in an order link or in the order form: they belong
# to the paid reservation. The tab label "Bestellung (kostenlos)/Vormerkung (1,- Euro)"
# is outside the form and therefore not checked.
FORBIDDEN_WORDS = ("vormerk", "euro", "€", "kostenpflichtig", "gebühr", "reserv")
CANCEL_WORDS = ("abbrech", "zurück", "cancel", "back", "löschen")
SUCCESS_PATTERN = re.compile(
    r"erfolgreich|wurde[n]?\s+(?:\S+\s+){0,6}bestellt|bestellung\s+(?:\S+\s+){0,3}"
    r"(?:durchgeführt|ausgeführt|angenommen|gespeichert|eingegangen)",
    re.IGNORECASE,
)
FAILURE_PATTERN = re.compile(
    r"nicht möglich|nicht durchgeführt|fehler|bereits|abgelehnt|gesperrt|nicht erlaubt",
    re.IGNORECASE,
)
# The tab menu repeats on every page and mentions the paid reservation.
MENU_TEXT_PATTERN = re.compile(
    r"Menu Closed|Menu Open|Bestellung \(kostenlos\)/Vormerkung \(1,- Euro\)"
)


class OrderPageError(RuntimeError):
    """The OPAC page is not a free branch order; nothing may be submitted."""


@dataclass(frozen=True)
class AvailabilityAction:
    """State and action link on the 'Bestellung/Vormerkung' tab of one title."""

    state: str
    url: str | None

    @property
    def is_order(self) -> bool:
        return self.url is not None and is_order_url(self.url)

    @property
    def is_reservation(self) -> bool:
        return self.url is not None and "vormerk" in self.url.lower()


@dataclass(frozen=True)
class OrderForm:
    """The confirmation form of a free order, ready to submit."""

    action: str
    method: str
    fields: dict[str, str] = field(default_factory=dict)
    button: str = ""
    pickup: str | None = None
    text: str = ""


def contains_forbidden_word(text: str) -> bool:
    lowered = text.lower()
    return any(word in lowered for word in FORBIDDEN_WORDS)


def is_order_url(url: str) -> bool:
    """True only for the free order action, never for anything mentioning a reservation."""
    return ORDER_ACTION in url and not contains_forbidden_word(url)


def _attr(tag: Tag, name: str) -> str:
    value = tag.get(name, "")
    if isinstance(value, list):
        return " ".join(value)
    return str(value)


def _main(soup: BeautifulSoup) -> Tag:
    main = soup.find("main") or soup.find(id="middle") or soup.body or soup
    return main if isinstance(main, Tag) else soup


def main_text(html: str) -> str:
    """Visible text of the page's main column without the repeated tab menu."""
    soup = BeautifulSoup(html, "html.parser")
    main = _main(soup)
    for tag in main.find_all(["script", "style"]):
        tag.decompose()
    lines = [clean_text(line) for line in main.get_text("\n", strip=True).split("\n")]
    return "\n".join(line for line in lines if line and not MENU_TEXT_PATTERN.fullmatch(line))


def parse_availability_tab_url(html: str, page_url: str) -> str | None:
    """Absolute URL of the 'Bestellung (kostenlos)/Vormerkung' tab on a title page."""
    soup = BeautifulSoup(html, "html.parser")
    link = soup.find(
        "a",
        href=lambda href: (
            isinstance(href, str)
            and "methodToCall=activateTab" in href
            and "tab=showAvailability" in href
        ),
    )
    return urljoin(page_url, _attr(link, "href")) if isinstance(link, Tag) else None


def parse_availability_action(html: str, page_url: str) -> AvailabilityAction:
    """State text ("bestellbar", "entliehen (gesamte Vormerkungen: 0)", ...) and the
    action link of the availability tab."""
    soup = BeautifulSoup(html, "html.parser")
    main = _main(soup)
    link = main.find(
        "a",
        href=lambda href: isinstance(href, str) and "availability.do" in href,
    )
    url = urljoin(page_url, _attr(link, "href")) if isinstance(link, Tag) else None
    state = ""
    match = re.search(
        r"START jsp/result/availabilitystate\.jsp\s*-->(.*?)<!--\s*END", html, re.DOTALL
    )
    if match:
        state = clean_text(BeautifulSoup(match.group(1), "html.parser").get_text(" ", strip=True))
    return AvailabilityAction(state=state, url=url)


def _form_text(form: Tag) -> str:
    parts = [form.get_text(" ", strip=True), _attr(form, "action")]
    for element in form.find_all(["input", "button", "option"]):
        parts.extend([_attr(element, "name"), _attr(element, "value")])
        if element.name in ("button", "option"):
            parts.append(element.get_text(" ", strip=True))
    return " ".join(parts)


def _button_label(button: Tag) -> str:
    if button.name == "button":
        return clean_text(button.get_text(" ", strip=True)) or _attr(button, "value")
    return _attr(button, "value")


def _is_cancel(label: str, name: str) -> bool:
    text = f"{label} {name}".lower()
    return any(word in text for word in CANCEL_WORDS)


def _choose_pickup(select: Tag, pickup: str) -> tuple[str, str]:
    options = [option for option in select.find_all("option") if isinstance(option, Tag)]
    for option in options:
        label = clean_text(option.get_text(" ", strip=True))
        if pickup.lower() in label.lower():
            return _attr(option, "value") or label, label
    labels = ", ".join(clean_text(option.get_text(" ", strip=True)) for option in options)
    raise OrderPageError(f"Abholort '{pickup}' nicht wählbar (angeboten: {labels or 'nichts'}).")


def parse_order_form(html: str, page_url: str, pickup: str) -> OrderForm:
    """The confirmation form shown after following a free order link.

    Raises OrderPageError when the page is not clearly a free order: no form, a
    form that mentions a reservation or a fee, no submit button, or the pickup
    library is not on offer."""
    soup = BeautifulSoup(html, "html.parser")
    main = _main(soup)
    if main.find("input", attrs={"type": "password"}):
        raise OrderPageError("Die Bibliothek verlangt einen neuen Login.")
    candidates = []
    for form in main.find_all("form"):
        if not isinstance(form, Tag):
            continue
        action = _attr(form, "action")
        if "login.do" in action or "search.do" in action:
            continue
        candidates.append(form)
    if not candidates:
        raise OrderPageError("Keine Bestellmaske gefunden.")
    if len(candidates) > 1:
        raise OrderPageError(f"{len(candidates)} Formulare statt einer Bestellmaske gefunden.")
    form = candidates[0]
    if contains_forbidden_word(_form_text(form)):
        raise OrderPageError("Die Maske erwähnt eine Vormerkung oder Kosten.")

    fields: dict[str, str] = {}
    buttons: list[Tag] = []
    for element in form.find_all(["input", "button"]):
        if not isinstance(element, Tag):
            continue
        kind = _attr(element, "type").lower() or ("submit" if element.name == "button" else "text")
        name = _attr(element, "name")
        if kind in ("submit", "image"):
            buttons.append(element)
        elif kind in ("checkbox", "radio"):
            if element.has_attr("checked") and name:
                fields[name] = _attr(element, "value") or "on"
        elif name and kind not in ("button", "reset", "file", "password"):
            fields[name] = _attr(element, "value")

    pickup_label: str | None = None
    for select in form.find_all("select"):
        if not isinstance(select, Tag) or not _attr(select, "name"):
            continue
        value, label = _choose_pickup(select, pickup)
        fields[_attr(select, "name")] = value
        pickup_label = label

    submits = [
        button for button in buttons if not _is_cancel(_button_label(button), _attr(button, "name"))
    ]
    if len(submits) != 1:
        raise OrderPageError(f"{len(submits)} statt genau einem Bestell-Button gefunden.")
    button = submits[0]
    if _attr(button, "name"):
        fields[_attr(button, "name")] = _attr(button, "value")

    return OrderForm(
        action=urljoin(page_url, _attr(form, "action") or page_url),
        method=(_attr(form, "method") or "get").lower(),
        fields=fields,
        button=_button_label(button),
        pickup=pickup_label,
        text=main_text(html),
    )


def describe_form(html: str) -> str:
    """Structure of the forms in the main column (names, types, labels; no values of
    text fields), for the Actions log when a page was refused."""
    soup = BeautifulSoup(html, "html.parser")
    lines: list[str] = []
    for form in _main(soup).find_all("form"):
        if not isinstance(form, Tag):
            continue
        lines.append(f"form {(_attr(form, 'method') or 'get').upper()} {_attr(form, 'action')}")
        for element in form.find_all(["input", "button", "select"]):
            if not isinstance(element, Tag):
                continue
            kind = _attr(element, "type") or element.name
            label = ""
            if kind in ("submit", "button", "hidden", "image") or element.name == "button":
                label = _button_label(element) if kind != "hidden" else _attr(element, "value")
                if _attr(element, "name") == "CSId":
                    label = "…"  # session id
            elif element.name == "select":
                label = " | ".join(
                    clean_text(option.get_text(" ", strip=True))
                    for option in element.find_all("option")
                )
            lines.append(f"  {element.name}[{kind}] {_attr(element, 'name')} {label[:80]}".rstrip())
    return "\n".join(lines) or "(kein Formular)"


@dataclass(frozen=True)
class OrderResult:
    ok: bool
    message: str


def parse_order_result(html: str) -> OrderResult:
    """Success only when the OPAC says so in words and reports no failure."""
    text = main_text(html)
    message = _result_message(html) or text[:300]
    if FAILURE_PATTERN.search(message) or not SUCCESS_PATTERN.search(text):
        return OrderResult(ok=False, message=message)
    return OrderResult(ok=True, message=message)


def _result_message(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    main = _main(soup)
    for element in main.find_all(
        class_=lambda value: (
            bool(value)
            and any(
                word in str(value).lower()
                for word in ("alert", "error", "message", "textgruen", "textrot", "hinweis")
            )
        )
    ):
        text = clean_text(element.get_text(" ", strip=True))
        if text:
            return text
    return ""
