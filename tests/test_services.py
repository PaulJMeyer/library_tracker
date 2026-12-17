import sqlite3
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from library_tracker.clients.library import LibraryClient, LibraryClientError
from library_tracker.models import Item, MemorizePage
from library_tracker.services.library_matching import match_wishlist_book, search_catalog
from library_tracker.services.library_scrape import scrape_library


@pytest.fixture(autouse=True)
def temporary_database(tmp_path: Path) -> Iterator[None]:
    """run_sync remembers a READO block in the database; never touch the real one."""
    from library_tracker.database import use_database

    with use_database(tmp_path / "sync.db"):
        yield


def test_library_scrape_orchestrates_client_and_persistence() -> None:
    client = Mock(spec=LibraryClient)
    page: MemorizePage = {
        "cur_pos": "1",
        "cs_id": "csid",
        "display_type": "short",
        "selected_memorize_list": "",
        "entries": [
            {"uuid": "loaned", "availability_link": "a"},
            {"uuid": "available", "availability_link": "b"},
        ],
    }
    client.get_all_memorize_pages.return_value = [page]
    client.get_availability_pages.side_effect = [
        ("loaned-details", "loaned-html"),
        ("<p>Umfang: 320 S.</p>", "available-html"),
    ]
    client.remove_entries.return_value = True
    client.get_account_page.return_value = "account-html"

    loaned: Item = {"title": "Loaned", "overall_status": "entliehen", "copies": []}
    available: Item = {"title": "Available", "overall_status": "ausleihbar", "copies": []}
    connection = Mock(spec=sqlite3.Connection)

    with (
        patch(
            "library_tracker.services.library_scrape.parse_availability_page",
            side_effect=[loaned, available],
        ),
        patch("library_tracker.services.library_scrape.parse_loans", return_value=[]),
        patch("library_tracker.database.get_connection", return_value=connection),
        patch("library_tracker.database.initialize_database"),
        patch("library_tracker.services.library_scrape.persist_items") as persist,
    ):
        result = scrape_library(client)

    assert result["total_entries"] == 2
    assert result["all_titles"] == ["Loaned", "Available"]
    assert [entry["title"] for entry in result["entries"]] == ["Loaned", "Available"]
    assert [item["title"] for item in result["items"]] == ["Available"]
    assert result["items"][0]["pages"] == 320
    client.remove_entries.assert_not_called()
    persist.assert_called_once_with(connection, [loaned, available])
    connection.close.assert_called_once_with()


def test_library_matching_stops_at_first_hit() -> None:
    client = Mock(spec=LibraryClient)
    client.search_catalog_by_isbn.side_effect = [[], ["hit"]]
    connection = Mock(spec=sqlite3.Connection)

    candidates = [
        {"isbn": "1", "source": "reado"},
        {"isbn": "2", "source": "openlibrary_confirmed"},
        {"isbn": "3", "source": "openlibrary_unknown"},
    ]
    with (
        patch("library_tracker.database.get_connection", return_value=connection),
        patch("library_tracker.database.initialize_database"),
        patch(
            "library_tracker.services.library_matching.get_wishlist_isbn_candidates",
            return_value=candidates,
        ),
    ):
        result = match_wishlist_book("1", client)

    assert result["match"] == candidates[1]
    assert [attempt["isbn"] for attempt in result["attempts"]] == ["1", "2"]
    assert client.search_catalog_by_isbn.call_count == 2


def test_search_catalog_uses_supplied_client() -> None:
    client = Mock(spec=LibraryClient)
    client.search_catalog_by_isbn.return_value = ["hit"]
    assert search_catalog("123", client) == ["hit"]


def _state(**overrides: str | None) -> dict[str, str | None]:
    state: dict[str, str | None] = {
        "isbn13": "9781111111111",
        "reado_url": "https://reado.app/de/book/example-book/9781111111111",
        "ol_status": None,
        "ol_source": None,
        "ol_title": None,
        "editions": None,
        "gb_status": None,
        "gb_title": None,
        "title_link": None,
        "dnb_status": "not_found",
        "dnb_title": None,
    }
    state.update(overrides)
    return state


