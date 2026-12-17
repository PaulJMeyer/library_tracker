from __future__ import annotations

import os

from dotenv import load_dotenv

from library_tracker.models import ReadoListType

load_dotenv()

LIBRARY_BASE_URL = "https://opac.stabi-hb.de"
READO_BASE_URL = "https://reado.app"

READO_LIST_TYPES: tuple[ReadoListType, ...] = (
    "wishlist",
    "second_wishlist",
    "tbr",
    "reading",
    "completed",
    "abandoned",
)
# READO lists whose books are done with: they are removed from the library Merkliste.
FINISHED_LIST_TYPES: tuple[ReadoListType, ...] = ("tbr", "reading", "completed", "abandoned")
# Wishlists decide which books are searched in the catalog and kept on the Merkliste.
# The optional second wishlist belongs to another READO account (for example a
# partner's) and gets its own section in the Telegram overview.
WISHLIST_TYPES: tuple[ReadoListType, ...] = ("wishlist", "second_wishlist")
# SQL fragment for `list_type IN ...`; built from constants only.
WISHLIST_TYPES_SQL = "(" + ", ".join(f"'{list_type}'" for list_type in WISHLIST_TYPES) + ")"
# Subquery: ISBNs of the books currently on one of the wishlists.
ACTIVE_WISHLIST_ISBNS_SQL = (
    f"SELECT isbn13 FROM reado_list_memberships "
    f"WHERE list_type IN {WISHLIST_TYPES_SQL} AND is_active = 1"
)

READO_LIST_LABELS: dict[ReadoListType, str] = {
    "wishlist": "Wunschliste",
    "second_wishlist": "Zweite Wunschliste",
    "tbr": "Stapel ungelesener Bücher",
    "reading": "Am Lesen/Hören",
    "completed": "Abgeschlossen",
    "abandoned": "Abgebrochen",
}

READO_LIST_ENV_VARS: dict[ReadoListType, str] = {
    "wishlist": "READO_WISHLIST_URL",
    "second_wishlist": "READO_SECOND_WISHLIST_URL",
    "tbr": "READO_TBR_URL",
    "reading": "READO_READING_URL",
    "completed": "READO_COMPLETED_URL",
    "abandoned": "READO_ABANDONED_URL",
}


# READO profile (user name such as "paulofrivia" or the profile URL). When set, the
# list URLs are read from the public profile on every run, so lists whose ID
# changed are found again and deleted lists are skipped instead of failing.
READO_PROFILE_ENV_VAR = "READO_PROFILE"
# Profile of the second account: its wishlist becomes the second wishlist.
READO_SECOND_PROFILE_ENV_VAR = "READO_SECOND_PROFILE"
# The finished lists (TBR, reading, completed, abandoned) are only read when this is
# "1"/"true"/"yes". Off by default: since a book that leaves a wishlist leaves the
# Merkliste anyway, they only matter for Merkliste entries that never came from a
# wishlist (see `unlisted-entries` for those), and every list is one more READO request.
READO_FINISHED_LISTS_ENV_VAR = "READO_FINISHED_LISTS"


def finished_lists_enabled() -> bool:
    """Whether the finished READO lists are read (READO_FINISHED_LISTS)."""
    return os.getenv(READO_FINISHED_LISTS_ENV_VAR, "").strip().lower() in {"1", "true", "yes"}


class ConfigurationError(RuntimeError):
    """Raised when required local or CI configuration is missing."""


def require_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise ConfigurationError(f"{name} is not configured.")
    return value


SECOND_WISHLIST_NAME_ENV_VAR = "READO_SECOND_WISHLIST_NAME"


def second_wishlist_owner() -> str | None:
    """Name of the second wishlist's owner (READO_SECOND_WISHLIST_NAME), if set."""
    return os.getenv(SECOND_WISHLIST_NAME_ENV_VAR, "").strip() or None


def second_wishlist_heading() -> str:
    """Telegram heading for the second wishlist, e.g. 'Von Paulas Wunschliste:'.

    The owner's name comes from READO_SECOND_WISHLIST_NAME so that no names are
    hard-coded in the public repository."""
    name = os.getenv(SECOND_WISHLIST_NAME_ENV_VAR, "").strip()
    if not name:
        return "Von der zweiten Wunschliste:"
    # German genitive: "Paulas", but "Klaus'" for names ending in an s sound.
    suffix = "'" if name[-1].lower() in "sßxz" else "s"
    return f"Von {name}{suffix} Wunschliste:"


