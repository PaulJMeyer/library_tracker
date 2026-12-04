from pathlib import Path

import pytest

from library_tracker.models import Copy, CopyStatus, Item, Loan
from library_tracker.output import (
    format_copy_line,
    format_results_markdown,
    format_status_summary,
    print_loans_console,
    print_results_console,
    write_results_markdown,
)


def make_copy(
    status_text: str,
    due_date: str | None,
    *,
    status: CopyStatus = "entliehen",
    branch: str = "10-Zentralbibliothek",
) -> Copy:
    return {
        "media_number": "1",
        "signature": "sig",
        "branch": branch,
        "status_text": status_text,
        "status": status,
        "due_date": due_date,
        "is_central": "10-Zentralbibliothek" in branch,
    }


def make_item(
    title: str,
    status: CopyStatus,
    copies: list[Copy] | None = None,
) -> Item:
    return {
        "title": title,
        "overall_status": status,
        "copies": copies or [],
    }


def test_format_copy_line_no_due_date() -> None:
    copy = make_copy(
        "ausleihbar",
        due_date=None,
        status="ausleihbar",
    )

    assert format_copy_line(copy) == "10-Zentralbibliothek | ausleihbar"


def test_format_copy_line_due_date_not_in_status_text() -> None:
    copy = make_copy("entliehen", due_date="20.08.2026")

    assert format_copy_line(copy) == "10-Zentralbibliothek | entliehen (fällig bis 20.08.2026)"


def test_format_copy_line_due_date_already_in_status_text() -> None:
    copy = make_copy(
        "entliehen bis 16.08.2026",
        due_date="16.08.2026",
    )

    assert format_copy_line(copy) == "10-Zentralbibliothek | entliehen bis 16.08.2026"


def test_format_status_summary_counts_and_lists_titles() -> None:
    items: list[Item] = [
        make_item("Buch A", "ausleihbar"),
        make_item("Buch B", "bestellbar"),
        make_item("Buch C", "ausleihbar"),
        make_item("Buch D", "entliehen"),
    ]

    lines = format_status_summary(items)

    assert "Ausleihbar (2):" in lines
    assert "  - Buch A" in lines
    assert "  - Buch C" in lines
    assert "Bestellbar (1):" in lines
    assert "  - Buch B" in lines
    assert "Buch D" not in "\n".join(lines)


def test_format_status_summary_empty_status_shows_placeholder() -> None:
    items: list[Item] = [make_item("Buch A", "entliehen")]

    lines = format_status_summary(items)

    assert "Ausleihbar (0):" in lines
    assert "Bestellbar (0):" in lines
    assert lines.count("  - (keine)") == 2


def test_format_results_markdown_contains_summary_and_details() -> None:
    available_copy = make_copy(
        "ausleihbar",
        due_date=None,
        status="ausleihbar",
    )
    items: list[Item] = [
        make_item("Buch A", "ausleihbar", [available_copy]),
        make_item("Buch B", "bestellbar"),
    ]

    result = format_results_markdown(items)

    assert "# Merkliste – Verfügbarkeit" in result
    assert "## Übersicht" in result
    assert "**Ausleihbar (1):**" in result
    assert "- Buch A" in result
    assert "**Bestellbar (1):**" in result
    assert "- Buch B" in result
    assert "## Details" in result
    assert "## [Ausleihbar] Buch A" in result
    assert "- 10-Zentralbibliothek | ausleihbar" in result


def test_format_results_markdown_empty_items() -> None:
    result = format_results_markdown([])

    assert "**Ausleihbar (0):**" in result
    assert "**Bestellbar (0):**" in result
    assert result.count("- (keine)") == 2


def test_write_results_markdown(tmp_path: Path) -> None:
    path = tmp_path / "results.md"

    write_results_markdown([], path)

    result = path.read_text(encoding="utf-8")
    assert "# Merkliste – Verfügbarkeit" in result


def test_print_results_console(
    capsys: pytest.CaptureFixture[str],
) -> None:
    copy = make_copy(
        "ausleihbar",
        due_date=None,
        status="ausleihbar",
    )
    items: list[Item] = [
        make_item("Testbuch", "ausleihbar", [copy]),
    ]

    print_results_console(items)

    output = capsys.readouterr().out
    assert "=== Übersicht ===" in output
    assert "Testbuch" in output
    assert "=== Details ===" in output
    assert "[AUSLEIHBAR] Testbuch" in output
    assert "10-Zentralbibliothek | ausleihbar" in output


