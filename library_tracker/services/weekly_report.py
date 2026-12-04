"""Weekly Telegram summary: what changed on the Merkliste and in availability.

Built only from the database (plus the current loans when the daily run has read
the library account), so it costs no extra requests."""

from __future__ import annotations

import datetime
import sqlite3
from collections import defaultdict
from collections.abc import Iterable

from library_tracker.config import rare_chance_settings
from library_tracker.models import DailyCopyStatus, Loan, LoanStatistic, WeeklyLoan, WeeklyReport
from library_tracker.parsers.library import CENTRAL_BRANCH_KEYWORD
from library_tracker.repositories.availability import get_daily_copy_statuses
from library_tracker.repositories.library_matches import get_wishlist_owners
from library_tracker.repositories.status import get_database_status
from library_tracker.repositories.weekly_reports import (
    count_new_wishlist_books_since,
    count_sync_runs_since,
    get_added_titles_since,
    get_removed_titles_since,
)
from library_tracker.services.loan_statistics import (
    FREE_STATUSES,
    compute_loan_statistics,
    counts_for_loan_quota,
    rare_chance_books,
)
from library_tracker.titles import book_key_text

WEEK_DAYS = 7
MOST_LOANED_COUNT = 3


def report_week(day: datetime.date) -> str:
    """ISO week of a day, e.g. '2026-W49'."""
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def weekly_report_due(
    last_report: tuple[str, str] | None, today: datetime.date, weekday: int
) -> bool:
    """Whether the daily run should send the weekly report today.

    `weekday` is the ISO weekday of the report (7 = Sunday, 0 = never). The very
    first report is sent on the next run. A report day without a run (GitHub or
    the library failed) is caught up on the next run. At most one report a day;
    `last_report[1]` is the local time it was sent."""
    if weekday == 0:
        return False
    if last_report is None:
        return True
    sent_day = datetime.date.fromisoformat(last_report[1][:10])
    if sent_day >= today:
        return False
    return today.isoweekday() == weekday or (today - sent_day).days > WEEK_DAYS


def _free_by_book_and_day(
    rows: Iterable[DailyCopyStatus],
) -> tuple[dict[str, dict[str, bool]], dict[str, str]]:
    """Per book (`book_key_text`): day -> any copy free; plus a title per book."""
    free: dict[str, dict[str, bool]] = defaultdict(dict)
    titles: dict[str, str] = {}
    for row in rows:
        if not counts_for_loan_quota(row):
            continue
        key = book_key_text(row["title"])
        titles.setdefault(key, row["title"])
        free[key][row["day"]] = free[key].get(row["day"], False) or row["status"] in FREE_STATUSES
    return free, titles


def availability_changes(
    rows: list[DailyCopyStatus], start: datetime.date, today: datetime.date
) -> tuple[list[str], list[str]]:
    """Books free today but not on the last day before `start`, and the other way
    round. Books not seen today (no longer on the Merkliste) or not seen before
    `start` (new this week) are left out."""
    free, titles = _free_by_book_and_day(rows)
    became_available: list[str] = []
    became_unavailable: list[str] = []
    for key, days in free.items():
        before = [day for day in days if day < start.isoformat()]
        if today.isoformat() not in days or not before:
            continue
        was_free, is_free = days[max(before)], days[today.isoformat()]
        if is_free and not was_free:
            became_available.append(titles[key])
        elif was_free and not is_free:
            became_unavailable.append(titles[key])
    return sorted(became_available), sorted(became_unavailable)


def orderable_only(rows: list[DailyCopyStatus], titles: list[str], day: datetime.date) -> list[str]:
    """Those of `titles` that are free on `day` only outside the Zentralbibliothek,
    i.e. "Bestellbar" in the daily overview, not "Ausleihbar"."""
    central = {
        book_key_text(row["title"])
        for row in rows
        if row["day"] == day.isoformat()
        and row["status"] == "ausleihbar"
        and CENTRAL_BRANCH_KEYWORD in row["branch"]
        and counts_for_loan_quota(row)
    }
    return [title for title in titles if book_key_text(title) not in central]


def most_loaned_books(
    rows: list[DailyCopyStatus], since: str, count: int = MOST_LOANED_COUNT
) -> list[LoanStatistic]:
    """Books with the highest loan quota over all observed days (loans usually last
    several weeks, so one week alone would show many books at 100 %).

    All editions of a book count together, under the title seen first, so a book is
    listed once. Only books still observed this week, with at least a week of data."""
    first_title: dict[str, str] = {}
    by_book: list[DailyCopyStatus] = []
    for row in rows:
        title = first_title.setdefault(book_key_text(row["title"]), row["title"])
        by_book.append({**row, "title": title})
    return [
        stat
        for stat in compute_loan_statistics(by_book, min_days=WEEK_DAYS)
        if stat["last_day"] >= since and stat["loan_quota"] > 0
    ][:count]


def rare_chances_of_week(
    rows: list[DailyCopyStatus],
    start: datetime.date,
    today: datetime.date,
    *,
    min_days: int,
    min_unavailable_quota: float,
) -> list[str]:
    """Usually unavailable books that had a free copy on at least one day of the week."""
    rare = rare_chance_books(
        rows, today, min_days=min_days, min_unavailable_quota=min_unavailable_quota
    )
    free, titles = _free_by_book_and_day(rows)
    return sorted(
        titles[key]
        for key in rare
        if any(is_free for day, is_free in free.get(key, {}).items() if day >= start.isoformat())
    )


def _weekly_loans(loans: list[Loan]) -> list[WeeklyLoan]:
    def due(loan: Loan) -> tuple[int, str]:
        try:
            parsed = datetime.datetime.strptime(loan["due_date"] or "", "%d.%m.%Y").date()
        except ValueError:
            return (1, "")
        return (0, parsed.isoformat())

    return [
        {"title": loan["title"], "due_date": loan["due_date"]} for loan in sorted(loans, key=due)
    ]


def build_weekly_report(
    connection: sqlite3.Connection,
    today: datetime.date,
    *,
    loans: list[Loan] | None = None,
) -> WeeklyReport:
    """Report for the seven days ending with `today`."""
    start = today - datetime.timedelta(days=WEEK_DAYS - 1)
    since = start.isoformat()
    rows = get_daily_copy_statuses(connection)
    became_available, became_unavailable = availability_changes(rows, start, today)
    min_days, min_quota = rare_chance_settings()
    most_loaned = most_loaned_books(rows, since)
    status = get_database_status(connection)
    runs, runs_with_warnings = count_sync_runs_since(connection, since)
    return {
        "start": since,
        "end": today.isoformat(),
        "new_wishlist_books": count_new_wishlist_books_since(connection, since),
        "added_titles": get_added_titles_since(connection, since),
        "removed_titles": get_removed_titles_since(connection, since),
        "became_available": became_available,
        "became_unavailable": became_unavailable,
        "orderable_only": orderable_only(rows, became_available, today),
        "most_loaned": most_loaned,
        "rare_chances": rare_chances_of_week(
            rows, start, today, min_days=min_days, min_unavailable_quota=min_quota
        ),
        "loans": None if loans is None else _weekly_loans(loans),
        "wishlist_books": status["wishlist_books"],
        "matched_books": status["matched_books"],
        "open_isbns": status["open_isbns"],
        "runs": runs,
        "runs_with_warnings": runs_with_warnings,
        "owners": get_wishlist_owners(connection),
    }
