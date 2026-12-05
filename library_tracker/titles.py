"""Title helpers: catalog sort markers and keys for comparing titles."""

from __future__ import annotations

import re
import unicodedata

SORT_MARKERS = ("¬", "\u0098", "\u009c")


def strip_sort_markers(title: str) -> str:
    """Remove the non-sorting markers catalogs put around leading articles and compose
    accents (the DNB sends "u" + combining diaeresis instead of "ü")."""
    title = unicodedata.normalize("NFC", title)
    for marker in SORT_MARKERS:
        title = title.replace(marker, "")
    return " ".join(title.split())


def normalize_title(title: str) -> str:
    """Casefold, drop subtitles and punctuation for loose title comparison."""
    title = strip_sort_markers(title)
    main = re.split(r"\s[:\-–]\s|:", title, maxsplit=1)[0]
    words = re.findall(r"\w+", main.casefold())
    return " ".join(words)


LEADING_ARTICLES = frozenset({"der", "die", "das", "ein", "eine", "the", "a", "an"})


def merkliste_title_key(title: str) -> str:
    """Key under which two catalog titles count as the same book.

    Stricter than `normalize_title`: series titles such as
    "Red Rising - Das dunkle Zeitalter, Teil 1" keep everything after the dash,
    so different books of a series stay apart. Only a subtitle after ':' and a
    leading article are dropped ("Der Krieg der Welten" = "Krieg der Welten").
    """
    stripped = strip_sort_markers(title)
    words = re.findall(r"\w+", stripped.split(":", 1)[0].casefold())
    if len(words) > 1 and words[0] in LEADING_ARTICLES:
        words = words[1:]
    return " ".join(words) or stripped.casefold()


NUMBER_PATTERN = re.compile(r"\d+")


def book_key(title: str) -> tuple[str, tuple[str, ...]]:
    """Same title (without subtitle and leading article) and same numbers (e.g.
    'Band 2') means the same book, whatever the edition."""
    return merkliste_title_key(title), tuple(NUMBER_PATTERN.findall(strip_sort_markers(title)))


def book_key_text(title: str) -> str:
    """`book_key` as one string, e.g. 'zeitmaschine|' or 'red rising teil|1'."""
    title_key, numbers = book_key(title)
    return f"{title_key}|{' '.join(numbers)}"


# Subtitle words that say nothing about which book of a series it is.
GENERIC_SUBTITLE_WORDS = frozenset(
    {
        "roman",
        "romane",
        "novel",
        "a",
        "an",
        "the",
        "ein",
        "eine",
        "der",
        "die",
        "das",
        "und",
        "and",
        "of",
        "thriller",
        "krimi",
        "kriminalroman",
        "erzählung",
        "erzählungen",
        "novelle",
        "geschichten",
        "gedichte",
        "ungekürzt",
        "ungekürzte",
        "ausgabe",
        "taschenbuch",
        "sonderausgabe",
    }
)
TITLE_SEPARATOR = re.compile(r"\s[:\-–]\s|:")
# Words that only count volumes ("Teil 2", "Band 1") and name no book of a series.
VOLUME_WORDS = frozenset({"teil", "band", "bd", "buch", "folge", "vol", "volume", "book", "part"})


def _names_a_book(words: set[str]) -> set[str]:
    """Subtitle words that name a book, without numbers and volume words."""
    return {word for word in words if not word.isdigit() and word not in VOLUME_WORDS}


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", strip_sort_markers(text).casefold())


def _same_book_after_main_title(wanted: str, found: str) -> bool | None:
    """Whether `wanted` names the same book as `found` after their common main title.

    None when that cannot be told: different main titles (e.g. a translation),
    no subtitle on one side, or only a generic subtitle ("Roman"). A found title
    whose subtitle names a numbered part of the series ("Zeitalter des Lichts, 1")
    is another book when the wanted title is only the main title ("Red Rising")."""
    parts = TITLE_SEPARATOR.split(strip_sort_markers(found), maxsplit=1)
    if len(parts) < 2:
        return None
    main = _words(parts[0])
    found_rest = set(_words(parts[1])) - GENERIC_SUBTITLE_WORDS
    wanted_words = _words(wanted)
    if not main or wanted_words[: len(main)] != main:
        return None
    wanted_rest = set(wanted_words[len(main) :]) - GENERIC_SUBTITLE_WORDS
    if (
        not _names_a_book(wanted_rest)
        and _names_a_book(found_rest)
        and any(word.isdigit() for word in found_rest)
    ):
        # "Red Rising - Zeitalter des Lichts, 1" for the wanted "Red Rising": a later
        # numbered part of the series with its own name, not the first book.
        return False
    if not found_rest or not wanted_rest:
        return None
    return found_rest <= wanted_rest or wanted_rest <= found_rest


def subtitle_conflict(wanted_titles: list[str], found: str) -> bool:
    """True when `found` is another book of the same series as the wanted book.

    Both start with the same main title (e.g. "Westwell"), but name different books
    after it: "Westwell - hot & cold" is not "Westwell - Adam & Valerie".
    `wanted_titles` are the known titles of the wanted book; they may also be loose
    words such as a READO URL slug without the author ("westwell adam valerie").
    One wanted title that names the same book is enough to rule out a conflict.
    """
    relations = [_same_book_after_main_title(wanted, found) for wanted in wanted_titles]
    return False in relations and True not in relations
