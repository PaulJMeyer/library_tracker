import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from library_tracker.database import open_database, use_database
from library_tracker.repositories.reado import sync_reado_list
from library_tracker.services.wishlist_import import (
    WishlistImportError,
    apply_import,
    format_import_reply,
    parse_isbns,
    preview_import,
    read_list_file,
    write_list_file,
)


def isbn(n: int) -> str:
    """A valid ISBN-13 (978-3-...) for test number n."""
    body = f"9783{n:08d}"
    total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(body))
    return body + str((10 - total % 10) % 10)


A, B, C, D = isbn(1), isbn(2), isbn(3), isbn(4)


@pytest.fixture(autouse=True)
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in (
        "READO_PROFILE",
        "READO_SECOND_PROFILE",
        "READO_WISHLIST_URL",
        "READO_SECOND_WISHLIST_URL",
        "READO_SECOND_WISHLIST_NAME",
        "WISHLIST_FILE",
        "SECOND_WISHLIST_FILE",
    ):
        monkeypatch.delenv(name, raising=False)
    with use_database(tmp_path / "test.db"):
        yield


def _memberships(connection: sqlite3.Connection, list_type: str) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT isbn13 FROM reado_list_memberships WHERE list_type = ? AND is_active = 1",
            (list_type,),
        )
    }


def _store(list_type: str, isbns: list[str], at: str = "2026-12-11T02:17:00+00:00") -> None:
    with open_database() as connection:
        sync_reado_list(
            connection,
            [{"isbn13": i, "reado_url": f"https://reado.app/de/book/x/{i}"} for i in isbns],
            list_type,  # type: ignore[arg-type]
            at,
        )


def test_parse_isbns_keeps_valid_isbns_once_in_order() -> None:
    text = f"/wunschliste {B} {A},{B}\n9783000000001 12345 {C}"
    assert parse_isbns(text) == [B, A, C]  # 9783000000001 has a wrong check digit


def test_list_file_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "lists" / "wishlist.txt"
    write_list_file(path, [A, B], datetime(2026, 12, 18, 12, 0, tzinfo=UTC))

    assert read_list_file(path) == (datetime(2026, 12, 18, 12, 0, tzinfo=UTC), [A, B])
    with pytest.raises(WishlistImportError):
        write_list_file(path, [], datetime.now(UTC))
    path.write_text("kaputt\n")
    with pytest.raises(WishlistImportError):
        read_list_file(path)


def test_apply_changes_only_its_own_list() -> None:
    _store("wishlist", [A, B])
    _store("second_wishlist", [B, C])
    with open_database() as connection:
        apply_import(connection, "wishlist", [A, D], datetime(2026, 12, 18, 12, 0, tzinfo=UTC))

        assert _memberships(connection, "wishlist") == {A, D}
        assert _memberships(connection, "second_wishlist") == {B, C}
        # A list sent without READO links keeps the stored link of a known book.
        assert connection.execute(
            "SELECT reado_url FROM reado_books WHERE isbn13 = ?", (A,)
        ).fetchone() == (f"https://reado.app/de/book/x/{A}",)
        assert connection.execute(
            "SELECT reado_url, first_seen_at FROM reado_books WHERE isbn13 = ?", (D,)
        ).fetchone() == ("", "2026-12-18T12:00:00+00:00")
        with pytest.raises(WishlistImportError):
            apply_import(connection, "wishlist", [], datetime.now(UTC))


def test_preview_compares_with_the_stored_list_and_names_the_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("READO_SECOND_WISHLIST_NAME", "Alex")
    _store("wishlist", [A, B, C])
    _store("second_wishlist", [C, D], at="2026-12-11T10:00:00+00:00")
    with open_database() as connection:
        connection.execute(
            "INSERT INTO dnb_lookups (isbn13, status, title, authors_json, searched_at)"
            " VALUES (?, 'found', ?, '[]', 't')",
            (B, "Der Fremde"),
        )
        connection.commit()
        preview = preview_import(connection, "wishlist", [A, D, isbn(9)])

    assert preview.added == [D, isbn(9)]
    assert preview.removed == [B, C]
    assert preview.kept_by_other == {C}
    reply = format_import_reply(preview)
    assert "<b>Deine Wunschliste</b> gespeichert: 3 Bücher" in reply
    assert "➕ 2 neu: 2 noch ohne Titel" in reply
    assert "➖ 2 nicht mehr drauf: Der Fremde, 1 weitere" in reply
    assert "Alex' Wunschliste: 2 Bücher, Stand 11.12. (unverändert)" in reply
    assert "entfernt wird nur, was auf keiner der beiden steht" in reply


