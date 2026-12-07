"""Other books of a series found by a title search ("Westwell - hot & cold" for
"Westwell - Adam & Valerie") are neither added to nor kept on the Merkliste."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from library_tracker.clients.library import LibraryClient
from library_tracker.database import get_connection, initialize_database
from library_tracker.models import LibraryIsbnCandidateSource, MemorizePage, MerklisteEntry
from library_tracker.repositories.library_matches import (
    save_catalog_edition,
    save_edition_memorize_result,
)
from library_tracker.repositories.metadata import save_dnb_lookup
from library_tracker.titles import subtitle_conflict

WANTED = "9781111111111"
OTHER = "9783000000001"
PAGE: MemorizePage = {
    "cur_pos": "1",
    "cs_id": "cs",
    "display_type": "d",
    "selected_memorize_list": "m",
    "entries": [],
}


def _hit(title: str) -> str:
    return (
        f"<h2>{title}</h2>"
        '<a href="memorizeHitList.do?methodToCall=addToMemorizeList">in die Merkliste</a>'
        '<div class="row py-1"><div class="col-12">M1</div><div class="col-12">Sig</div>'
        '<div class="col-12">10-Zentralbibliothek</div><div class="col-12">ausleihbar</div></div>'
    )


@pytest.mark.parametrize(
    ("wanted", "found", "expected"),
    [
        (["Westwell - Adam & Valerie"], "Westwell - hot & cold", True),
        (["westwell adam valerie"], "Westwell - heavy & light", True),
        (["Westwell - Adam & Valerie"], "Westwell - Adam & Valerie", False),
        (["Westwell"], "Westwell - hot & cold", False),  # nothing to compare
        (["Altes Land"], "Altes Land : Roman", False),
        (["Altes Land: Eine Familiengeschichte"], "Altes Land - Roman", False),
        (["Red Rising - Das dunkle Zeitalter"], "Red Rising - Das dunkle Zeitalter, Teil 1", False),
        (["Dark Age"], "Red Rising - Das dunkle Zeitalter", False),  # other main title
        # A numbered later part with its own name is not the first book of a series.
        (["Red Rising", "red rising"], "Red Rising - Zeitalter des Lichts, 1", True),
        (["Red Rising"], "Red Rising - Das dunkle Zeitalter, Teil 2", True),
        (["Red Rising"], "Red Rising - Band 1", False),  # only a volume number
        (["Westwell - Adam & Valerie"], "Westwell - Adam & Valerie, Band 1", False),
        (["Nexus"], "Nexus : eine kurze Geschichte der Informationsnetzwerke", False),
        # One known title naming the same book is enough.
        (
            ["Westwell", "westwell adam valerie", "Westwell - Adam & Valerie"],
            "Westwell - Adam",
            False,
        ),
    ],
)
def test_subtitle_conflict(wanted: list[str], found: str, expected: bool) -> None:
    assert subtitle_conflict(wanted, found) is expected


@pytest.fixture
def db(tmp_path: Path):  # type: ignore[no-untyped-def]
    path = tmp_path / "db.sqlite"
    connection = get_connection(path)
    initialize_database(connection)
    connection.execute(
        "INSERT INTO reado_books VALUES (?, ?, 'f', 'l')",
        (WANTED, "https://reado.app/de/book/westwell-adam-valerie-erika-muster/9781111111111"),
    )
    connection.execute(
        "INSERT INTO reado_list_memberships VALUES (?, 'second_wishlist', 'f', 'l', 1)", (WANTED,)
    )
    connection.commit()
    save_dnb_lookup(
        connection,
        WANTED,
        title="Westwell",  # the DNB record may only carry the series name
        authors=["Muster, Erika"],
        editions=[(OTHER, "Westwell")],
        found=True,
        searched_at="now",
    )
    connection.close()
    with patch("library_tracker.database.get_connection", side_effect=lambda: get_connection(path)):
        yield path


def _status(path: Path) -> str | None:
    connection = get_connection(path)
    row = connection.execute(
        "SELECT memorize_status FROM catalog_editions WHERE isbn = ?", (OTHER,)
    ).fetchone()
    connection.close()
    return None if row is None else row[0]


def test_other_book_of_the_series_is_not_added(db: Path) -> None:
    from library_tracker.services.library_matching import (
        add_matches_to_merkliste,
        build_missing_report,
    )

    connection = get_connection(db)
    save_catalog_edition(connection, WANTED, OTHER, "dnb", "now")
    connection.close()
    client = Mock(spec=LibraryClient)
    client.search_catalog_by_isbn.return_value = ["https://opac/hit/1"]
    client.get_page.return_value = (_hit("Westwell - hot &amp; cold"), "https://opac/hit/1")

    results = add_matches_to_merkliste([], client, progress=lambda _: None)

    assert results == [(WANTED, "Westwell - hot & cold", "other_title")]
    client.add_to_memorize_list.assert_not_called()
    assert add_matches_to_merkliste([], client, progress=lambda _: None) == []
    rows, _ = build_missing_report()
    # Listed by /fehlend like a book without any catalog hit.
    assert [row["category"] for row in rows] in (["not_found"], ["searching"])


def test_same_title_from_an_isbn_linked_work_is_added(db: Path) -> None:
    """Editions of an Open Library work found by ISBN are not checked: a translation
    may carry another subtitle."""
    from library_tracker.services.library_matching import add_matches_to_merkliste

    connection = get_connection(db)
    save_catalog_edition(connection, WANTED, OTHER, "openlibrary_confirmed", "now")
    connection.close()
    client = Mock(spec=LibraryClient)
    client.search_catalog_by_isbn.return_value = ["https://opac/hit/1"]
    client.get_page.return_value = (_hit("Westwell - hot &amp; cold"), "https://opac/hit/1")

    results = add_matches_to_merkliste([], client, progress=lambda _: None)

    assert results == [(WANTED, "Westwell - hot & cold", "added")]


def _wrongly_added(path: Path) -> None:
    connection = get_connection(path)
    save_catalog_edition(connection, WANTED, OTHER, "dnb", "now")
    save_edition_memorize_result(
        connection, WANTED, OTHER, "added", "Westwell - hot & cold", ["M1"], "now"
    )
    connection.close()


def test_wrongly_added_book_is_removed_from_the_merkliste(db: Path) -> None:
    from library_tracker.services.merkliste_cleanup import remove_other_books_from_merkliste

    _wrongly_added(db)
    client = Mock(spec=LibraryClient)
    client.remove_entries.return_value = True
    entries: list[MerklisteEntry] = [
        {"title": "Westwell - hot & cold", "uuid": "u1", "page": PAGE, "media_numbers": ["M1"]},
        {"title": "Anderes Buch", "uuid": "u2", "page": PAGE, "media_numbers": ["M2"]},
    ]

    results = remove_other_books_from_merkliste(entries, client, progress=lambda _: None)

    assert results == [(WANTED, "Westwell - hot & cold", "removed")]
    client.remove_entries.assert_called_once_with(["u1"])
    assert _status(db) == "other_title"
    # Done once: the next run neither removes nor re-adds it.
    assert remove_other_books_from_merkliste(entries, client, progress=lambda _: None) == []


def test_failed_removal_of_a_wrong_book_is_retried(db: Path) -> None:
    from library_tracker.services.merkliste_cleanup import remove_other_books_from_merkliste

    _wrongly_added(db)
    client = Mock(spec=LibraryClient)
    client.remove_entries.return_value = False
    entries: list[MerklisteEntry] = [
        {"title": "Westwell - hot & cold", "uuid": "u1", "page": PAGE, "media_numbers": ["M1"]},
    ]

    results = remove_other_books_from_merkliste(entries, client, progress=lambda _: None)

    assert results == [(WANTED, "Westwell - hot & cold", "failed")]
    assert _status(db) == "added"
    client.remove_entries.return_value = True
    results = remove_other_books_from_merkliste(entries, client, progress=lambda _: None)
    assert results == [(WANTED, "Westwell - hot & cold", "removed")]
    assert _status(db) == "other_title"


def test_entry_that_was_already_on_the_merkliste_is_kept(db: Path) -> None:
    """Only entries library-tracker put there itself are removed."""
    from library_tracker.services.merkliste_cleanup import remove_other_books_from_merkliste

    connection = get_connection(db)
    save_catalog_edition(connection, WANTED, OTHER, "dnb", "now")
    save_edition_memorize_result(
        connection, WANTED, OTHER, "already_listed", "Westwell - hot & cold", ["M1"], "now"
    )
    connection.close()
    client = Mock(spec=LibraryClient)
    entries: list[MerklisteEntry] = [
        {"title": "Westwell - hot & cold", "uuid": "u1", "page": PAGE, "media_numbers": ["M1"]},
    ]

    assert remove_other_books_from_merkliste(entries, client, progress=lambda _: None) == []
    client.remove_entries.assert_not_called()
    assert _status(db) == "other_title"


def _added(
    path: Path, isbn: str, title: str, media: str, source: LibraryIsbnCandidateSource = "dnb"
) -> None:
    connection = get_connection(path)
    save_catalog_edition(connection, WANTED, isbn, source, "now")
    save_edition_memorize_result(connection, WANTED, isbn, "added", title, [media], "now")
    connection.close()


@pytest.mark.parametrize(
    ("title", "pages"),
    [("Westwell - Adam & Valerie", 47), ("Westwell - Adam & Valerie : Graphic Novel", None)],
)
def test_short_edition_added_earlier_is_removed(db: Path, title: str, pages: int | None) -> None:
    """Graphic novels and editions under 80 pages added before they were skipped."""
    from library_tracker.services.merkliste_cleanup import remove_other_books_from_merkliste

    _added(db, OTHER, title, "M1", source="openlibrary_confirmed")
    client = Mock(spec=LibraryClient)
    client.remove_entries.return_value = True
    entries: list[MerklisteEntry] = [
        {"title": title, "uuid": "u1", "page": PAGE, "media_numbers": ["M1"], "pages": pages},
        {"title": "Anderes Buch", "uuid": "u2", "page": PAGE, "media_numbers": ["M2"]},
    ]

    results = remove_other_books_from_merkliste(entries, client, progress=lambda _: None)

    assert results == [(WANTED, title, "removed")]
    client.remove_entries.assert_called_once_with(["u1"])
    assert _status(db) == "other_title"
    assert remove_other_books_from_merkliste(entries, client, progress=lambda _: None) == []


def test_long_edition_and_the_reado_edition_are_kept(db: Path) -> None:
    """The exact READO ISBN stays even when it is short; long editions stay too."""
    from library_tracker.services.merkliste_cleanup import remove_other_books_from_merkliste

    _added(db, WANTED, "Westwell - Adam & Valerie", "M0", source="reado")
    _added(db, OTHER, "Westwell - Adam & Valerie", "M1")
    client = Mock(spec=LibraryClient)
    entries: list[MerklisteEntry] = [
        {"title": "Westwell", "uuid": "u0", "page": PAGE, "media_numbers": ["M0"], "pages": 40},
        {"title": "Westwell", "uuid": "u1", "page": PAGE, "media_numbers": ["M1"], "pages": 320},
    ]

    assert remove_other_books_from_merkliste(entries, client, progress=lambda _: None) == []
    client.remove_entries.assert_not_called()
    assert _status(db) == "added"


def test_short_edition_that_is_also_the_reado_edition_is_kept(db: Path) -> None:
    """Same catalog record as the READO ISBN: the entry stays."""
    from library_tracker.services.merkliste_cleanup import remove_other_books_from_merkliste

    _added(db, WANTED, "Westwell - Adam & Valerie", "M1", source="reado")
    _added(db, OTHER, "Westwell - Adam & Valerie", "M1")
    client = Mock(spec=LibraryClient)
    entries: list[MerklisteEntry] = [
        {"title": "Westwell", "uuid": "u1", "page": PAGE, "media_numbers": ["M1"], "pages": 47},
    ]

    assert remove_other_books_from_merkliste(entries, client, progress=lambda _: None) == []
    client.remove_entries.assert_not_called()