def test_print_loans_console(
    capsys: pytest.CaptureFixture[str],
) -> None:
    loans: list[Loan] = [
        {
            "title": "Beispielroman",
            "author": "Erika Muster",
            "media_number": "123",
            "signature": "S Hewl",
            "branch": "Zentralbibliothek",
            "borrowed_since": "11.08.2026",
            "due_date": "01.09.2026",
            "renewal_note": "Verlängerung noch nicht möglich.",
        },
        {
            "title": "Unbekannte Daten",
            "author": "Autor",
            "media_number": "456",
            "signature": "ABC",
            "branch": "Vegesack",
            "borrowed_since": None,
            "due_date": None,
            "renewal_note": "",
        },
    ]

    print_loans_console(loans)

    output = capsys.readouterr().out
    assert "Kontoübersicht: Ausgeliehene Medien (2)" in output
    assert "Beispielroman (Erika Muster)" in output
    assert "Ausgeliehen seit: 11.08.2026 | Fällig: 01.09.2026" in output
    assert "Ausgeliehen seit: ? | Fällig: ?" in output


def test_format_telegram_message_lists_only_available_and_orderable() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message

    items = [
        make_item(
            "¬Die Zeitmaschine",
            "ausleihbar",
            [
                make_copy(
                    "ausleihbar",
                    None,
                    status="ausleihbar",
                    branch="10-Zentralbibliothek / 1.OG Romane A-Z",
                ),
                make_copy(
                    "entliehen bis 01.12.2026",
                    "01.12.2026",
                    branch="10-Zentralbibliothek / 1.OG Romane nach Themen",
                ),
            ],
        ),
        make_item(
            "Krieg & Frieden",
            "bestellbar",
            [
                make_copy("entliehen", None, branch="10-Zentralbibliothek / 1.OG"),
                make_copy(
                    "andere Zweigstelle (ausleihbar)",
                    None,
                    status="ausleihbar",
                    branch="21-Vahr / Romane",
                ),
                make_copy(
                    "andere Zweigstelle (entliehen)",
                    None,
                    branch="60-Vegesack / Romane",
                ),
            ],
        ),
    ]

    message = format_telegram_message(items, today=datetime.date(2026, 11, 24))

    assert message == "\n".join(
        [
            "<b>📚 Merkliste – 24.11.2026</b>",
            "",
            "<b>Ausleihbar in der Zentralbibliothek (1)</b>",
            "• Die Zeitmaschine",
            "",
            "<b>Bestellbar aus anderen Zweigstellen (1)</b>",
            "• Krieg &amp; Frieden",
        ]
    )


def test_format_telegram_message_marks_empty_sections() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message

    message = format_telegram_message([], today=datetime.date(2026, 11, 24))

    assert message.count("– keine –") == 2


def test_format_telegram_message_puts_second_wishlist_in_own_section() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message

    central = "10-Zentralbibliothek / 1.OG Romane A-Z"
    items = [
        make_item(
            "Eigenes Buch",
            "ausleihbar",
            [make_copy("ausleihbar", None, status="ausleihbar", branch=central)],
        ),
        make_item(
            "¬Das zweite Buch",
            "ausleihbar",
            [make_copy("ausleihbar", None, status="ausleihbar", branch=central)],
        ),
        make_item(
            "Gemeinsames Buch",
            "ausleihbar",
            [make_copy("ausleihbar", None, status="ausleihbar", branch=central)],
        ),
    ]

    message = format_telegram_message(
        items,
        today=datetime.date(2026, 11, 27),
        second_wishlist_titles=["Das zweite Buch", "Gemeinsames Buch"],
        own_wishlist_titles=["Eigenes Buch", "Gemeinsames Buch"],
        second_wishlist_heading="Von Annas Wunschliste:",
    )

    assert message == "\n".join(
        [
            "<b>📚 Merkliste – 27.11.2026</b>",
            "",
            "<b>Ausleihbar in der Zentralbibliothek (2)</b>",
            "• Eigenes Buch",
            "• Gemeinsames Buch",
            "",
            "<b>Bestellbar aus anderen Zweigstellen (0)</b>",
            "– keine –",
            "",
            "<b>Von Annas Wunschliste:</b>",
            "",
            "<b>Ausleihbar in der Zentralbibliothek (2)</b>",
            "• Das zweite Buch",
            "• Gemeinsames Buch",
            "",
            "<b>Bestellbar aus anderen Zweigstellen (0)</b>",
            "– keine –",
        ]
    )


