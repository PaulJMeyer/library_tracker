from __future__ import annotations

from typing import Literal, NotRequired, TypedDict

ReadoListType = Literal["wishlist", "second_wishlist", "tbr", "reading", "completed", "abandoned"]
CopyStatus = Literal["ausleihbar", "bestellbar", "entliehen", "bestellt", "unbekannt"]
OpenLibraryResolutionStatus = Literal["resolved", "not_found", "ambiguous", "failed"]
GoogleBooksResolutionStatus = Literal["found", "not_found", "ambiguous", "failed"]
EditionLanguage = Literal["de", "en"]
PrintStatus = Literal["confirmed", "unknown"]
LibraryIsbnCandidateSource = Literal[
    "reado",
    "openlibrary_confirmed",
    "openlibrary_unknown",
    "openlibrary_english",
    "dnb",
]


class Copy(TypedDict):
    media_number: str
    signature: str
    branch: str
    status_text: str
    status: CopyStatus
    due_date: str | None
    is_central: bool


class Item(TypedDict):
    title: str
    overall_status: CopyStatus
    copies: list[Copy]
    pages: NotRequired[int | None]


class Loan(TypedDict):
    title: str
    author: str
    media_number: str
    signature: str
    branch: str
    borrowed_since: str | None
    due_date: str | None
    renewal_note: str


class MemorizeEntry(TypedDict):
    uuid: str
    availability_link: str
    # Name of the entry's checkbox ("selectedMemListentries[3]"): a delete request
    # names the entry by this field, so it must match the entry's row on the page.
    field: NotRequired[str]


class MemorizePage(TypedDict):
    cur_pos: str
    cs_id: str
    display_type: str
    selected_memorize_list: str
    entries: list[MemorizeEntry]


class AvailabilitySnapshot(TypedDict):
    media_number: str
    checked_at: str
    status: str
    status_text: str
    due_date: str | None


class DailyCopyStatus(TypedDict):
    """Last known status of one copy on one day (UTC)."""

    title: str
    media_number: str
    branch: str
    day: str
    status: str


class LoanStatistic(TypedDict):
    """Loan quota of one Merkliste title, computed from the daily snapshots."""

    title: str
    copies: int
    days: int
    # Share of observed copy-days on which a copy was loaned or ordered.
    loan_quota: float
    # Share of observed days on which no copy could be borrowed or ordered.
    unavailable_quota: float
    first_day: str
    last_day: str
    available_on_last_day: bool


class ReadoListEntry(TypedDict):
    isbn13: str
    reado_url: str


class ReadoListSyncResult(TypedDict):
    new_entries: list[ReadoListEntry]
    removed_isbns: list[str]


class OpenLibraryResolution(TypedDict):
    isbn13: str
    status: OpenLibraryResolutionStatus
    work_key: str | None
    title: str | None
    error_message: str | None


class GoogleBooksIdentifier(TypedDict):
    type: str
    identifier: str


class GoogleBooksResolution(TypedDict):
    isbn13: str
    status: GoogleBooksResolutionStatus
    volume_id: str | None
    title: str | None
    authors: list[str]
    language: str | None
    publisher: str | None
    published_date: str | None
    identifiers: list[GoogleBooksIdentifier]
    error_message: str | None


class OpenLibraryEditionIdentifier(TypedDict):
    type: str
    identifier: str


class OpenLibraryEdition(TypedDict):
    edition_key: str
    work_key: str
    title: str
    languages: list[EditionLanguage]
    physical_format: str | None
    print_status: PrintStatus
    identifiers: list[OpenLibraryEditionIdentifier]


class LibraryIsbnCandidate(TypedDict):
    isbn: str
    source: LibraryIsbnCandidateSource


class LibraryMatchAttempt(LibraryIsbnCandidate):
    hit_count: int


class LibraryMatchResult(TypedDict):
    reado_isbn: str
    attempts: list[LibraryMatchAttempt]
    match: LibraryIsbnCandidate | None


class MatchReportRow(TypedDict):
    isbn13: str
    title: str
    metadata: str
    reason: str | None
    candidate_count: int
    searched_count: int
    match: LibraryIsbnCandidate | None
    memorize_status: str | None


MissingBookCategory = Literal["not_found", "searching", "ebook_only", "needs_review", "pending"]


class MissingBookRow(TypedDict):
    """An active wishlist book that is not on the Merkliste, and why (`missing-books`)."""

    isbn13: str
    title: str
    authors: list[str]
    lists: frozenset[str]
    category: MissingBookCategory
    candidate_count: int
    searched_count: int
    reason: str | None


class MerklisteEntry(TypedDict):
    title: str
    uuid: str
    page: MemorizePage
    # Copy numbers of the catalog record (same record = same edition).
    media_numbers: NotRequired[list[str]]
    # Every copy is an e-book of the online branch: such entries are removed.
    ebook: NotRequired[bool]
    # Page count from the title page (None if unknown).
    pages: NotRequired[int | None]


class ScrapeResult(TypedDict):
    total_entries: int
    all_titles: list[str]
    entries: list[MerklisteEntry]
    items: list[Item]
    loans: list[Loan]


class SyncRun(TypedDict):
    started_at: str
    # None: the run did not finish (crash or cancelled job).
    finished_at: str | None
    warnings: list[str]


class DatabaseStatus(TypedDict):
    # Active books per configured READO list.
    lists: dict[str, int]
    wishlist_books: int
    matched_books: int
    catalog_editions: int
    searched_isbns: int
    catalog_hits: int
    # Known ISBNs of wishlist books that were never searched in the catalog.
    open_isbns: int
    books_with_open_isbns: int
    merkliste_checked_at: str | None
    telegram_sent_at: str | None
    last_run: SyncRun | None


class WeeklyLoan(TypedDict):
    title: str
    due_date: str | None


class WeeklyReport(TypedDict):
    """Content of the weekly Telegram summary (`services/weekly_report.py`)."""

    # First and last day of the week (the last day is the report day).
    start: str
    end: str
    new_wishlist_books: int
    added_titles: list[str]
    removed_titles: list[str]
    # Books with a free copy at the end of the week but not at its start, and back.
    became_available: list[str]
    became_unavailable: list[str]
    # Those of `became_available` that are only free outside the Zentralbibliothek.
    orderable_only: list[str]
    most_loaned: list[LoanStatistic]
    # Usually unavailable books ("seltene Chance") that were free on a day of the week.
    rare_chances: list[str]
    # None: loans unknown (report built without reading the library account).
    loans: list[WeeklyLoan] | None
    wishlist_books: int
    matched_books: int
    open_isbns: int
    runs: int
    runs_with_warnings: int
    # Wishlists behind each book (`book_key_text`), for the owner labels.
    owners: dict[str, frozenset[str]]
