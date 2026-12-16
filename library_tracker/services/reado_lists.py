"""Which READO lists to read in this run, and from which URL."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field

from library_tracker.clients.reado import ReadoBlockedError, ReadoError, read_profile_lists
from library_tracker.config import (
    READO_LIST_ENV_VARS,
    READO_LIST_LABELS,
    READO_LIST_TYPES,
    READO_PROFILE_ENV_VAR,
    READO_SECOND_PROFILE_ENV_VAR,
    reado_profile_url,
)
from library_tracker.models import ReadoListType

# Lists of the own profile; the second profile only contributes its wishlist.
OWN_PROFILE_LIST_TYPES: tuple[ReadoListType, ...] = (
    "wishlist",
    "tbr",
    "reading",
    "completed",
    "abandoned",
)
ProfileReader = Callable[[str], dict[ReadoListType, str]]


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
    profile is configured or the profile could not be read."""
    plan = ReadoListPlan()
    for list_type in READO_LIST_TYPES:
        url = os.getenv(READO_LIST_ENV_VARS[list_type], "").strip()
        if url:
            plan.urls[list_type] = url

    own = _read_profile(plan, READO_PROFILE_ENV_VAR, read_profile, "READO-Profil")
    if own is not None:
        for list_type in OWN_PROFILE_LIST_TYPES:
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

    if "wishlist" not in plan.urls and not plan.blocked:
        plan.warnings.append(
            "Keine READO-Wunschliste gefunden (READO_PROFILE oder READO_WISHLIST_URL)"
        )
    return plan