def test_describe_metadata_explains_missing_steps() -> None:
    from library_tracker.services.library_matching import describe_metadata

    assert describe_metadata(_state())[0] == "nicht abgefragt"
    assert describe_metadata(
        _state(ol_status="resolved", ol_source="openlibrary", editions="synced")
    ) == (
        "Open Library",
        None,
    )
    assert "openlibrary-editions" in str(
        describe_metadata(_state(ol_status="resolved", ol_source="openlibrary"))[1]
    )
    assert describe_metadata(_state(ol_status="not_found", gb_status="not_found"))[1] == (
        "Weder Open Library, Google Books noch DNB kennen die ISBN"
    )
    assert (
        describe_metadata(_state(ol_status="not_found", gb_status="not_found", dnb_status=None))[1]
        == "DNB-Abfrage ausstehend (dnb-editions)"
    )
    assert describe_metadata(
        _state(ol_status="not_found", gb_status="not_found", dnb_status="found")
    ) == ("DNB", None)
    assert "openlibrary-link-titles" in str(
        describe_metadata(_state(ol_status="not_found", gb_status="found"))[1]
    )


def test_limit_candidates_caps_german_and_english() -> None:
    from library_tracker.services.library_matching import limit_candidates

    candidates = (
        [{"isbn": "r", "source": "reado"}]
        + [{"isbn": f"de{i}", "source": "openlibrary_unknown"} for i in range(20)]
        + [{"isbn": f"en{i}", "source": "openlibrary_english"} for i in range(10)]
    )
    limited = limit_candidates(candidates)  # type: ignore[arg-type]

    assert len(limited) == 15
    assert limited[0]["isbn"] == "r"
    assert [c["isbn"] for c in limited[-3:]] == ["en0", "en1", "en2"]