def test_preview_refuses_a_list_without_isbns() -> None:
    with open_database() as connection, pytest.raises(WishlistImportError):
        preview_import(connection, "second_wishlist", [])


def test_cli_import_writes_the_file_but_not_the_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from library_tracker.cli import main

    _store("wishlist", [A])
    out = tmp_path / "second.txt"

    assert (
        main(["wishlist-import", "second_wishlist", "--isbns", f"{A} {B}", "--out", str(out)]) == 0
    )

    assert "Die zweite Wunschliste</b> gespeichert: 2 Bücher" in capsys.readouterr().out
    assert read_list_file(out)[1] == [A, B]
    with open_database() as connection:
        assert _memberships(connection, "second_wishlist") == set()
    other = tmp_path / "own.txt"
    assert main(["wishlist-import", "wishlist", "--isbns", "nichts", "--out", str(other)]) == 1
    assert not other.exists()


def test_daily_run_applies_each_sent_list_on_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from library_tracker.services import sync

    _store("wishlist", [A, B])
    _store("second_wishlist", [C])
    own = tmp_path / "wishlist.txt"
    write_list_file(own, [A, D], datetime(2026, 12, 18, 12, 0, tzinfo=UTC))
    monkeypatch.setenv("WISHLIST_FILE", str(own))
    # The second list was not sent (or its artifact expired): its stored state stays.
    monkeypatch.setenv("SECOND_WISHLIST_FILE", str(tmp_path / "missing.txt"))

    report = _run_offline_sync()

    assert report.warnings == ["Bibliothek-Login fehlgeschlagen"]
    with open_database() as connection:
        assert _memberships(connection, "wishlist") == {A, D}
        assert _memberships(connection, "second_wishlist") == {C}
    assert sync._second_wishlist_configured()


def _run_offline_sync():  # type: ignore[no-untyped-def]
    from library_tracker.services import sync

    with (
        patch.object(sync, "resolve_openlibrary"),
        patch.object(sync, "resolve_googlebooks"),
        patch.object(sync, "link_googlebooks_titles"),
        patch.object(sync, "sync_openlibrary_editions"),
        patch.object(sync, "lookup_dnb_editions"),
        patch.object(sync, "sync_lists") as reado,
        patch.object(sync.LibraryClient, "login", side_effect=sync.LibraryClientError("offline")),
        patch.object(sync, "log"),
    ):
        report = sync.run_sync(fresh_login=Mock(), client=None, log=lambda _: None)
    reado.assert_not_called()  # without READO variables READO is never asked
    return report


def test_daily_run_without_reado_keeps_the_stored_lists() -> None:
    from library_tracker.services import sync

    _store("wishlist", [A])
    _store("second_wishlist", [B])

    report = _run_offline_sync()

    assert report.warnings == ["Bibliothek-Login fehlgeschlagen"]
    with open_database() as connection:
        assert _memberships(connection, "wishlist") == {A}
        assert _memberships(connection, "second_wishlist") == {B}
    # The second wishlist section stays although no READO profile is configured.
    assert sync._second_wishlist_configured()


def test_bookmarklet_names_its_list() -> None:
    from library_tracker.bookmarklet import bookmarklet_source, bookmarklet_url

    own, second = bookmarklet_url("wishlist"), bookmarklet_url("second_wishlist")

    assert own.startswith("javascript:")
    assert '"/wunschliste"' in bookmarklet_source("wishlist")
    assert '"/wunschliste2"' in bookmarklet_source("second_wishlist")
    assert own != second
    assert "#" not in own and "\n" not in own and " " not in own
