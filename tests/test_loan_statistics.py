import datetime
import sqlite3
from unittest.mock import patch

import pytest

from library_tracker.cli import main
from library_tracker.models import Copy, DailyCopyStatus, Item, LoanStatistic
from library_tracker.output import format_loan_statistics
from library_tracker.repositories.availability import get_daily_copy_statuses, persist_items
from library_tracker.services.loan_statistics import compute_loan_statistics

CENTRAL = "10-Zentralbibliothek"


def row(title: str, number: str, day: str, status: str, branch: str = CENTRAL) -> DailyCopyStatus:
    return {"title": title, "media_number": number, "branch": branch, "day": day, "status": status}


def item(title: str, *copies: tuple[str, str, str]) -> Item:
    parsed: list[Copy] = [
        {
            "media_number": number,
            "signature": "S Test",
            "branch": branch,
            "status_text": status,
            "status": status,  # type: ignore[typeddict-item]
            "due_date": None,
            "is_central": branch == CENTRAL,
        }
        for number, status, branch in copies
    ]
    return {"title": title, "overall_status": "unbekannt", "copies": parsed}


def at(day: int, hour: int = 2) -> datetime.datetime:
    return datetime.datetime(2026, 12, day, hour, tzinfo=datetime.UTC)


def test_daily_statuses_keep_last_snapshot_per_copy_and_day(connection: sqlite3.Connection) -> None:
    persist_items(connection, [item("Buch A", ("1", "entliehen", CENTRAL))], checked_at=at(1, 2))
    persist_items(connection, [item("Buch A", ("1", "ausleihbar", CENTRAL))], checked_at=at(1, 15))
    persist_items(connection, [item("Buch A", ("1", "entliehen", CENTRAL))], checked_at=at(2))

    assert get_daily_copy_statuses(connection) == [
        row("Buch A", "1", "2026-12-01", "ausleihbar"),
        row("Buch A", "1", "2026-12-02", "entliehen"),
    ]


def test_loan_quota_counts_copy_days_and_days_without_free_copy() -> None:
    rows = [
        row("Buch A", "1", "2026-12-01", "entliehen"),
        row("Buch A", "2", "2026-12-01", "bestellbar", "20-Vegesack"),
        row("Buch A", "1", "2026-12-02", "bestellt"),
        row("Buch A", "2", "2026-12-02", "entliehen", "20-Vegesack"),
        row("Buch A", "1", "2026-12-03", "ausleihbar"),
        row("Buch A", "2", "2026-12-03", "entliehen", "20-Vegesack"),
    ]

    [stat] = compute_loan_statistics(rows)

    assert stat == {
        "title": "Buch A",
        "copies": 2,
        "days": 3,
        "loan_quota": pytest.approx(4 / 6),
        "unavailable_quota": pytest.approx(1 / 3),
        "last_day": "2026-12-03",
        "available_on_last_day": True,
    }


def test_loan_quota_ignores_unknown_status_and_unlendable_locations() -> None:
    rows = [
        row("Buch A", "1", "2026-12-01", "entliehen"),
        row("Buch A", "2", "2026-12-01", "ausleihbar", "10-Zentralbibliothek Präsenzbestand"),
        row("Buch A", "3", "2026-12-01", "ausleihbar", "99-Online-Zweigstelle"),
        row("Buch A", "1", "2026-12-02", "unbekannt"),
        row("Nur E-Book", "4", "2026-12-01", "entliehen", "99-Online-Zweigstelle"),
    ]

    [stat] = compute_loan_statistics(rows)

    assert stat["title"] == "Buch A"
    assert (stat["copies"], stat["days"], stat["loan_quota"]) == (1, 1, 1.0)
    assert stat["available_on_last_day"] is False


def test_loan_statistics_sorted_highest_first_and_filtered_by_min_days() -> None:
    rows = [
        row("Selten frei", "1", "2026-12-01", "entliehen"),
        row("Selten frei", "1", "2026-12-02", "entliehen"),
        row("Oft frei", "2", "2026-12-01", "ausleihbar"),
        row("Oft frei", "2", "2026-12-02", "entliehen"),
        row("Neu", "3", "2026-12-02", "entliehen"),
    ]

    assert [stat["title"] for stat in compute_loan_statistics(rows)] == [
        "Selten frei",
        "Neu",
        "Oft frei",
    ]
    assert [stat["title"] for stat in compute_loan_statistics(rows, min_days=2)] == [
        "Selten frei",
        "Oft frei",
    ]


def test_format_loan_statistics() -> None:
    stats: list[LoanStatistic] = [
        {
            "title": "¬Der¬ Titel",
            "copies": 2,
            "days": 10,
            "loan_quota": 0.75,
            "unavailable_quota": 0.5,
            "last_day": "2026-12-02",
            "available_on_last_day": True,
        },
        {
            "title": "Zweiter",
            "copies": 1,
            "days": 3,
            "loan_quota": 0.0,
            "unavailable_quota": 0.0,
            "last_day": "2026-12-02",
            "available_on_last_day": True,
        },
    ]

    text = format_loan_statistics(stats, top=1)

    assert "1 von 2 Titeln" in text
    assert (
        "  1.  75% | nicht verfügbar  50% | 10 Tag(e), 2 Ex. | 2026-12-02: frei | Der Titel" in text
    )
    assert "Zweiter" not in text
    assert "Noch keine" in format_loan_statistics([])


def test_loan_stats_command() -> None:
    with patch("library_tracker.cli.get_loan_statistics", return_value=[]) as statistics:
        assert main(["loan-stats", "--top", "5", "--min-days", "7"]) == 0
    statistics.assert_called_once_with(min_days=7)
