"""Loan quota per Merkliste title from the daily availability snapshots.

Foundation for the planned "seltene Chance" marker (usually loaned, free today)
and a Telegram command for the most loaned titles."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from library_tracker.database import open_database
from library_tracker.models import DailyCopyStatus, LoanStatistic
from library_tracker.parsers.library import NOT_LENDABLE_BRANCH_KEYWORDS
from library_tracker.repositories.availability import get_daily_copy_statuses

LOANED_STATUSES = frozenset({"entliehen", "bestellt"})
FREE_STATUSES = frozenset({"ausleihbar", "bestellbar"})


def _counts(row: DailyCopyStatus) -> bool:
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
        if not _counts(row):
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
