from datetime import date
from pathlib import Path

import pytest

from library_tracker.cli import main
from library_tracker.clients.library import LibraryClientError
from library_tracker.database import DEFAULT_DB_PATH, get_connection
from library_tracker.demo.opac import DemoLibraryClient
from library_tracker.demo.runner import run_demo, telegram_preview
from library_tracker.parsers.library import parse_loans


def test_demo_runs_the_library_steps_offline(tmp_path: Path) -> None:
    database = tmp_path / "demo.db"

    report, message = run_demo(database, today=date(2026, 12, 2), log=lambda _: None)

    assert report.warnings == []
    assert sorted(report.added_titles) == [
        "Die Kartografin der Nebelinseln",
        "Sterne über der Weser",
    ]
    assert sorted(report.removed_titles) == ["Ein Sommer in Worpswede", "Gärten aus Glas"]
    assert report.review_titles == ["Das Archiv der Wolken. Band 2"]
    text = telegram_preview(message)
    assert "Ausleihbar in der Zentralbibliothek (2)" in text
    # Two editions on the Merkliste, one line in the overview.
    assert text.count("• Die Kartografin der Nebelinseln, 412 S.") == 1
    assert "• Kaffee mit Ada, 236 S. (Vegesack)" in text
    assert "Stadt unter dem Eis" not in text  # only the reference copy is free
    # The demo database was used, the real one stays untouched.
    with get_connection(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM catalog_editions").fetchone()[0] == 7


def test_demo_client_never_follows_other_catalog_actions() -> None:
    client = DemoLibraryClient()
    with pytest.raises(LibraryClientError):
        client.add_to_memorize_list("https://example.org/singleHit.do?methodToCall=Vormerkung")


def test_demo_loan_page_is_parsed_like_the_real_account_page() -> None:
    loans = parse_loans(DemoLibraryClient(today=date(2026, 12, 2)).get_account_page())

    assert [(loan["title"], loan["due_date"]) for loan in loans] == [
        ("Ein Winter am Deich", "05.12.2026")
    ]


def test_demo_command(tmp_path: Path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(tmp_path)

    assert main(["demo"]) == 0

    assert "So sähe die Telegram-Nachricht aus" in capsys.readouterr().out
    assert not (tmp_path / DEFAULT_DB_PATH).exists()
