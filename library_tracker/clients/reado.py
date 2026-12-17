from __future__ import annotations

import re
from typing import cast
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup, Tag
from playwright.sync_api import Page, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from library_tracker.config import READO_BASE_URL
from library_tracker.models import ReadoListEntry, ReadoListType

# Headless Chromium announces itself as "HeadlessChrome", which some sites answer
# with an empty page or a bot check. A normal desktop user agent avoids that.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BOOK_LINK_TIMEOUT_MS = 45_000

LIST_PATH_PATTERN = re.compile(r"^/(?:de|en)/lists/[0-9a-f-]{36}$")
# Section headings on a public READO profile (shown in English in every language)
# and the list type they stand for. Other sections such as "Favorites" are ignored.
PROFILE_SECTION_LIST_TYPES: dict[str, ReadoListType] = {
    "wishlist": "wishlist",
    "stack": "tbr",
    "reading": "reading",
    "read": "completed",
    "abandoned": "abandoned",
    "dropped": "abandoned",
    "did not finish": "abandoned",
}
BOOK_PATH_PATTERN = re.compile(r"^/(?:de|en)/book/[^/?#]+/(?P<isbn>97[89]\d{10})/?$")
# What READO shows on a list without books. Only a page that loaded normally and
# says so counts as empty; anything else stays an error, because an empty list
# ends every membership of that list in the database.
EMPTY_LIST_PATTERN = re.compile(
    r"\b(?:noch\s+)?keine\s+b(?:ü|ue)cher\b"
    r"|\bliste\s+ist\s+(?:noch\s+)?leer\b"
    r"|(?<![\d.,])\b0\s+(?:b(?:ü|ue)cher|books)\b"
    r"|\bno\s+books\b"
    r"|\blist\s+is\s+(?:still\s+)?empty\b",
    re.IGNORECASE,
)


# Signs of the Cloudflare bot check ("Just a moment...") that READO answers
# automated requests with since December 2026 instead of the real page.
BOT_CHECK_TITLE_PATTERN = re.compile(r"^\s*(?:just a moment|einen moment)", re.IGNORECASE)
BOT_CHECK_HTML_MARKERS = ("challenges.cloudflare.com", "cf-chl", "_cf_chl_opt")


class ReadoError(RuntimeError):
    """Raised when a public READO list cannot be read reliably."""


class ReadoBlockedError(ReadoError):
    """READO answered with a bot check instead of the page; other pages will fail too."""


def looks_like_bot_check(status: int | None, title: str, html: str) -> bool:
    """True for the Cloudflare challenge page that READO shows to automated browsers."""
    if BOT_CHECK_TITLE_PATTERN.search(title):
        return True
    return status in {403, 429, 503} and any(marker in html for marker in BOT_CHECK_HTML_MARKERS)


def _raise_if_bot_check(page: Page, status: int | None) -> None:
    try:
        title, html = page.title(), page.content()
    except Exception:  # noqa: BLE001 - diagnosis only
        return
    if looks_like_bot_check(status, title, html):
        raise ReadoBlockedError(
            f"READO zeigt eine Cloudflare-Bot-Prüfung statt der Seite (HTTP {status})."
        )


def parse_book_href(href: str) -> ReadoListEntry | None:
    parsed = urlparse(urljoin(READO_BASE_URL, href))
    if parsed.scheme != "https" or parsed.netloc != "reado.app":
        return None

    match = BOOK_PATH_PATTERN.match(parsed.path)
    if match is None:
        return None

    return {
        "isbn13": match.group("isbn"),
        "reado_url": f"{READO_BASE_URL}{parsed.path}",
    }


def entries_from_hrefs(hrefs: list[str]) -> list[ReadoListEntry]:
    entries: dict[str, ReadoListEntry] = {}
    for href in hrefs:
        entry = parse_book_href(href)
        if entry is not None:
            entries.setdefault(entry["isbn13"], entry)
    return sorted(entries.values(), key=lambda entry: entry["isbn13"])


def _collect_entries(page: Page) -> list[ReadoListEntry]:
    hrefs = cast(
        list[str],
        page.locator('a[href*="/book/"]').evaluate_all(
            """
            elements => elements
                .map(element => element.getAttribute("href"))
                .filter(href => href !== null)
            """
        ),
    )
    return entries_from_hrefs(hrefs)


def _describe_url(url: str) -> str:
    """Path and query parameter names of the configured URL, without their values."""
    parsed = urlparse(url)
    names = sorted(parse_qs(parsed.query, keep_blank_values=True))
    return f"Pfad {parsed.path!r}, Parameter {names}"


