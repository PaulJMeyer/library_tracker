"""Wishlists sent to the Telegram bot instead of being read from READO.

READO does not allow automated access to its pages (Cloudflare bot check, and READO
declined to allow it in December 2026). Instead the user opens a wishlist in their own
browser and a bookmarklet turns the books on that page into a bot message
("/wunschliste 978... 978..."). The command workflow compares it with the stored
list, answers in Telegram and keeps it as a small list file (one artifact per
wishlist, so two lists sent in a row never overwrite each other); the daily run
saves the newest list file of each wishlist and adapts the Merkliste as before.

Each wishlist is kept on its own, as before with two READO profiles: sending one list
never changes the other one, and a book leaves the Merkliste only when it is on
neither wishlist.
"""

from __future__ import annotations

import html
import os
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from library_tracker.config import LOCAL_TIMEZONE, SECOND_WISHLIST_NAME_ENV_VAR
from library_tracker.models import ReadoListEntry
from library_tracker.repositories.reado import sync_reado_list

ImportListType = Literal["wishlist", "second_wishlist"]
IMPORT_LIST_TYPES: tuple[ImportListType, ...] = ("wishlist", "second_wishlist")
# Where the daily run finds the newest list file of each wishlist (set in daily.yml).
# A missing file (never sent, or the artifact expired) keeps the stored list.
LIST_FILE_ENV_VARS: dict[ImportListType, str] = {
    "wishlist": "WISHLIST_FILE",
    "second_wishlist": "SECOND_WISHLIST_FILE",
}
# Bot command of each wishlist, also used by the bookmarklets.
BOT_COMMANDS: dict[ImportListType, str] = {
    "wishlist": "wunschliste",
    "second_wishlist": "wunschliste2",
}
ISBN13_PATTERN = re.compile(r"(?<!\d)97[89]\d{10}(?!\d)")
MAX_TITLES = 10


class WishlistImportError(ValueError):
    """A sent list that cannot be used (no valid ISBN)."""


def _isbn13_valid(isbn: str) -> bool:
    total = sum(int(c) * (1 if index % 2 == 0 else 3) for index, c in enumerate(isbn[:12]))
    return (10 - total % 10) % 10 == int(isbn[12])


def parse_isbns(text: str) -> list[str]:
    """Valid ISBN-13s in the order they appear, each once."""
    seen: dict[str, None] = {}
    for isbn in ISBN13_PATTERN.findall(text):
        if _isbn13_valid(isbn):
            seen.setdefault(isbn, None)
    return list(seen)


def write_list_file(path: Path, isbns: list[str], submitted_at: datetime) -> None:
    """First line: when the list was sent; then one ISBN per line."""
    if not isbns:
        raise WishlistImportError("Keine gültige ISBN in der Liste.")
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = submitted_at.astimezone(UTC).isoformat(timespec="seconds")
    path.write_text("\n".join([f"# {stamp}", *isbns]) + "\n", encoding="utf-8")


def read_list_file(path: Path) -> tuple[datetime, list[str]]:
    """(time the list was sent, ISBNs) of a list file written by `write_list_file`."""
    lines = path.read_text(encoding="utf-8").splitlines()
    try:
        submitted_at = datetime.fromisoformat(lines[0].removeprefix("#").strip())
    except (IndexError, ValueError) as exc:
        raise WishlistImportError(f"Listen-Datei {path.name} hat keinen Zeitstempel.") from exc
    isbns = parse_isbns("\n".join(lines[1:]))
    if not isbns:
        raise WishlistImportError(f"Listen-Datei {path.name} enthält keine ISBN.")
    return submitted_at, isbns


def configured_list_files() -> dict[ImportListType, Path]:
    """List files named in the environment, whether or not they exist."""
    files: dict[ImportListType, Path] = {}
    for list_type, env_var in LIST_FILE_ENV_VARS.items():
        value = os.getenv(env_var, "").strip()
        if value:
            files[list_type] = Path(value)
    return files


def apply_import(
    connection: sqlite3.Connection, list_type: ImportListType, isbns: list[str], now: datetime
) -> None:
    """Save `isbns` as the current state of one wishlist; the other one is not touched.

    Applying the same list again changes nothing (the daily run does so every day)."""
    if not isbns:
        raise WishlistImportError("Keine gültige ISBN in der Liste.")
    # No READO link: the bot only gets ISBNs. An empty link keeps a stored one.
    entries: list[ReadoListEntry] = [{"isbn13": isbn, "reado_url": ""} for isbn in isbns]
    sync_reado_list(
        connection, entries, list_type, now.astimezone(UTC).isoformat(timespec="seconds")
    )


def list_owner(list_type: ImportListType) -> str:
    """'Deine Wunschliste' / 'Paulas Wunschliste' (name from READO_SECOND_WISHLIST_NAME)."""
    if list_type == "wishlist":
        return "Deine Wunschliste"
    name = os.getenv(SECOND_WISHLIST_NAME_ENV_VAR, "").strip()
    if not name:
        return "Die zweite Wunschliste"
    suffix = "'" if name[-1].lower() in "sßxz" else "s"
    return f"{name}{suffix} Wunschliste"


