import pytest

from library_tracker.clients.reado import ReadoError, entries_from_hrefs, parse_book_href, read_list


def test_parse_book_href() -> None:
    assert parse_book_href("/de/book/pause-lena-kupke/9780000000106") == {
        "isbn13": "9780000000106",
        "reado_url": "https://reado.app/de/book/pause-lena-kupke/9780000000106",
    }
    assert parse_book_href("https://example.com/de/book/test/9780000000106") is None


def test_entries_from_hrefs_deduplicates() -> None:
    entries = entries_from_hrefs(
        [
            "/de/book/a/9780000000106",
            "/de/book/a/9780000000106?source=list",
            "/en/book/b/9790000000107",
        ]
    )
    assert [entry["isbn13"] for entry in entries] == ["9780000000106", "9790000000107"]


def test_read_list_rejects_wrong_url() -> None:
    with pytest.raises(ReadoError, match="Expected a public https://reado.app"):
        read_list("https://example.com/list")


def test_describe_url_hides_parameter_values() -> None:
    from library_tracker.clients.reado import _describe_url

    described = _describe_url("https://reado.app/de/lists/abc?source=profile&userId=secret")
    assert described == "Pfad '/de/lists/abc', Parameter ['source', 'userId']"
    assert "secret" not in described


LIST_URL = "https://reado.app/de/lists/abc?source=profile&userId=x"


@pytest.mark.parametrize(
    "text",
    [
        "Abgebrochen\nDu hast noch keine Bücher in dieser Liste.",
        "Abgebrochen · 0 Bücher",
        "Diese Liste ist leer",
        "This list is empty",
        "No books yet",
    ],
)
def test_empty_list_page_is_recognized(text: str) -> None:
    from library_tracker.clients.reado import looks_like_empty_list

    assert looks_like_empty_list(LIST_URL, "https://reado.app/de/lists/abc", 200, text)


@pytest.mark.parametrize(
    ("final_url", "status", "text"),
    [
        # Page loaded but shows neither books nor an empty-list message (slow or broken page).
        ("https://reado.app/de/lists/abc", 200, "Abgebrochen"),
        ("https://reado.app/de/lists/abc", 200, "Abgebrochen · 10 Bücher"),
        # Redirect away from the list (missing userId, logged out) or an error page.
        ("https://reado.app/de/_wishlist", 200, "Keine Bücher"),
        ("https://reado.app/de/lists/abc", 404, "Keine Bücher"),
        ("https://reado.app/de/lists/abc", None, "Keine Bücher"),
    ],
)
def test_failed_list_page_is_not_empty(final_url: str, status: int | None, text: str) -> None:
    from library_tracker.clients.reado import looks_like_empty_list

    assert not looks_like_empty_list(LIST_URL, final_url, status, text)


@pytest.mark.parametrize(
    ("status", "title", "html", "expected"),
    [
        (403, "Just a moment...", "", True),
        (200, "Einen Moment bitte…", "", True),
        (403, "", '<script src="https://challenges.cloudflare.com/x.js"></script>', True),
        (200, "READO", '<a href="/de/book/x/9783000000000">Buch</a>', False),
        (404, "Seite nicht gefunden", "<p>404</p>", False),
    ],
)
def test_bot_check_page_is_recognized(status: int, title: str, html: str, expected: bool) -> None:
    from library_tracker.clients.reado import looks_like_bot_check

    assert looks_like_bot_check(status, title, html) is expected
