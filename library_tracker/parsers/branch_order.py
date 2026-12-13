"""Parsing of the OPAC pages for a free branch order ("Bestellung").

The Bremen OPAC shows both actions under one tab, "Bestellung (kostenlos)/Vormerkung
(1,- Euro)", and both buttons are labelled "auswählen". Only the link target tells
them apart:

- ``availability.do?methodToCall=doBestellung`` — free order of a copy that is free
  in another branch (state "bestellbar"),
- ``availability.do?methodToCall=doVormerkung`` — paid reservation of a loaned copy.

Opening the doBestellung link in a logged-in session places the order at once
(seen on 2026-12-13: the check step opened it and the book was ordered; the page
then only shows an "OK" button). So that link is only opened after the confirm
button, and nothing on the page that follows is ever submitted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from library_tracker.parsers.library import clean_text

ORDER_ACTION = "methodToCall=doBestellung"
# Words that must never appear in an order link or in the order form: they belong
# to the paid reservation. The tab label "Bestellung (kostenlos)/Vormerkung (1,- Euro)"
# is outside the form and therefore not checked.
FORBIDDEN_WORDS = ("vormerk", "euro", "€", "kostenpflichtig", "gebühr", "reserv")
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
