"""Which READO lists to read in this run, and from which URL."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field

from library_tracker.clients.reado import ReadoBlockedError, ReadoError, read_profile_lists
from library_tracker.config import (
    FINISHED_LIST_TYPES,
    READO_FINISHED_LISTS_ENV_VAR,
    READO_LIST_ENV_VARS,
    READO_LIST_LABELS,
    READO_LIST_TYPES,
    READO_PROFILE_ENV_VAR,
    READO_SECOND_PROFILE_ENV_VAR,
    finished_lists_enabled,
    reado_profile_url,
)
from library_tracker.models import ReadoListType

# Lists of the own profile (the finished ones only with READO_FINISHED_LISTS);
# the second profile only contributes its wishlist.
OWN_PROFILE_LIST_TYPES: tuple[ReadoListType, ...] = ("wishlist", *FINISHED_LIST_TYPES)
ProfileReader = Callable[[str], dict[ReadoListType, str]]


def reado_configured() -> bool:
    """Any READO profile or list link in the environment."""
    names = [READO_PROFILE_ENV_VAR, READO_SECOND_PROFILE_ENV_VAR, *READO_LIST_ENV_VARS.values()]
    return any(os.getenv(name, "").strip() for name in names)


@dataclass
class ReadoListPlan:
    urls: dict[ReadoListType, str] = field(default_factory=dict)
    # Log lines (lists skipped because the profile does not show them).
    notes: list[str] = field(default_factory=list)
    # Problems worth a Telegram warning (profile not readable, no wishlist).
    warnings: list[str] = field(default_factory=list)
    # READO answered with a bot check: no list can be read in this run either.
    blocked: bool = False

    def ordered(self) -> list[tuple[ReadoListType, str]]:
        return [(t, self.urls[t]) for t in READO_LIST_TYPES if t in self.urls]


def _read_profile(
    plan: ReadoListPlan, env_var: str, read_profile: ProfileReader, label: str
) -> dict[ReadoListType, str] | None:
    value = os.getenv(env_var, "").strip()
    if not value or plan.blocked:
        return None
    try:
        return read_profile(reado_profile_url(value))
    except ReadoBlockedError as exc:
        # One combined warning comes from the sync, not one per profile and list.
        plan.notes.append(f"{label}: {exc}")
        plan.blocked = True
        return None
    except ReadoError as exc:
        plan.notes.append(f"{label}: {exc}")
        plan.warnings.append(f"{label} nicht lesbar, verwende gespeicherte Listen-Links")
        return None


def plan_reado_lists(read_profile: ProfileReader = read_profile_lists) -> ReadoListPlan:
    """List URLs for this run.

    With READO_PROFILE the lists come from the public profile: a list whose ID
    changed is found again, and a list the profile no longer shows (deleted) is
    skipped instead of failing. The READO_*_URL variables are the fallback when no
    profile is configured or the profile could not be read.

    Only the wishlists are read unless READO_FINISHED_LISTS is set: a book that
    leaves a wishlist leaves the Merkliste anyway, so the finished lists cost READO
    requests for little gain.

    Without any READO variable READO is not read at all: the wishlists are then sent
    to the Telegram bot (/wunschliste, /wunschliste2), see services/wishlist_import."""
    plan = ReadoListPlan()
    with_finished = finished_lists_enabled()
    ignored: list[str] = []
    for list_type in READO_LIST_TYPES:
        url = os.getenv(READO_LIST_ENV_VARS[list_type], "").strip()
        if not url:
            continue
        if list_type in FINISHED_LIST_TYPES and not with_finished:
            ignored.append(READO_LIST_ENV_VARS[list_type])
            continue
        plan.urls[list_type] = url
    if ignored:
        plan.notes.append(
            f"{', '.join(ignored)} ignoriert: abgeschlossene Listen werden nur mit "
            f"{READO_FINISHED_LISTS_ENV_VAR}=1 gelesen"
        )

    own = _read_profile(plan, READO_PROFILE_ENV_VAR, read_profile, "READO-Profil")
    if own is not None:
        for list_type in OWN_PROFILE_LIST_TYPES:
            if list_type in FINISHED_LIST_TYPES and not with_finished:
                continue
            if list_type in own:
                plan.urls[list_type] = own[list_type]
            elif list_type != "wishlist" and plan.urls.pop(list_type, None) is not None:
                plan.notes.append(
                    f"READO-Liste {READO_LIST_LABELS[list_type]} steht nicht mehr im Profil, übersprungen"
                )

    second = _read_profile(plan, READO_SECOND_PROFILE_ENV_VAR, read_profile, "Zweites READO-Profil")
    if second is not None:
        if "wishlist" in second:
            plan.urls["second_wishlist"] = second["wishlist"]
        else:
            plan.warnings.append("Zweites READO-Profil zeigt keine Wishlist")

    if not reado_configured():
        plan.notes.append("READO nicht eingerichtet: Wunschlisten kommen per /wunschliste vom Bot")
    elif "wishlist" not in plan.urls and not plan.blocked:
        plan.warnings.append(
            "Keine READO-Wunschliste gefunden (READO_PROFILE oder READO_WISHLIST_URL)"
        )
    return plan