def test_format_match_report_summarizes_reasons() -> None:
    from library_tracker.output import format_match_report

    report = format_match_report(
        [
            {
                "isbn13": "9781111111111",
                "title": "¬Der gefundene Roman",
                "metadata": "Open Library",
                "reason": None,
                "candidate_count": 3,
                "searched_count": 2,
                "match": {"isbn": "9783333333333", "source": "openlibrary_confirmed"},
                "memorize_status": "added",
            },
            {
                "isbn13": "9782222222222",
                "title": "Missing Book",
                "metadata": "nicht gefunden",
                "reason": "Weder Open Library, Google Books noch DNB kennen die ISBN",
                "candidate_count": 1,
                "searched_count": 1,
                "match": None,
                "memorize_status": None,
            },
            {
                "isbn13": "9783333333333",
                "title": "Faust",
                "metadata": "Open Library + DNB",
                "reason": None,
                "candidate_count": 40,
                "searched_count": 15,
                "match": None,
                "memorize_status": None,
            },
        ]
    )

    assert "9781111111111 | Der gefundene Roman" in report
    assert "Katalog: gefunden mit 9783333333333 (deutsche Druckausgabe)" in report
    assert "Merkliste: von library-tracker hinzugefügt" in report
    assert "Katalog: nicht gefunden" in report
    assert "Katalog: noch nicht gefunden, 25 ISBN(s) offen (match-books)" in report
    assert "Im Katalog gefunden: 1/3" in report
    assert "Noch ISBNs offen: 1 Bücher" in report
    assert "1x Weder Open Library, Google Books noch DNB kennen die ISBN" in report


def test_format_telegram_message_lists_added_titles_and_warnings() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message

    message = format_telegram_message(
        [],
        today=datetime.date(2026, 11, 25),
        added_titles=["¬Der Adept"],
        warnings=["DNB fehlgeschlagen"],
        review_titles=["Faust, Band 3"],
        removed_titles=["¬Der Fremde"],
    )

    assert "<b>Neu auf der Merkliste (1)</b>\n• Der Adept" in message
    assert "<b>Von der Merkliste entfernt (1)</b>\n• Der Fremde" in message
    assert "<b>Bitte prüfen, nicht hinzugefügt (1)</b>\n• Faust, Band 3" in message
    assert message.endswith("⚠️ <i>DNB fehlgeschlagen</i>")


def test_format_telegram_item_shows_page_count() -> None:
    from library_tracker.telegram_messages import format_telegram_item

    item = {
        "title": "Nexus",
        "overall_status": "ausleihbar",
        "pages": 640,
        "copies": [
            {
                "media_number": "1",
                "signature": "",
                "branch": "10-Zentralbibliothek / 2.OG Dom-Flügel",
                "status_text": "ausleihbar",
                "status": "ausleihbar",
                "due_date": None,
                "is_central": True,
            }
        ],
    }
    line = format_telegram_item(item)  # type: ignore[arg-type]
    assert line == "• Nexus · 640 S."


def test_merge_duplicate_items_shows_each_book_once() -> None:
    from library_tracker.output import merge_duplicate_items

    central = make_copy(
        "ausleihbar", None, status="ausleihbar", branch="10-Zentralbibliothek / 1.OG Romane"
    )
    vahr = make_copy("ausleihbar", None, status="ausleihbar", branch="21-Vahr / Romane")
    paperback = make_item("¬Der Beispielroman : Roman", "bestellbar", [vahr])
    hardcover = make_item("Der Beispielroman", "ausleihbar", [central])
    hardcover["pages"] = 320
    other = make_item("Ein anderes Buch", "bestellbar", [vahr])

    merged = merge_duplicate_items([paperback, other, hardcover])

    assert [item["title"] for item in merged] == ["Der Beispielroman", "Ein anderes Buch"]
    assert merged[0]["overall_status"] == "ausleihbar"
    assert merged[0]["copies"] == [central, vahr]
    assert merged[0].get("pages") == 320


def test_merge_duplicate_items_keeps_different_volumes_apart() -> None:
    from library_tracker.output import merge_duplicate_items

    items = [
        make_item("Die Saga : Band 1", "ausleihbar"),
        make_item("Die Saga : Band 2", "ausleihbar"),
    ]

    assert len(merge_duplicate_items(items)) == 2


