import pytest

from library_tracker.parsers.library import (
    classify_item,
    clean_text,
    extract_csid,
    extract_due_date,
    is_orderable,
    normalize_copy_status,
    parse_availability_page,
    parse_catalog_hit_urls,
    parse_loan_dates,
    parse_loans,
    parse_memorize_page,
)


def test_text_and_status_helpers() -> None:
    assert clean_text("  hallo\n welt ") == "hallo welt"
    # Twice-escaped OPAC text keeps no entity.
    assert clean_text("Romane &amp; Werke A-Z") == "Romane & Werke A-Z"
    assert extract_due_date("entliehen bis 15.08.2026") == "15.08.2026"
    assert extract_due_date("kein Datum") is None
    assert normalize_copy_status("bereits bestellt") == "bestellt"
    assert normalize_copy_status("Verfügbar") == "ausleihbar"
    assert normalize_copy_status("unbekannter Text") == "unbekannt"


def test_parse_availability_page_and_classification() -> None:
    html = """
    <h2>Mein Testbuch</h2>
    <div class="row py-1">
      <div class="col-12">123</div><div class="col-12">ABC</div>
      <div class="col-12">10-Zentralbibliothek</div>
      <div class="col-12">Ausleihbar</div>
    </div>
    """
    item = parse_availability_page(html)
    assert item["title"] == "Mein Testbuch"
    assert item["overall_status"] == "ausleihbar"
    assert item["copies"][0]["media_number"] == "123"
    assert classify_item([]) == "unbekannt"


def test_parse_availability_page_recovers_due_date_from_link() -> None:
    html = """
    <h2>Test</h2>
    <div class="row py-1">
      <div class="col-12">123</div><div class="col-12">ABC</div>
      <div class="col-12">Vegesack</div>
      <div class="col-12"><a href="#">entliehen bis 20.08.2026</a></div>
    </div>
    """
    copy = parse_availability_page(html)["copies"][0]
    assert copy["status"] == "entliehen"
    assert copy["due_date"] == "20.08.2026"


def test_status_shown_as_link_in_a_pickup_library_session() -> None:
    """Session started with a pickup library (orders): the status is a link with a
    hidden tooltip. "Unsichtbare Frauen" (2026-12-13) was refused as loaned
    everywhere because the link text was dropped."""

    def row(number: str, branch: str, method: str, text: str, tooltip: str) -> str:
        return f"""
        <div class="row border-bottom py-1">
          <div class="col-12">{number}</div><div class="col-12">Soz 503 C</div>
          <div class="col-12">{branch}</div>
          <div class="col-12"><div><a class="tt"
            href="/webOPACClient/availability.do?methodToCall={method}&amp;mednr={number}">{text}<span>{tooltip}</span></a></div></div>
        </div>"""

    html = "<h2>Test</h2>" + "".join(
        [
            row(
                "111",
                "10-Zentralbibliothek / 2.OG",
                "doVormerkung",
                "entliehen bis 08.12.2026 (gesamte Vormerkungen: 0)",
                "Exemplar 111 vormerken",
            ),
            row(
                "222",
                "20-Osterholz / Gesellschaft",
                "doBestellung",
                "bestellbar",
                "Exemplar 222 bestellen",
            ),
        ]
    )
    item = parse_availability_page(html)
    central, branch = item["copies"]
    assert (central["status"], central["status_text"], central["due_date"]) == (
        "entliehen",
        "entliehen bis 08.12.2026",
        "08.12.2026",
    )
    assert (branch["status"], branch["status_text"]) == ("bestellbar", "bestellbar")
    assert item["overall_status"] == "bestellbar"


def test_parse_loans_and_dates() -> None:
    html = """
    <div class="row border-bottom">
      <span class="d-block"><strong>Beispielroman</strong></span>
      <span class="d-block">Erika Muster</span>
      <span class="d-block">2090411478</span>
      <span class="d-block"> / S Hewl Fantasy</span>
      <span class="d-block">Verlängerung noch nicht möglich.</span>
      <div class="d-none d-md-block col-md-3">11.08.2026 - 01.09.2026<br>10-Zentralbibliothek</div>
    </div>
    """
    loan = parse_loans(html)[0]
    assert loan["title"] == "Beispielroman"
    assert loan["signature"] == "S Hewl Fantasy"
    assert loan["due_date"] == "01.09.2026"
    assert parse_loan_dates("keine Daten") == (None, None, "keine Daten")