def reado_profile_url(value: str) -> str:
    """Public profile URL from a READO user name or a pasted profile URL."""
    value = value.strip().rstrip("/")
    name = value.rsplit("/profile/", 1)[-1].split("?", 1)[0]
    return f"{READO_BASE_URL}/de/profile/{name}"


def get_reado_list_url(list_type: ReadoListType) -> str:
    return require_env(READO_LIST_ENV_VARS[list_type])


# Pickup library for free branch orders from Telegram (/bestellen).
PICKUP_BRANCH_ENV_VAR = "LIBRARY_PICKUP_BRANCH"
DEFAULT_PICKUP_BRANCH = "Zentralbibliothek"


def pickup_branch() -> str:
    return os.getenv(PICKUP_BRANCH_ENV_VAR, "").strip() or DEFAULT_PICKUP_BRANCH


TELEGRAM_TOKEN_ENV_VAR = "TELEGRAM_BOT_TOKEN"
TELEGRAM_CHAT_ID_ENV_VAR = "TELEGRAM_CHAT_ID"


def get_telegram_settings() -> tuple[str, str]:
    return require_env(TELEGRAM_TOKEN_ENV_VAR), require_env(TELEGRAM_CHAT_ID_ENV_VAR)


# "Seltene Chance" marker in the Telegram overview: a book is marked when on at
# least RARE_CHANCE_MIN_QUOTA of the observed days no copy was free, and only once
# it has been observed for RARE_CHANCE_MIN_DAYS days (default 28 = 4 weeks).
RARE_CHANCE_MIN_DAYS_ENV_VAR = "RARE_CHANCE_MIN_DAYS"
RARE_CHANCE_MIN_QUOTA_ENV_VAR = "RARE_CHANCE_MIN_QUOTA"
RARE_CHANCE_DEFAULT_MIN_DAYS = 28
RARE_CHANCE_DEFAULT_MIN_QUOTA = 0.75


def rare_chance_settings() -> tuple[int, float]:
    """(minimum days of data, minimum share of days without a free copy).

    The quota may be given as 0.75 or as 75 (percent)."""
    days_text = os.getenv(RARE_CHANCE_MIN_DAYS_ENV_VAR, "").strip()
    quota_text = os.getenv(RARE_CHANCE_MIN_QUOTA_ENV_VAR, "").strip().rstrip("%")
    try:
        days = int(days_text) if days_text else RARE_CHANCE_DEFAULT_MIN_DAYS
        quota = float(quota_text.replace(",", ".")) if quota_text else RARE_CHANCE_DEFAULT_MIN_QUOTA
    except ValueError as error:
        raise ConfigurationError(
            f"{RARE_CHANCE_MIN_DAYS_ENV_VAR} must be a whole number of days and "
            f"{RARE_CHANCE_MIN_QUOTA_ENV_VAR} a share such as 0.75."
        ) from error
    if quota > 1:
        quota /= 100
    return max(days, 0), quota


# Weekly Telegram summary: ISO weekday of the report (1 = Monday ... 7 = Sunday,
# 0 = no weekly report). The daily run sends it on that day.
WEEKLY_REPORT_WEEKDAY_ENV_VAR = "WEEKLY_REPORT_WEEKDAY"
WEEKLY_REPORT_DEFAULT_WEEKDAY = 7
# Report days follow the local date, not the runner's UTC date.
LOCAL_TIMEZONE = "Europe/Berlin"


def weekly_report_weekday() -> int:
    text = os.getenv(WEEKLY_REPORT_WEEKDAY_ENV_VAR, "").strip()
    if not text:
        return WEEKLY_REPORT_DEFAULT_WEEKDAY
    if not text.isdigit() or int(text) > 7:
        raise ConfigurationError(
            f"{WEEKLY_REPORT_WEEKDAY_ENV_VAR} must be 1 (Monday) to 7 (Sunday), or 0 for none."
        )
    return int(text)