def test_format_telegram_message_lists_duplicate_editions_once() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message

    items = [
        make_item(
            "Der Beispielroman",
            "ausleihbar",
            [
                make_copy(
                    "ausleihbar", None, status="ausleihbar", branch="10-Zentralbibliothek / 1.OG"
                )
            ],
        ),
        make_item(
            "¬Der Beispielroman",
            "ausleihbar",
            [
                make_copy(
                    "ausleihbar", None, status="ausleihbar", branch="10-Zentralbibliothek / 2.OG"
                )
            ],
        ),
    ]

    message = format_telegram_message(items, today=datetime.date(2026, 11, 24))

    assert "<b>Ausleihbar in der Zentralbibliothek (1)</b>" in message
    assert "• Der Beispielroman" in message


def test_format_status_summary_lists_duplicate_editions_once() -> None:
    items = [make_item("Buch A", "ausleihbar"), make_item("Buch A : Roman", "bestellbar")]

    lines = format_status_summary(items)

    assert "Ausleihbar (1):" in lines
    assert "Bestellbar (0):" in lines


def test_merge_duplicate_items_keeps_books_of_a_series_apart() -> None:
    from library_tracker.output import merge_duplicate_items

    items = [
        make_item("Die Reihe - Das dunkle Zeitalter, Teil 1", "ausleihbar"),
        make_item("Die Reihe - Zeitalter des Lichts, 1", "bestellbar"),
    ]

    assert len(merge_duplicate_items(items)) == 2


def test_merge_duplicate_items_ignores_leading_article() -> None:
    from library_tracker.output import merge_duplicate_items

    items = [
        make_item("Krieg der Welten", "ausleihbar"),
        make_item("Der Krieg der Welten", "bestellbar"),
    ]

    assert [item["title"] for item in merge_duplicate_items(items)] == ["Krieg der Welten"]


def test_format_telegram_message_lists_added_editions_once() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message

    message = format_telegram_message(
        [],
        today=datetime.date(2026, 11, 28),
        added_titles=["Ein Roman", "Ein Roman", "¬Der Adept"],
    )

    assert "<b>Neu auf der Merkliste (2)</b>\n• Ein Roman\n• Der Adept" in message


def _loan(title: str, due_date: str | None) -> Loan:
    loan: Loan = {
        "title": title,
        "author": "Erika Muster",
        "media_number": "M1",
        "signature": "Rom",
        "branch": "Zentralbibliothek",
        "borrowed_since": "01.11.2026",
        "due_date": due_date,
        "renewal_note": "",
    }
    return loan


def test_due_soon_loans_keeps_next_three_days_and_overdue() -> None:
    import datetime

    from library_tracker.telegram_messages import due_soon_loans

    loans = [
        _loan("Später", "06.12.2026"),
        _loan("In drei Tagen", "05.12.2026"),
        _loan("Überfällig", "01.12.2026"),
        _loan("Ohne Datum", None),
        _loan("Kaputtes Datum", "32.13.2026"),
    ]

    due = due_soon_loans(loans, datetime.date(2026, 12, 2))

    assert [loan["title"] for loan, _ in due] == ["Überfällig", "In drei Tagen"]


def test_format_telegram_message_lists_due_loans_first() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message

    loans = [
        _loan("In zwei Tagen", "04.12.2026"),
        _loan("¬Der Heutige", "02.12.2026"),
        _loan("Morgen & so", "03.12.2026"),
        _loan("Gestern", "01.12.2026"),
        _loan("Nächste Woche", "09.12.2026"),
    ]

    message = format_telegram_message([], today=datetime.date(2026, 12, 2), loans=loans)

    assert message.split("\n")[:8] == [
        "<b>📚 Merkliste – 02.12.2026</b>",
        "",
        "<b>⏰ Bald zurückgeben (4)</b>",
        "• Gestern – überfällig seit 01.12.",
        "• Der Heutige – fällig heute (02.12.)",
        "• Morgen &amp; so – fällig morgen (03.12.)",
        "• In zwei Tagen – fällig in 2 Tagen (04.12.)",
        "",
    ]
    assert "Nächste Woche" not in message


def test_format_telegram_message_without_due_loans_has_no_reminder() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message

    message = format_telegram_message(
        [], today=datetime.date(2026, 12, 2), loans=[_loan("Später", "20.12.2026")]
    )

    assert "Bald zurückgeben" not in message