def test_parse_memorize_page() -> None:
    html = """
    <form id="MemorizeBean">
      <input name="selectedMemorizeList" value=""><input name="displayType" value="short">
      <input name="CSId" value="test-csid">
      <div class="row border-bottom">
        <input type="checkbox" name="selectedMemListentries[0]" value="uuid-1">
        <a href="/webOPACClient/availability.do?methodToCall=runMemorizeAvailability">Titel</a>
      </div>
    </form>
    """
    page = parse_memorize_page(html, 1)
    assert page["cs_id"] == "test-csid"
    assert page["entries"][0]["uuid"] == "uuid-1"
    assert page["entries"][0]["field"] == "selectedMemListentries[0]"
    assert page["entries"][0]["availability_link"].startswith("https://opac.stabi-hb.de/")


def test_extract_csid() -> None:
    assert extract_csid('<input name="CSId" value="abc">') == "abc"
    with pytest.raises(ValueError, match="CSId"):
        extract_csid("<html></html>")


def test_parse_catalog_hits() -> None:
    direct = "https://opac.stabi-hb.de/webOPACClient/singleHit.do?identifier=123"
    assert parse_catalog_hit_urls("", direct) == [direct]

    html = """
    <a href="singleHit.do?methodToCall=showHit&identifier=one">A</a>
    <a href="singleHit.do?methodToCall=showHit&identifier=two">B</a>
    """
    assert (
        len(parse_catalog_hit_urls(html, "https://opac.stabi-hb.de/webOPACClient/search.do")) == 2
    )

    # All hits of one list share the search identifier; the position tells them apart.
    same_search = """
    <a href="singleHit.do?methodToCall=showHit&curPos=1&identifier=-1_FT_9">A</a>
    <a href="singleHit.do?methodToCall=showHit&curPos=1&identifier=-1_FT_9">A again</a>
    <a href="singleHit.do?methodToCall=showHit&curPos=2&identifier=-1_FT_9">B</a>
    """
    hits = parse_catalog_hit_urls(same_search, "https://opac.stabi-hb.de/webOPACClient/search.do")
    assert [hit.split("curPos=")[1][0] for hit in hits] == ["1", "2"]

    single_html = """
    <a href="/webOPACClient/singleHit.do?methodToCall=activateTab&tab=showTitleActive">Titel</a>
    """
    assert parse_catalog_hit_urls(
        single_html,
        "https://opac.stabi-hb.de/webOPACClient/search.do",
    ) == [
        "https://opac.stabi-hb.de/webOPACClient/singleHit.do?methodToCall=activateTab&tab=showTitleActive"
    ]


def test_prison_library_copies_are_not_orderable() -> None:
    def copy(branch: str, status: str = "ausleihbar") -> dict[str, object]:
        return {
            "media_number": "1",
            "signature": "",
            "branch": branch,
            "status_text": status,
            "status": status,
            "due_date": None,
            "is_central": "Zentralbibliothek" in branch,
        }

    jva = copy("Bibliothek i.d. JVA nicht online")
    assert classify_item([copy("10-Zentralbibliothek", "entliehen"), jva]) == "entliehen"  # type: ignore[list-item]
    assert classify_item([jva, copy("Vahr")]) == "bestellbar"  # type: ignore[list-item]
    reference = copy("Krimibibliothek Präsenzbestand")
    assert classify_item([reference]) == "entliehen"  # type: ignore[list-item]
    assert classify_item([copy("10-Zentralbibliothek Präsenzbestand")]) == "entliehen"  # type: ignore[list-item]
    # E-books are not shown, neither as Bestellbar nor as a branch.
    ebook = copy("Online-Zweigstelle")
    assert classify_item([ebook]) == "entliehen"  # type: ignore[list-item]
    assert not is_orderable(ebook)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("html", "pages"),
    [
        ("<dt>Umfang</dt><dd>347 S. : Ill.</dd>", 347),
        ("<td>Umfang:</td><td>XII, 512 Seiten</td><td>ISBN 978-3-16-148410-0</td>", 512),
        ("<p>Jahr 2021</p><p>1. Auflage, 288 Seiten</p>", 288),
        ("<p>Signatur 2.OG Dom-Flügel, Jahr 2021</p>", None),
    ],
)
def test_parse_page_count(html: str, pages: int | None) -> None:
    from library_tracker.parsers.library import parse_page_count

    assert parse_page_count(html) == pages
