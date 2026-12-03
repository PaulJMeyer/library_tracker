from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime

from library_tracker.clients.reado import read_list
from library_tracker.config import READO_LIST_TYPES, get_reado_list_url
from library_tracker.database import open_database
from library_tracker.models import ReadoListEntry, ReadoListSyncResult, ReadoListType
from library_tracker.repositories.reado import sync_reado_list


def sync_lists(
    *,
    headless: bool = False,
    list_types: tuple[ReadoListType, ...] = READO_LIST_TYPES,
    urls: Mapping[ReadoListType, str] | None = None,
) -> tuple[
    dict[ReadoListType, list[ReadoListEntry]],
    dict[ReadoListType, ReadoListSyncResult],
]:
    entries_by_list = {
        list_type: read_list(
            urls[list_type] if urls and list_type in urls else get_reado_list_url(list_type),
            headless=headless,
        )
        for list_type in list_types
    }
    checked_at = datetime.now(UTC).isoformat(timespec="seconds")

    with open_database() as connection:
        results = {
            list_type: sync_reado_list(
                connection,
                entries_by_list[list_type],
                list_type,
                checked_at,
            )
            for list_type in list_types
        }

    return entries_by_list, results