def test_format_telegram_message_sorts_by_pages_and_shortens_titles() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message

    central = make_copy(
        "ausleihbar", None, status="ausleihbar", branch="10-Zentralbibliothek / 1.OG Romane"
    )
    items = [
        make_item("Ohne Seitenzahl", "ausleihbar", [central]),
        {**make_item("¬Das dicke Buch : Roman", "ausleihbar", [central]), "pages": 800},
        {**make_item("Das dünne Buch", "ausleihbar", [central]), "pages": 120},
    ]

    message = format_telegram_message(items, today=datetime.date(2026, 12, 3))  # type: ignore[arg-type]

    assert (
        "\n".join(
            [
                "• Das dünne Buch · 120 S.",
                "• Das dicke Buch · 800 S.",
                "• Ohne Seitenzahl",
            ]
        )
        in message
    )


def test_format_telegram_message_marks_books_new_since_last_overview() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message, overview_book_keys

    central = make_copy(
        "ausleihbar", None, status="ausleihbar", branch="10-Zentralbibliothek / 1.OG Romane"
    )
    vahr = make_copy("ausleihbar", None, status="ausleihbar", branch="21-Vahr / Romane")
    yesterday = [
        make_item("Altes Buch", "ausleihbar", [central]),
        make_item("Wandernder Band", "bestellbar", [vahr]),
    ]
    today = [
        make_item("Altes Buch", "ausleihbar", [central]),
        make_item("Wandernder Band", "ausleihbar", [central]),
        make_item("Frisches Buch", "bestellbar", [vahr]),
    ]

    message = format_telegram_message(
        today,
        today=datetime.date(2026, 12, 3),
        previous_books=set(overview_book_keys(yesterday)),
    )

    assert "• Altes Buch\n" in message
    assert "• 🆕 Wandernder Band" in message
    assert "• 🆕 Frisches Buch" in message
    unmarked = format_telegram_message(today, today=datetime.date(2026, 12, 3))
    assert "🆕" not in unmarked


def test_format_telegram_message_marks_rare_chances_with_legend() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message

    central = make_copy(
        "ausleihbar", None, status="ausleihbar", branch="10-Zentralbibliothek / 1.OG Romane"
    )
    items = [
        make_item("¬Die¬ Zeitmaschine : Roman", "ausleihbar", [central]),
        make_item("Alltagsbuch", "ausleihbar", [central]),
    ]

    message = format_telegram_message(
        items,
        today=datetime.date(2026, 12, 31),
        previous_books={"ausleihbar|alltagsbuch|"},
        rare_books={"zeitmaschine|"},
    )

    assert "• 🆕 ⭐ Die Zeitmaschine" in message
    assert "• Alltagsbuch" in message
    assert "⭐ seltene Chance" in message
    plain = format_telegram_message(items, today=datetime.date(2026, 12, 31))
    assert "⭐" not in plain


def test_origin_label_names_the_second_wishlist_owner() -> None:
    from library_tracker.telegram_messages import origin_label

    own, second = frozenset({"wishlist"}), frozenset({"second_wishlist"})
    both = own | second
    assert origin_label(None, "Alex") == ""
    assert origin_label(own, "Alex") == ""
    assert origin_label(second, "Alex") == " (Alex)"
    assert origin_label(both, "Alex") == " (du + Alex)"
    assert origin_label(second, None) == " (zweite Wunschliste)"
    assert origin_label(both, None) == " (beide Wunschlisten)"


def test_format_telegram_message_shows_origin_of_changed_titles() -> None:
    import datetime

    from library_tracker.telegram_messages import format_telegram_message

    owners = {
        "zeitmaschine|": frozenset({"second_wishlist"}),
        "geteiltes buch|": frozenset({"wishlist", "second_wishlist"}),
        "eigenes|": frozenset({"wishlist"}),
    }
    message = format_telegram_message(
        [],
        today=datetime.date(2026, 12, 3),
        added_titles=["¬Die¬ Zeitmaschine : Roman", "Eigenes"],
        removed_titles=["Geteiltes Buch"],
        review_titles=["Unbekannt"],
        owners=owners,
        second_owner="Alex",
    )

    assert "• Die Zeitmaschine : Roman (Alex)" in message
    assert "• Eigenes\n" in message
    assert "• Geteiltes Buch (du + Alex)" in message
    assert "• Unbekannt" in message


def test_strip_sort_markers_composes_accents() -> None:
    from library_tracker.titles import strip_sort_markers

    assert strip_sort_markers("\u0098Die\u009c Zeitmaschine – Strümpel") == (
        "Die Zeitmaschine – Strümpel"
    )