def test_lookup_dnb_editions_combines_isbn_and_title_search(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from library_tracker.clients.dnb import DnbClient, DnbError, DnbRecord
    from library_tracker.database import get_connection, initialize_database
    from library_tracker.services.metadata import lookup_dnb_editions

    db_path = tmp_path / "db.sqlite"
    connection = get_connection(db_path)
    initialize_database(connection)
    for isbn in ("9781111111111", "9782222222222", "9783333333333"):
        connection.execute("INSERT INTO reado_books VALUES (?, 'url', 'f', 'l')", (isbn,))
        connection.execute(
            "INSERT INTO reado_list_memberships VALUES (?, 'wishlist', 'f', 'l', 1)", (isbn,)
        )
    connection.commit()
    connection.close()

    client = Mock(spec=DnbClient)
    client.lookup_isbn.side_effect = [
        DnbRecord("Beispielroman", ["Muster, Erika"], ["ger"], ["9781111111111"]),
        None,
        DnbError("down"),
    ]
    client.find_german_print_editions.return_value = [
        DnbRecord("Beispielroman", ["Muster, Erika"], ["ger"], ["9783499626029"])
    ]

    with patch(
        "library_tracker.database.get_connection",
        side_effect=lambda: get_connection(db_path),
    ):
        results, failed = lookup_dnb_editions(client)

    assert results == [("9781111111111", True, 1), ("9782222222222", False, 0)]
    assert failed == ["9783333333333"]
    client.find_german_print_editions.assert_called_once_with("Beispielroman", ["Muster, Erika"])


def _plan(list_types: tuple[str, ...]):  # type: ignore[no-untyped-def]
    from library_tracker.services.reado_lists import ReadoListPlan

    return ReadoListPlan(urls={t: f"https://reado.app/de/lists/{t}" for t in list_types})  # type: ignore[misc]


def one_book_lists(
    *, headless: bool, list_types: tuple[str, ...], **_: object
) -> tuple[dict, dict]:
    """Stand-in for sync_lists: every list has one book and nothing changed."""
    entry = {"isbn13": "9780000000001", "reado_url": "https://reado.app/de/book/a/9780000000001"}
    return (
        {list_type: [entry] for list_type in list_types},
        {list_type: {"new_entries": [], "removed_isbns": []} for list_type in list_types},
    )


def test_run_sync_continues_after_failed_steps() -> None:
    from library_tracker.clients.dnb import DnbError
    from library_tracker.clients.reado import ReadoError
    from library_tracker.services import sync

    def fake_sync_lists(
        *, headless: bool, list_types: tuple[str, ...], **_: object
    ) -> tuple[dict, dict]:
        if list_types == ("abandoned",):
            raise ReadoError("No book links appeared on the READO list.")
        return one_book_lists(headless=headless, list_types=list_types)

    scrape_result = {
        "total_entries": 2,
        "items": [],
        "loans": [],
        "all_titles": ["Old", "Finished"],
        "entries": [
            {"title": "Old", "uuid": "u1", "page": {}, "media_numbers": ["M1"]},
            {"title": "Finished", "uuid": "u2", "page": {}, "media_numbers": ["M2"]},
        ],
    }
    client = Mock(spec=LibraryClient)
    with (
        patch.object(sync, "plan_reado_lists", return_value=_plan(("wishlist", "abandoned"))),
        patch.object(sync, "sync_lists", side_effect=fake_sync_lists) as reado,
        patch.object(sync, "resolve_openlibrary"),
        patch.object(sync, "resolve_googlebooks"),
        patch.object(sync, "link_googlebooks_titles"),
        patch.object(sync, "sync_openlibrary_editions"),
        patch.object(sync, "lookup_dnb_editions", side_effect=DnbError("down")),
        patch.object(
            sync,
            "match_wishlist_books",
            return_value={"books": 1, "searched": 1, "new_matches": 1, "errors": 0},
        ),
        patch.object(sync, "scrape_library", return_value=scrape_result) as scrape,
        patch.object(
            sync,
            "clean_up_merkliste",
            return_value=[("2", "Finished", "removed")],
        ) as remove,
        patch.object(sync, "add_matches_to_merkliste", return_value=[("1", "New", "added")]) as add,
        patch.object(sync, "log"),
    ):
        report = sync.run_sync(client=client, fresh_login=lambda: client, log=lambda _: None)

    # The failing READO list does not stop the wishlist from being synced.
    assert [call.kwargs["list_types"] for call in reado.call_args_list] == [
        ("wishlist",),
        ("abandoned",),
    ]
    assert report.warnings == ["READO-Liste Abgebrochen fehlgeschlagen", "DNB fehlgeschlagen"]
    assert report.added_titles == ["New"]
    assert report.removed_titles == ["Finished"]
    remove.assert_called_once_with(scrape_result["entries"], client)
    # Copy numbers of removed entries do not count as "already on the Merkliste".
    add.assert_called_once_with(["Old"], client, existing_media_numbers=["M1"])
    assert scrape.call_count == 2  # one re-read after removing and adding


def test_second_wishlist_heading(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from library_tracker.config import second_wishlist_heading

    monkeypatch.delenv("READO_SECOND_WISHLIST_NAME", raising=False)
    assert second_wishlist_heading() == "Von der zweiten Wunschliste:"
    monkeypatch.setenv("READO_SECOND_WISHLIST_NAME", "Anna")
    assert second_wishlist_heading() == "Von Annas Wunschliste:"
    monkeypatch.setenv("READO_SECOND_WISHLIST_NAME", " Hans ")
    assert second_wishlist_heading() == "Von Hans' Wunschliste:"


def test_run_sync_assigns_second_wishlist_titles() -> None:
    from library_tracker.services import sync

    scrape_result = {
        "total_entries": 1,
        "items": [],
        "loans": [],
        "all_titles": ["A"],
        "entries": [],
    }
    client = Mock(spec=LibraryClient)
    with (
        patch.object(sync, "plan_reado_lists", return_value=_plan(("wishlist", "second_wishlist"))),
        patch.object(sync, "sync_lists", side_effect=one_book_lists) as reado,
        patch.object(sync, "resolve_openlibrary"),
        patch.object(sync, "resolve_googlebooks"),
        patch.object(sync, "link_googlebooks_titles"),
        patch.object(sync, "sync_openlibrary_editions"),
        patch.object(sync, "lookup_dnb_editions"),
        patch.object(sync, "match_wishlist_books", return_value=None),
        patch.object(sync, "scrape_library", return_value=scrape_result),
        patch.object(sync, "clean_up_merkliste", return_value=[]),
        patch.object(sync, "add_matches_to_merkliste", return_value=[]),
        patch.object(sync, "_wishlist_titles", return_value=(["B"], ["A"])),
        patch.object(sync, "log"),
    ):
        report = sync.run_sync(client=client, log=lambda _: None)

    assert [call.kwargs["list_types"] for call in reado.call_args_list] == [
        ("wishlist",),
        ("second_wishlist",),
    ]
    assert report.second_wishlist_titles == ["A"]
    assert report.own_wishlist_titles == ["B"]
    assert report.warnings == []


def _run_sync_with_lists(sync_lists: object) -> object:
    from library_tracker.services import sync

    with (
        patch.object(sync, "plan_reado_lists", return_value=_plan(("wishlist", "abandoned"))),
        patch.object(sync, "sync_lists", side_effect=sync_lists),
        patch.object(sync, "resolve_openlibrary"),
        patch.object(sync, "resolve_googlebooks"),
        patch.object(sync, "link_googlebooks_titles"),
        patch.object(sync, "sync_openlibrary_editions"),
        patch.object(sync, "lookup_dnb_editions"),
        patch.object(sync, "log"),
    ):
        # No library login: the run stops after the READO and metadata steps.
        return sync.run_sync(fresh_login=Mock(), client=None, log=lambda _: None)


def test_run_sync_accepts_an_empty_reado_list() -> None:
    from library_tracker.services import sync

    def empty_abandoned(
        *, headless: bool, list_types: tuple[str, ...], **_: object
    ) -> tuple[dict, dict]:
        if list_types == ("abandoned",):
            return {"abandoned": []}, {"abandoned": {"new_entries": [], "removed_isbns": []}}
        return one_book_lists(headless=headless, list_types=list_types)

    with patch.object(sync.LibraryClient, "login", side_effect=LibraryClientError("offline")):
        report = _run_sync_with_lists(empty_abandoned)

    assert isinstance(report, sync.SyncReport)
    assert report.warnings == ["Bibliothek-Login fehlgeschlagen"]


def test_run_sync_warns_once_when_a_list_lost_all_books() -> None:
    from library_tracker.services import sync

    def emptied_wishlist(
        *, headless: bool, list_types: tuple[str, ...], **_: object
    ) -> tuple[dict, dict]:
        if list_types == ("wishlist",):
            return {"wishlist": []}, {"wishlist": {"new_entries": [], "removed_isbns": ["1", "2"]}}
        return one_book_lists(headless=headless, list_types=list_types)

    with patch.object(sync.LibraryClient, "login", side_effect=LibraryClientError("offline")):
        report = _run_sync_with_lists(emptied_wishlist)

    assert isinstance(report, sync.SyncReport)
    assert report.warnings == [
        "READO-Liste Wunschliste ist jetzt leer (vorher 2 Bücher)",
        "Bibliothek-Login fehlgeschlagen",
    ]


def test_run_sync_warns_once_when_reado_shows_a_bot_check() -> None:
    from datetime import datetime

    from library_tracker.clients.reado import ReadoBlockedError
    from library_tracker.services import sync

    calls: list[tuple[str, ...]] = []

    def blocked(*, headless: bool, list_types: tuple[str, ...], **_: object) -> tuple[dict, dict]:
        calls.append(list_types)
        raise ReadoBlockedError("Cloudflare")

    with (
        patch.object(sync.LibraryClient, "login", side_effect=LibraryClientError("offline")),
        patch.object(sync, "last_reado_read", return_value=datetime(2026, 12, 14, 2, 20)),
    ):
        report = _run_sync_with_lists(blocked)

    assert isinstance(report, sync.SyncReport)
    # The first blocked list stops the other READO lists; one warning instead of one per list.
    assert calls == [("wishlist",)]
    assert len(report.warnings) == 2
    assert report.warnings[0].startswith(
        "READO blockiert gerade den automatischen Zugriff (Cloudflare-Prüfung), "
        "verwende Listen vom 14.12.; nächster Versuch am "
    )
    assert report.warnings[1] == "Bibliothek-Login fehlgeschlagen"


def test_run_sync_skips_lists_when_the_profile_shows_a_bot_check() -> None:
    from library_tracker.services import sync

    plan = _plan(("wishlist",))
    plan.blocked = True
    with (
        patch.object(sync, "plan_reado_lists", return_value=plan),
        patch.object(sync, "sync_lists") as reado,
        patch.object(sync, "last_reado_read", return_value=None),
        patch.object(sync, "resolve_openlibrary"),
        patch.object(sync, "resolve_googlebooks"),
        patch.object(sync, "link_googlebooks_titles"),
        patch.object(sync, "sync_openlibrary_editions"),
        patch.object(sync, "lookup_dnb_editions"),
        patch.object(sync.LibraryClient, "login", side_effect=LibraryClientError("offline")),
        patch.object(sync, "log"),
    ):
        report = sync.run_sync(fresh_login=Mock(), client=None, log=lambda _: None)

    reado.assert_not_called()
    assert report.warnings[0].startswith(
        "READO blockiert gerade den automatischen Zugriff (Cloudflare-Prüfung); nächster Versuch am "
    )
    assert report.warnings[1:] == ["Bibliothek-Login fehlgeschlagen"]


def test_run_sync_pauses_reado_after_a_bot_check_and_resumes() -> None:
    from datetime import UTC, datetime, timedelta

    from library_tracker.database import open_database
    from library_tracker.repositories.reado import get_reado_block, record_reado_block
    from library_tracker.services import sync

    with open_database() as connection:
        record_reado_block(connection, datetime.now(UTC) - timedelta(hours=2))

    calls: list[tuple[str, ...]] = []

    def lists(*, headless: bool, list_types: tuple[str, ...], **_: object) -> tuple[dict, dict]:
        calls.append(list_types)
        return one_book_lists(headless=headless, list_types=list_types)

    with patch.object(sync.LibraryClient, "login", side_effect=LibraryClientError("offline")):
        paused = _run_sync_with_lists(lists)

    # The day after a block: READO is not asked and nothing warns about it.
    assert calls == []
    assert isinstance(paused, sync.SyncReport)
    assert paused.warnings == ["Bibliothek-Login fehlgeschlagen"]

    with open_database() as connection:
        connection.execute(
            "UPDATE reado_blocks SET last_attempt_at = ?",
            ((datetime.now(UTC) - timedelta(days=1)).isoformat(),),
        )
        connection.commit()
    with patch.object(sync.LibraryClient, "login", side_effect=LibraryClientError("offline")):
        _run_sync_with_lists(lists)

    # A due attempt that gets through ends the block: READO is read daily again.
    assert calls == [("wishlist",), ("abandoned",)]
    with open_database() as connection:
        assert get_reado_block(connection) is None


def test_run_sync_keeps_first_read_when_reread_is_incomplete() -> None:
    from library_tracker.services import sync

    full = {"total_entries": 30, "items": [], "loans": [], "all_titles": ["Old"], "entries": []}
    partial = {"total_entries": 10, "items": [], "loans": [], "all_titles": ["New"], "entries": []}
    client = Mock(spec=LibraryClient)
    fresh = Mock(spec=LibraryClient)
    with (
        patch.object(sync, "plan_reado_lists", return_value=_plan(("wishlist",))),
        patch.object(sync, "sync_lists", side_effect=one_book_lists),
        patch.object(sync, "resolve_openlibrary"),
        patch.object(sync, "resolve_googlebooks"),
        patch.object(sync, "link_googlebooks_titles"),
        patch.object(sync, "sync_openlibrary_editions"),
        patch.object(sync, "lookup_dnb_editions"),
        patch.object(
            sync,
            "match_wishlist_books",
            return_value={"books": 1, "searched": 1, "new_matches": 1, "errors": 0},
        ),
        patch.object(sync, "scrape_library", side_effect=[full, partial]) as scrape,
        patch.object(sync, "clean_up_merkliste", return_value=[]),
        patch.object(sync, "add_matches_to_merkliste", return_value=[("1", "New", "added")]),
        patch.object(sync, "log"),
    ):
        report = sync.run_sync(client=client, fresh_login=lambda: fresh, log=lambda _: None)

    assert scrape.call_args_list[1].args == (fresh,)  # re-read in a new session
    assert report.scrape is full
    assert report.warnings == ["Merkliste nach dem Ergänzen unvollständig gelesen"]


def test_run_sync_warns_only_about_new_merkliste_failures() -> None:
    from library_tracker.services import sync

    scrape_result = {"total_entries": 1, "items": [], "loans": [], "all_titles": [], "entries": []}
    with (
        patch.object(sync, "plan_reado_lists", return_value=_plan(("wishlist",))),
        patch.object(sync, "sync_lists", side_effect=one_book_lists),
        patch.object(sync, "resolve_openlibrary"),
        patch.object(sync, "resolve_googlebooks"),
        patch.object(sync, "link_googlebooks_titles"),
        patch.object(sync, "sync_openlibrary_editions"),
        patch.object(sync, "lookup_dnb_editions"),
        patch.object(sync, "match_wishlist_books", return_value=None),
        patch.object(sync, "scrape_library", return_value=scrape_result),
        patch.object(sync, "clean_up_merkliste", return_value=[]),
        patch.object(
            sync,
            "add_matches_to_merkliste",
            return_value=[("1", "Neu kaputt", "failed"), ("2", "Alt kaputt", "failed_again")],
        ),
        patch.object(sync, "log"),
    ):
        report = sync.run_sync(client=Mock(spec=LibraryClient), log=lambda _: None)

    assert report.warnings == [
        "1 Titel nicht auf die Merkliste gesetzt: Neu kaputt (neuer Versuch morgen, danach seltener)"
    ]
