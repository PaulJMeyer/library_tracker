import datetime
import sqlite3
from unittest.mock import patch

import pytest

from library_tracker.cli import main
from library_tracker.config import ConfigurationError, rare_chance_settings
from library_tracker.models import Copy, DailyCopyStatus, Item, LoanStatistic
from library_tracker.output import format_loan_statistics
from library_tracker.repositories.availability import get_daily_copy_statuses, persist_items
from library_tracker.services.loan_statistics import compute_loan_statistics, rare_chance_books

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
        "first_day": "2026-12-01",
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
            "first_day": "2026-11-20",
            "last_day": "2026-12-02",
            "available_on_last_day": True,
        },
        {
            "title": "Zweiter",
            "copies": 1,
            "days": 3,
            "loan_quota": 0.0,
            "unavailable_quota": 0.0,
            "first_day": "2026-11-20",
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


def _days(title: str, number: str, statuses: str, *, start: datetime.date) -> list[DailyCopyStatus]:
    """One row per character: 'e' = entliehen, 'a' = ausleihbar, from `start` on."""
    names = {"e": "entliehen", "a": "ausleihbar"}
    return [
        row(title, number, (start + datetime.timedelta(days=offset)).isoformat(), names[char])
        for offset, char in enumerate(statuses)
    ]


TODAY = datetime.date(2026, 12, 31)
FOUR_WEEKS_AGO = TODAY - datetime.timedelta(days=28)


def test_rare_chance_needs_four_weeks_of_data() -> None:
    old = _days("Lange beobachtet", "1", "e" * 28, start=FOUR_WEEKS_AGO)
    young = _days("Erst kurz da", "2", "e" * 27, start=FOUR_WEEKS_AGO + datetime.timedelta(days=1))

    rare = rare_chance_books(old + young, TODAY, min_days=28, min_unavailable_quota=0.75)

    assert rare == {"lange beobachtet|"}
    assert rare_chance_books(old + young, TODAY, min_days=27, min_unavailable_quota=0.75) == {
        "lange beobachtet|",
        "erst kurz da|",
    }


def test_rare_chance_needs_mostly_unavailable_days_and_ignores_today() -> None:
    rows = (
        _days("Meist weg", "1", "a" + "e" * 27, start=FOUR_WEEKS_AGO)
        + _days("Oft da", "2", "aeae" * 7, start=FOUR_WEEKS_AGO)
        # Today's free copy does not lower the quota.
        + [row("Meist weg", "1", TODAY.isoformat(), "ausleihbar")] * 50
    )

    assert rare_chance_books(rows, TODAY, min_days=28, min_unavailable_quota=0.75) == {"meist weg|"}


def test_rare_chance_counts_all_editions_of_a_book_together() -> None:
    rows = _days("¬Die¬ Zeitmaschine", "1", "e" * 28, start=FOUR_WEEKS_AGO) + _days(
        "Zeitmaschine : Roman", "2", "a" * 28, start=FOUR_WEEKS_AGO
    )

    # The other edition was always free, so the book is not rare.
    assert rare_chance_books(rows, TODAY, min_days=28, min_unavailable_quota=0.75) == set()


def test_rare_chance_settings_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    assert rare_chance_settings() == (28, 0.75)
    monkeypatch.setenv("RARE_CHANCE_MIN_DAYS", "14")
    monkeypatch.setenv("RARE_CHANCE_MIN_QUOTA", "80")
    assert rare_chance_settings() == (14, 0.8)
    monkeypatch.setenv("RARE_CHANCE_MIN_QUOTA", "0,9")
    assert rare_chance_settings() == (14, 0.9)
    monkeypatch.setenv("RARE_CHANCE_MIN_DAYS", "vier")
    with pytest.raises(ConfigurationError):
        rare_chance_settings()
