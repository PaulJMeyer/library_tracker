import sqlite3
from unittest.mock import patch

import pytest

from library_tracker.bot_replies import format_status_reply, format_top_reply
from library_tracker.cli import main
from library_tracker.models import LoanStatistic
from library_tracker.repositories.status import get_database_status


def _stat(title: str, quota: float, free: bool) -> LoanStatistic:
    return {
        "title": title,
        "copies": 2,
        "days": 14,
        "loan_quota": quota,
        "unavailable_quota": 0.5,
        "first_day": "2026-11-20",
        "last_day": "2026-12-01",
        "available_on_last_day": free,
    }


@pytest.fixture
def telegram_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:secret")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")


def test_status_reply_is_escaped_html(connection: sqlite3.Connection) -> None:
    text = format_status_reply(get_database_status(connection))

    assert text.startswith("📊 <b>Status</b>")
    assert "Letzter Lauf: nie" in text


def test_top_reply_lists_titles_highest_first_and_escapes() -> None:
    stats = [_stat("Krieg & Frieden", 0.9, True), _stat("Zweiter <Titel>", 0.5, False)]

    text = format_top_reply(stats, top=1)

    assert "Top 1" in text
    assert "von 2 Titeln" in text
    assert "1. <b>90%</b> Krieg &amp; Frieden (2 Ex., 14 Tage, ✅ heute frei)" in text
    assert "Zweiter" not in text
    assert "Noch keine" in format_top_reply([])


def test_status_command_sends_telegram_reply(telegram_env: None) -> None:
    with (
        patch("library_tracker.cli.get_database_status") as status,
        patch("library_tracker.cli.format_status_reply", return_value="reply") as reply,
        patch("library_tracker.cli.TelegramClient") as client_class,
    ):
        assert main(["status", "--telegram"]) == 0
    reply.assert_called_once_with(status.return_value)
    client_class.return_value.send_message.assert_called_once_with("reply")


@pytest.mark.parametrize(
    ("argument", "expected"), [([], 10), (["--top", "3"], 3), (["--top", "500"], 50)]
)
def test_loan_stats_telegram_uses_default_and_caps_top(
    telegram_env: None, argument: list[str], expected: int
) -> None:
    stats = [_stat(f"Titel {index}", 0.5, False) for index in range(60)]
    with (
        patch("library_tracker.cli.get_loan_statistics", return_value=stats),
        patch("library_tracker.cli.TelegramClient") as client_class,
    ):
        assert main(["loan-stats", "--telegram", *argument]) == 0
    message = client_class.return_value.send_message.call_args.args[0]
    assert f"Top {expected}:" in message
