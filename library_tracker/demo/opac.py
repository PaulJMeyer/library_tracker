"""An offline stand-in for the Bremen OPAC, used by the demo mode.

It renders small HTML pages in the shape of the real catalog, so the demo runs the
same parsers and services as the daily run, only without network or accounts.
"""

from __future__ import annotations

import html
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import requests

from library_tracker.clients.library import LibraryClient, LibraryClientError
from library_tracker.config import LIBRARY_BASE_URL
from library_tracker.demo.sample_data import INITIAL_MERKLISTE, LOAN, RECORDS, DemoRecord
from library_tracker.isbn import normalize_isbn
from library_tracker.models import MemorizePage
from library_tracker.parsers.library import parse_catalog_hit_urls, parse_memorize_page

PAGE_SIZE = 10
OPAC = f"{LIBRARY_BASE_URL.rstrip('/')}/webOPACClient"


def _date(days: int, today: date) -> str:
    return (today + timedelta(days=days)).strftime("%d.%m.%Y")


def _identifier(url: str) -> str:
    values = parse_qs(urlparse(url).query).get("identifier")
    if not values:
        raise LibraryClientError(f"Demo-Katalog: unbekannte Adresse {url}")
    return values[0]


class DemoLibraryClient(LibraryClient):
    """Library client backed by the fictional records in `sample_data`."""

    def __init__(self, today: date | None = None) -> None:
        super().__init__(requests.Session(), cs_id="demo")
        self.today = today or date.today()
        self.records = {record.record_id: record for record in RECORDS}
        # Merkliste entries as (uuid, record id), in the order they were added.
        self.merkliste: list[tuple[str, str]] = []
        self._next_uuid = 1
        for record_id in INITIAL_MERKLISTE:
            self._memorize(record_id)
        self.actions: list[str] = []

    @classmethod
    def login(cls, *, start_url: str | None = None) -> LibraryClient:
        raise LibraryClientError("The demo catalog has no login; pass the demo client instead.")

    # -- Merkliste -------------------------------------------------------------------------

    def get_all_memorize_pages(self) -> list[MemorizePage]:
        pages: list[MemorizePage] = []
        for start in range(0, max(len(self.merkliste), 1), PAGE_SIZE):
            rows = self.merkliste[start : start + PAGE_SIZE]
            pages.append(parse_memorize_page(self._memorize_page_html(rows), start + 1))
        return [page for page in pages if page["entries"]]

    def get_availability_pages(self, availability_link: str) -> tuple[str, str]:
        record = self.records[_identifier(availability_link)]
        details = f"<html><body><h2>{html.escape(record.title)}</h2>"
        details += f"<div>Umfang</div><div>{record.pages} S.</div></body></html>"
        return details, self._record_html(record, memorize_link=False)

    def remove_entries(self, uuids: list[str]) -> bool:
        removed = [record_id for uuid, record_id in self.merkliste if uuid in uuids]
        self.merkliste = [(uuid, rid) for uuid, rid in self.merkliste if uuid not in uuids]
        self.actions.extend(f"entfernt: {self.records[rid].title}" for rid in removed)
        return True

    def add_to_memorize_list(self, memorize_url: str) -> None:
        # Same guard as the real client: only the free Merkliste link is ever followed.
        if "methodToCall=addToMemorizeList" not in memorize_url or "Vormerkung" in memorize_url:
            raise LibraryClientError("Refusing to call a non-Merkliste catalog action.")
        record_id = _identifier(memorize_url)
        self._memorize(record_id)
        self.actions.append(f"hinzugefügt: {self.records[record_id].title}")

    def get_account_page(self) -> str:
        return (
            '<div class="row border-bottom">'
            f'<span class="d-block">{LOAN.title}</span>'
            f'<span class="d-block">{LOAN.author}</span>'
            f'<span class="d-block">{LOAN.media_number}</span>'
            '<span class="d-block">/ Roman</span>'
            '<div class="col-md-3 d-none">'
            f"{_date(-LOAN.borrowed_days_ago, self.today)}<br>"
            f"{_date(LOAN.due_in_days, self.today)}<br>10-Zentralbibliothek"
            "</div></div>"
        )

    # -- Catalog ---------------------------------------------------------------------------

    def search_catalog_by_isbn(self, isbn: str) -> list[str]:
        wanted = normalize_isbn(isbn)
        links = "".join(
            f'<a href="{OPAC}/singleHit.do?methodToCall=showHit&identifier={record.record_id}">'
            f"{html.escape(record.title)}</a>"
            for record in RECORDS
            if record.isbn == wanted
        )
        return parse_catalog_hit_urls(f"<html><body>{links}</body></html>", f"{OPAC}/search.do")

    def get_page(self, url: str) -> tuple[str, str]:
        return self._record_html(self.records[_identifier(url)], memorize_link=True), url

    # -- HTML ------------------------------------------------------------------------------

    def _memorize(self, record_id: str) -> None:
        self.merkliste.append((f"demo-{self._next_uuid}", record_id))
        self._next_uuid += 1

    def _memorize_page_html(self, rows: list[tuple[str, str]]) -> str:
        form = (
            '<form id="MemorizeBean">'
            '<input name="selectedMemorizeList" value="1">'
            '<input name="displayType" value="1">'
            '<input name="CSId" value="demo"></form>'
        )
        entries = "".join(
            '<div class="row border-bottom">'
            f'<input type="checkbox" value="{uuid}">'
            f'<a href="/webOPACClient/memorizelist.do?methodToCall=runMemorizeAvailability'
            f'&identifier={record_id}">Verfügbarkeit</a></div>'
            for uuid, record_id in rows
        )
        return f"<html><body>{form}{entries}</body></html>"

    def _record_html(self, record: DemoRecord, *, memorize_link: bool) -> str:
        rows = []
        for copy in record.copies:
            if isinstance(copy.status, int):
                status = f"entliehen bis {_date(copy.status, self.today)}"
            else:
                status = copy.status
            rows.append(
                '<div class="row py-1">'
                f'<div class="col-12 col-md-2">{copy.media_number}</div>'
                f'<div class="col-12 col-md-2">{html.escape(copy.signature)}</div>'
                f'<div class="col-12 col-md-4">{html.escape(copy.branch)}</div>'
                f'<div class="col-12 col-md-4">{status}</div></div>'
            )
        link = (
            f'<a href="{OPAC}/singleHit.do?methodToCall=addToMemorizeList'
            f'&identifier={record.record_id}">in die Merkliste</a>'
            if memorize_link
            else ""
        )
        return (
            f"<html><body><h2>{html.escape(record.title)}</h2>{link}{''.join(rows)}</body></html>"
        )
