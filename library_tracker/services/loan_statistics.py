"""Loan quota per Merkliste title from the daily availability snapshots.

Used by `loan-stats`, the Telegram command `/top N` and the "seltene Chance" marker
(usually unavailable, free today)."""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Iterable

from library_tracker.config import rare_chance_settings
from library_tracker.database import open_database
from library_tracker.models import DailyCopyStatus, LoanStatistic
from library_tracker.parsers.library import NOT_LENDABLE_BRANCH_KEYWORDS
from library_tracker.repositories.availability import get_daily_copy_statuses
from library_tracker.titles import book_key_text

LOANED_STATUSES = frozenset({"entliehen", "bestellt"})
FREE_STATUSES = frozenset({"ausleihbar", "bestellbar"})


def counts_for_loan_quota(row: DailyCopyStatus) -> bool:
    """Only lendable copies with a known status (reference-only copies, the prison
    library and e-books are never loaned; 'unbekannt' says nothing)."""
    return row["status"] in LOANED_STATUSES | FREE_STATUSES and not any(
        keyword in row["branch"] for keyword in NOT_LENDABLE_BRANCH_KEYWORDS
    )


def compute_loan_statistics(
    rows: Iterable[DailyCopyStatus],
    *,
    min_days: int = 1,
) -> list[LoanStatistic]:
    """Group daily copy statuses by title.

    Sorted by loan quota, then by the share of days without any free copy,
    then by the number of observed days (more data first)."""
    by_title: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    copies_by_title: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        if not counts_for_loan_quota(row):
            continue
        by_title[row["title"]][row["day"]].append(row["status"])
        copies_by_title[row["title"]].add(row["media_number"])

    statistics: list[LoanStatistic] = []
    for title, days in by_title.items():
        if len(days) < min_days:
            continue
        copy_days = sum(len(statuses) for statuses in days.values())
        loaned_copy_days = sum(
            status in LOANED_STATUSES for statuses in days.values() for status in statuses
        )
        unavailable_days = sum(
            not any(status in FREE_STATUSES for status in statuses) for statuses in days.values()
        )
        last_day = max(days)
        statistics.append(
            {
                "title": title,
                "copies": len(copies_by_title[title]),
                "days": len(days),
                "loan_quota": loaned_copy_days / copy_days,
                "unavailable_quota": unavailable_days / len(days),
                "first_day": min(days),
                "last_day": last_day,
                "available_on_last_day": any(status in FREE_STATUSES for status in days[last_day]),
            }
        )
    statistics.sort(
        key=lambda stat: (
            -stat["loan_quota"],
            -stat["unavailable_quota"],
            -stat["days"],
            stat["title"],
        )
    )
    return statistics


def get_loan_statistics(*, min_days: int = 1) -> list[LoanStatistic]:
    with open_database() as connection:
        rows = get_daily_copy_statuses(connection)
    return compute_loan_statistics(rows, min_days=min_days)


def rows_per_book(rows: Iterable[DailyCopyStatus]) -> list[DailyCopyStatus]:
    """The rows with each title replaced by the first title seen for the same book
    (`book_key_text`), so all editions of a book count together in
    `compute_loan_statistics`, like in the Telegram overview."""
    first_title: dict[str, str] = {}
    return [
        {**row, "title": first_title.setdefault(book_key_text(row["title"]), row["title"])}
        for row in rows
    ]


def rare_chance_books(
    rows: Iterable[DailyCopyStatus],
    today: datetime.date,
    *,
    min_days: int,
    min_unavailable_quota: float,
) -> set[str]:
    """Books (`book_key_text`) that are usually not available: on at least
    `min_unavailable_quota` of the observed days no copy was free.

    Only the days before `today` count, so today's free copy does not lower the
    quota. A book needs data for at least `min_days` days (first observed day at
    least that long ago), so new books are not marked after a few unlucky days.
    All editions of a book are counted together, like in the Telegram overview."""
    first_allowed = (today - datetime.timedelta(days=min_days)).isoformat()
    by_book = rows_per_book(row for row in rows if row["day"] < today.isoformat())
    return {
        book_key_text(stat["title"])
        for stat in compute_loan_statistics(by_book)
        if stat["first_day"] <= first_allowed and stat["unavailable_quota"] >= min_unavailable_quota
    }


def get_rare_chance_books(today: datetime.date | None = None) -> set[str]:
    """`rare_chance_books` from the stored snapshots with the configured thresholds."""
    min_days, min_quota = rare_chance_settings()
    with open_database() as connection:
        rows = get_daily_copy_statuses(connection)
    return rare_chance_books(
        rows,
        today or datetime.datetime.now(datetime.UTC).date(),
        min_days=min_days,
        min_unavailable_quota=min_quota,
    )