def _other(list_type: ImportListType) -> ImportListType:
    return "second_wishlist" if list_type == "wishlist" else "wishlist"


@dataclass
class ImportPreview:
    list_type: ImportListType
    total: int
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    # Of `removed`: still on the other wishlist, so they stay on the Merkliste.
    kept_by_other: set[str] = field(default_factory=set)
    titles: dict[str, str] = field(default_factory=dict)
    other_count: int = 0
    other_updated_at: str | None = None


def _active_isbns(connection: sqlite3.Connection, list_type: str) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT isbn13 FROM reado_list_memberships WHERE list_type = ? AND is_active = 1",
            (list_type,),
        )
    }


def _titles(connection: sqlite3.Connection, isbns: list[str]) -> dict[str, str]:
    """Best known title per ISBN: catalog title, then DNB, Open Library, Google Books."""
    if not isbns:
        return {}
    placeholders = ",".join("?" * len(isbns))
    rows = connection.execute(
        f"""
        SELECT rb.isbn13,
               COALESCE(
                   (SELECT catalog_title FROM library_matches
                    WHERE reado_isbn = rb.isbn13 AND catalog_title IS NOT NULL),
                   (SELECT title FROM dnb_lookups WHERE isbn13 = rb.isbn13),
                   (SELECT ow.title FROM bibliographic_resolutions AS br
                    JOIN openlibrary_works AS ow ON ow.work_key = br.work_key
                    WHERE br.isbn13 = rb.isbn13),
                   (SELECT gbv.title FROM google_books_resolutions AS gbr
                    JOIN google_books_volumes AS gbv ON gbv.volume_id = gbr.volume_id
                    WHERE gbr.isbn13 = rb.isbn13)
               )
        FROM reado_books AS rb
        WHERE rb.isbn13 IN ({placeholders})
        """,
        isbns,
    )
    return {str(isbn): str(title) for isbn, title in rows if title}


def preview_import(
    connection: sqlite3.Connection, list_type: ImportListType, isbns: list[str]
) -> ImportPreview:
    """What sending `isbns` as `list_type` changes compared with the stored list."""
    if not isbns:
        raise WishlistImportError("Keine gültige ISBN in der Liste.")
    current = _active_isbns(connection, list_type)
    other = _active_isbns(connection, _other(list_type))
    added = [isbn for isbn in isbns if isbn not in current]
    removed = sorted(current - set(isbns))
    other_updated = connection.execute(
        """
        SELECT MAX(last_seen_at) FROM reado_list_memberships
        WHERE list_type = ? AND is_active = 1
        """,
        (_other(list_type),),
    ).fetchone()
    return ImportPreview(
        list_type=list_type,
        total=len(isbns),
        added=added,
        removed=removed,
        kept_by_other={isbn for isbn in removed if isbn in other},
        titles=_titles(connection, added + removed),
        other_count=len(other),
        other_updated_at=other_updated[0] if other_updated else None,
    )


def _short_date(value: str) -> str:
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return f"{moment.astimezone(ZoneInfo(LOCAL_TIMEZONE)):%d.%m.}"


def _title_list(preview: ImportPreview, isbns: list[str], *, mark_kept: bool = False) -> str:
    named = [isbn for isbn in isbns if isbn in preview.titles]
    parts = []
    for isbn in named[:MAX_TITLES]:
        title = html.escape(preview.titles[isbn])
        if mark_kept and isbn in preview.kept_by_other:
            title += " <i>(bleibt, steht auf der anderen Liste)</i>"
        parts.append(title)
    unnamed = len(isbns) - len(parts)
    if unnamed:
        parts.append(f"{unnamed} weitere" if named else f"{unnamed} noch ohne Titel")
    return ", ".join(parts)


def format_import_reply(preview: ImportPreview) -> str:
    """Bot answer to /wunschliste or /wunschliste2."""
    owner = list_owner(preview.list_type)
    other_owner = list_owner(_other(preview.list_type))
    lines = [f"📋 <b>{owner}</b> gespeichert: {preview.total} Bücher"]
    if preview.added:
        lines.append(f"➕ {len(preview.added)} neu: {_title_list(preview, preview.added)}")
    if preview.removed:
        lines.append(
            f"➖ {len(preview.removed)} nicht mehr drauf: "
            + _title_list(preview, preview.removed, mark_kept=True)
        )
    if not preview.added and not preview.removed:
        lines.append("Keine Änderung.")
    if preview.other_updated_at:
        lines.append(
            f"{other_owner}: {preview.other_count} Bücher, "
            f"Stand {_short_date(preview.other_updated_at)} (unverändert)"
        )
    else:
        lines.append(f"{other_owner}: noch keine Liste gespeichert")
    lines += [
        "",
        "Der nächste tägliche Lauf übernimmt die Liste. Beide Wunschlisten zusammen "
        "ergeben die Merkliste: entfernt wird nur, was auf keiner der beiden steht.",
    ]
    return "\n".join(lines)
