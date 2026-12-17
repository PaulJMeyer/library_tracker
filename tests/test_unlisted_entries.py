from __future__ import annotations

import sqlite3
from unittest.mock import Mock

import pytest

from library_tracker.clients.library import LibraryClient
from library_tracker.clients.telegram import inline_keyboard
from library_tracker.models import MemorizePage, MerklisteEntry
from library_tracker.repositories.library_matches import save_library_match, save_memorize_result
from library_tracker.services.unlisted_entries import (
    UnlistedEntry,
    UnlistedRefused,
    find_unlisted_in_database,
    fingerprint,
    remove_unlisted,
)
from library_tracker.unlisted_messages import format_unlisted_list, format_unlisted_removal

PAGE: MemorizePage = {
    "cur_pos": "1",
    "cs_id": "cs",
    "display_type": "d",
    "selected_memorize_list": "m",
    "entries": [],
}


def _book(connection: sqlite3.Connection, isbn: str, list_type: str, title: str) -> None:
    connection.execute("INSERT INTO reado_books VALUES (?, 'url', 'f', 'l')", (isbn,))
    connection.execute(
        "INSERT INTO reado_list_memberships VALUES (?, ?, 'f', 'l', 1)", (isbn, list_type)
    )
    connection.commit()
    save_library_match(connection, isbn, isbn, "reado", "now")
    save_memorize_result(connection, isbn, "added", title, "now")


def _copy(
    connection: sqlite3.Connection, number: str, title: str, seen: str, branch: str = "Zentrale"
) -> None:
    connection.execute(
        "INSERT INTO copies VALUES (?, ?, 'sig', ?, 1, ?)", (number, title, branch, seen)
    )
    connection.commit()


def _entry(title: str, uuid: str, *numbers: str) -> MerklisteEntry:
    return {"title": title, "uuid": uuid, "page": PAGE, "media_numbers": list(numbers)}


@pytest.fixture
def wishlists(connection: sqlite3.Connection) -> sqlite3.Connection:
    _book(connection, "9781111111111", "wishlist", "Babel")
    _book(connection, "9782222222222", "second_wishlist", "Altes Land")
    return connection


def test_lists_entries_of_the_last_run_without_a_wishlist_book(
    wishlists: sqlite3.Connection,
) -> None:
    _copy(wishlists, "1001", "Babel", "2026-12-17")
    _copy(wishlists, "1002", "Altes Land", "2026-12-17")
    _copy(wishlists, "1003", "¬Der Fremde : Roman", "2026-12-17")
    _copy(wishlists, "1004", "¬Der Fremde : Roman", "2026-12-17")
    _copy(wishlists, "1005", "Gärten aus Glas", "2026-12-17", branch="Online-Zweigstelle")
    _copy(wishlists, "1006", "Schon weg", "2026-12-10")

    assert find_unlisted_in_database(wishlists) == [
        UnlistedEntry("¬Der Fremde : Roman", ("1003", "1004"))
    ]


def test_refuses_while_no_wishlist_has_a_book(connection: sqlite3.Connection) -> None:
    _copy(connection, "1003", "Der Fremde", "2026-12-17")

    with pytest.raises(UnlistedRefused):
        find_unlisted_in_database(connection)


def test_fingerprint_ignores_order_duplicates_and_sort_markers() -> None:
    one = [UnlistedEntry("¬Der Fremde"), UnlistedEntry("Momo")]
    two = [UnlistedEntry("Momo"), UnlistedEntry("Der Fremde"), UnlistedEntry("Momo")]

    assert fingerprint(one) == fingerprint(two)
    assert len(fingerprint(one)) == 10 and fingerprint(one).isdigit()
    assert fingerprint(one) != fingerprint([UnlistedEntry("Momo")])


def test_removes_only_when_the_entries_are_still_the_shown_ones(
    wishlists: sqlite3.Connection,
) -> None:
    entries = [
        _entry("Babel", "u1", "1001"),
        _entry("Der Fremde", "u2", "1003"),
        _entry("Der Fremde", "u3", "1003"),
        _entry("Momo", "u4", "1007"),
    ]
    shown = fingerprint([UnlistedEntry("Der Fremde"), UnlistedEntry("Momo")])
    client = Mock(spec=LibraryClient)
    client.get_all_memorize_pages.return_value = [{**PAGE, "entries": [{"uuid": "u4"}]}]

    result = remove_unlisted(wishlists, client, entries, shown)

    client.remove_entries.assert_called_once_with(["u2", "u3", "u4"])
    assert result.removed == ["Der Fremde", "Der Fremde"]
    assert result.failed == ["Momo"]
    assert result.changed is None


def test_changed_merkliste_removes_nothing(wishlists: sqlite3.Connection) -> None:
    entries = [_entry("Der Fremde", "u2", "1003"), _entry("Neu dazu", "u5", "1008")]
    client = Mock(spec=LibraryClient)

    result = remove_unlisted(wishlists, client, entries, fingerprint([UnlistedEntry("Der Fremde")]))

    client.remove_entries.assert_not_called()
    assert result.changed == [
        UnlistedEntry("Der Fremde", ("1003",)),
        UnlistedEntry("Neu dazu", ("1008",)),
    ]


def test_invalid_fingerprint_is_refused(wishlists: sqlite3.Connection) -> None:
    with pytest.raises(UnlistedRefused):
        remove_unlisted(wishlists, Mock(spec=LibraryClient), [], "12; rm")


def test_messages() -> None:
    entries = [UnlistedEntry("¬Der Fremde : Roman"), UnlistedEntry("Momo")]
    text, buttons = format_unlisted_list(entries, None, now=60 * 35)

    assert "2 Einträge gehören zu keinem Buch" in text
    assert "• Der Fremde" in text and "• Momo" in text
    assert buttons == [
        [("🗑 Alle 2 entfernen", f"ar:{fingerprint(entries)}:z"), ("✖️ Abbrechen", "x")]
    ]
    inline_keyboard(buttons)  # callback data fits Telegram's limit

    empty, no_buttons = format_unlisted_list([], None)
    assert "Jeder Eintrag" in empty and no_buttons == []

    from library_tracker.services.unlisted_entries import UnlistedRemoval

    report = format_unlisted_removal(UnlistedRemoval(removed=["Momo"], failed=["Der Fremde"]))
    assert "entfernt (1):\n• Momo" in report and "Nicht entfernt (1)" in report


def test_remove_command_needs_confirm(capsys: pytest.CaptureFixture[str]) -> None:
    from library_tracker.cli import main

    assert main(["unlisted-remove", "0123456789"]) == 2
    assert "--confirm" in capsys.readouterr().out