def looks_like_empty_list(
    configured_url: str, final_url: str, status: int | None, body_text: str
) -> bool:
    """True only for a list page that loaded without a redirect and says it has no books."""
    if status is None or not 200 <= status < 300:
        return False
    if urlparse(final_url).path.rstrip("/") != urlparse(configured_url).path.rstrip("/"):
        return False
    return EMPTY_LIST_PATTERN.search(" ".join(body_text.split())) is not None


def _page_text(page: Page) -> str:
    try:
        return page.inner_text("body")
    except Exception:  # noqa: BLE001 - a page without text is not an empty list
        return ""


def _describe_page(page: Page, status: int | None) -> str:
    """Short diagnosis for the log: HTTP status, final path and page title."""
    try:
        title = page.title()[:80]
        body = " ".join(page.inner_text("body").split())[:120]
    except Exception:  # noqa: BLE001 - diagnosis only
        title, body = "?", ""
    return f"HTTP {status}, Seite {urlparse(page.url).path!r}, Titel {title!r}, Text {body!r}"


def read_list(
    list_url: str,
    *,
    headless: bool = False,
    max_scrolls: int = 120,
    stable_rounds: int = 4,
    scroll_wait_ms: int = 700,
) -> list[ReadoListEntry]:
    """Book entries of a public READO list.

    Returns an empty list only when READO itself says the list has no books;
    a page that did not load (no book links, redirect, error status) raises ReadoError,
    a Cloudflare bot check instead of the list raises ReadoBlockedError.
    """
    parsed = urlparse(list_url)
    if parsed.scheme != "https" or parsed.netloc not in {"reado.app", "www.reado.app"}:
        raise ReadoError(
            f"Expected a public https://reado.app/... list URL, got host {parsed.netloc!r}."
        )

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless, channel="chromium")
        page = browser.new_page(
            viewport={"width": 1280, "height": 900},
            user_agent=BROWSER_USER_AGENT,
            locale="de-DE",
        )
        try:
            response = page.goto(list_url, wait_until="domcontentloaded", timeout=45_000)
            try:
                page.wait_for_selector('a[href*="/book/"]', timeout=BOOK_LINK_TIMEOUT_MS)
            except PlaywrightTimeoutError as exc:
                status = response.status if response else None
                _raise_if_bot_check(page, status)
                if looks_like_empty_list(list_url, page.url, status, _page_text(page)):
                    return []
                raise ReadoError(
                    "No book links appeared on the READO list "
                    f"(configured: {_describe_url(list_url)}; "
                    f"{_describe_page(page, response.status if response else None)})."
                ) from exc

            previous_count = -1
            unchanged_rounds = 0
            entries: list[ReadoListEntry] = []

            for _ in range(max_scrolls):
                entries = _collect_entries(page)
                current_count = len(entries)
                if current_count == previous_count:
                    unchanged_rounds += 1
                else:
                    previous_count = current_count
                    unchanged_rounds = 0

                if unchanged_rounds >= stable_rounds:
                    break

                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.mouse.wheel(0, 8_000)
                page.wait_for_timeout(scroll_wait_ms)

            return entries
        finally:
            browser.close()


def parse_profile_lists(html: str) -> dict[ReadoListType, str]:
    """List URLs per list type from a public READO profile page.

    Each list is a section heading followed by an "Alle" link to the list.
    READO only shows lists that exist, so a missing type means there is no such list."""
    soup = BeautifulSoup(html, "html.parser")
    lists: dict[ReadoListType, str] = {}
    for heading in soup.find_all(["h2", "h3"]):
        list_type = PROFILE_SECTION_LIST_TYPES.get(" ".join(heading.get_text().split()).lower())
        if list_type is None or list_type in lists or not isinstance(heading.parent, Tag):
            continue
        for link in heading.parent.find_all("a", href=True):
            href = urljoin(READO_BASE_URL, str(link["href"]))
            if LIST_PATH_PATTERN.match(urlparse(href).path):
                lists[list_type] = href
                break
    return lists


def read_profile_lists(profile_url: str, *, headless: bool = True) -> dict[ReadoListType, str]:
    """Current list URLs of a public READO profile; raises ReadoError if it did not load."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless, channel="chromium")
        page = browser.new_page(user_agent=BROWSER_USER_AGENT, locale="de-DE")
        try:
            response = page.goto(profile_url, wait_until="domcontentloaded", timeout=45_000)
            status = response.status if response else None
            try:
                page.wait_for_selector('a[href*="/lists/"]', timeout=BOOK_LINK_TIMEOUT_MS)
            except PlaywrightTimeoutError as exc:
                _raise_if_bot_check(page, status)
                raise ReadoError(
                    f"No lists found on the READO profile ({_describe_page(page, status)})."
                ) from exc
            return parse_profile_lists(page.content())
        finally:
            browser.close()
