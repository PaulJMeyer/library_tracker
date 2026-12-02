"""Fictional sample data for the demo mode: READO lists and a small library catalog.

All titles, authors and ISBNs are made up. Each book shows one rule of the daily run
(`rule` is printed in German, like the rest of the console output).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from library_tracker.models import ReadoListType

CENTRAL = "10-Zentralbibliothek / 2.OG Romane"
CENTRAL_REFERENCE = "10-Zentralbibliothek Präsenzbestand / Lesesaal"
VEGESACK = "20-Vegesack / Romane"
VAHR = "21-Vahr / Belletristik"
ONLINE = "99-Online-Zweigstelle"


@dataclass(frozen=True)
class DemoCopy:
    media_number: str
    branch: str
    # "ausleihbar", "bestellbar" or the number of days until the copy is due back.
    status: str | int
    signature: str = "Roman"


@dataclass(frozen=True)
class DemoRecord:
    """One catalog record (one edition) of the fake library catalog."""

    record_id: str
    isbn: str
    title: str
    pages: int
    copies: tuple[DemoCopy, ...]


@dataclass(frozen=True)
class DemoBook:
    """A book on a READO list. `editions` are further ISBNs known from metadata (DNB)."""

    isbn: str
    title: str
    slug: str
    list_type: ReadoListType
    rule: str
    editions: tuple[tuple[str, str], ...] = field(default_factory=tuple)


BOOKS: tuple[DemoBook, ...] = (
    DemoBook(
        "9783980000017",
        "Die Kartografin der Nebelinseln",
        "die-kartografin-der-nebelinseln",
        "wishlist",
        "zwei Ausgaben im Katalog, die zweite kommt dazu, die Übersicht zeigt das Buch einmal",
        editions=(("9783980000024", "Die Kartografin der Nebelinseln (Taschenbuch)"),),
    ),
    DemoBook(
        "9783980000031",
        "Kaffee mit Ada",
        "kaffee-mit-ada",
        "wishlist",
        "in der Zentrale entliehen, in einer Zweigstelle frei → bestellbar",
    ),
    DemoBook(
        "9783980000048",
        "Die Stadt unter dem Eis",
        "die-stadt-unter-dem-eis",
        "wishlist",
        "nur der Präsenzbestand ist frei → weder ausleihbar noch bestellbar",
    ),
    DemoBook(
        "9781999000011",
        "Stars over the Weser",
        "stars-over-the-weser",
        "wishlist",
        "READO kennt die englische Ausgabe, die deutsche (DNB) wird gefunden",
        editions=(("9783980000055", "Sterne über der Weser"),),
    ),
    DemoBook(
        "9783980000062",
        "Das Archiv der Wolken",
        "das-archiv-der-wolken",
        "wishlist",
        "einziger Treffer ist Band 2 einer anderen Ausgabe → bitte prüfen",
        editions=(("9783980000079", "Das Archiv der Wolken. Band 2"),),
    ),
    DemoBook(
        "9783980000086",
        "Gärten aus Glas",
        "gaerten-aus-glas",
        "wishlist",
        "nur als E-Book im Katalog → wird von der Merkliste entfernt",
    ),
    DemoBook(
        "9783980000093",
        "Ein Sommer in Worpswede",
        "ein-sommer-in-worpswede",
        "completed",
        "auf READO gelesen → wird von der Merkliste entfernt",
    ),
    DemoBook(
        "9783980000109",
        "Der stille Kanal",
        "der-stille-kanal",
        "wishlist",
        "unter keiner bekannten ISBN im Katalog",
    ),
)

RECORDS: tuple[DemoRecord, ...] = (
    DemoRecord(
        "1001",
        "9783980000017",
        "Die Kartografin der Nebelinseln",
        412,
        (DemoCopy("D-100101", CENTRAL, "ausleihbar"), DemoCopy("D-100102", VAHR, 12)),
    ),
    DemoRecord(
        "1002",
        "9783980000024",
        "Die Kartografin der Nebelinseln",
        448,
        (DemoCopy("D-100201", CENTRAL, 5),),
    ),
    DemoRecord(
        "1003",
        "9783980000031",
        "Kaffee mit Ada",
        236,
        (DemoCopy("D-100301", CENTRAL, 9), DemoCopy("D-100302", VEGESACK, "bestellbar")),
    ),
    DemoRecord(
        "1004",
        "9783980000048",
        "¬Die¬ Stadt unter dem Eis",
        318,
        (
            DemoCopy("D-100401", CENTRAL, 3),
            DemoCopy("D-100402", CENTRAL_REFERENCE, "ausleihbar"),
        ),
    ),
    DemoRecord(
        "1005",
        "9783980000055",
        "Sterne über der Weser",
        290,
        (DemoCopy("D-100501", CENTRAL, "ausleihbar"),),
    ),
    DemoRecord(
        "1006",
        "9783980000079",
        "¬Das¬ Archiv der Wolken. Band 2",
        510,
        (DemoCopy("D-100601", CENTRAL, "ausleihbar"),),
    ),
    DemoRecord(
        "1007",
        "9783980000086",
        "Gärten aus Glas",
        180,
        (DemoCopy("D-100701", ONLINE, "ausleihbar", signature="E-Book"),),
    ),
    DemoRecord(
        "1008",
        "9783980000093",
        "Ein Sommer in Worpswede",
        264,
        (DemoCopy("D-100801", CENTRAL, "ausleihbar"),),
    ),
)

# Records that are already on the Merkliste when the demo starts.
INITIAL_MERKLISTE: tuple[str, ...] = ("1001", "1003", "1004", "1007", "1008")


@dataclass(frozen=True)
class DemoLoan:
    title: str
    author: str
    media_number: str
    borrowed_days_ago: int
    due_in_days: int


# One current loan, shown with its due date.
LOAN = DemoLoan("Ein Winter am Deich", "Hollmann, Greta", "D-200001", 18, 3)
