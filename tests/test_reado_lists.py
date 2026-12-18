import pytest

from library_tracker.clients.reado import ReadoBlockedError, ReadoError, parse_profile_lists
from library_tracker.config import reado_profile_url
from library_tracker.services.reado_lists import plan_reado_lists

LIST = "https://reado.app/de/lists/{}?source=profile&userId=user123"
IDS = {
    "Wishlist": "11111111-1111-5111-8111-111111111111",
    "Stack": "22222222-2222-5222-8222-222222222222",
    "Read": "33333333-3333-5333-8333-333333333333",
    "Favorites": "44444444-4444-5444-8444-444444444444",
}


def profile_html(sections: list[str]) -> str:
    return "".join(
        f'<div class="flex"><h2 class="font-serif">{name}</h2>'
        f'<a href="/de/lists/{IDS[name]}?source=profile&amp;userId=user123"><span>Alle</span></a></div>'
        '<a href="/de/book/x/9783000000000">Buch</a>'
        for name in sections
    )


ENV_VARS = (
    "READO_PROFILE",
    "READO_SECOND_PROFILE",
    "READO_WISHLIST_URL",
    "READO_SECOND_WISHLIST_URL",
    "READO_TBR_URL",
    "READO_READING_URL",
    "READO_COMPLETED_URL",
    "READO_ABANDONED_URL",
    "READO_FINISHED_LISTS",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):  # type: ignore[no-untyped-def]
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_parse_profile_lists_maps_sections_to_list_types() -> None:
    lists = parse_profile_lists(profile_html(["Wishlist", "Stack", "Read", "Favorites"]))

    assert lists == {
        "wishlist": LIST.format(IDS["Wishlist"]),
        "tbr": LIST.format(IDS["Stack"]),
        "completed": LIST.format(IDS["Read"]),
    }


def test_reado_profile_url_accepts_name_or_url() -> None:
    assert reado_profile_url("someone") == "https://reado.app/de/profile/someone"
    assert reado_profile_url(" https://reado.app/en/profile/someone/ ") == (
        "https://reado.app/de/profile/someone"
    )


def test_plan_uses_configured_urls_without_profile(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("READO_FINISHED_LISTS", "1")
    monkeypatch.setenv("READO_WISHLIST_URL", "https://reado.app/de/lists/w")
    monkeypatch.setenv("READO_ABANDONED_URL", "https://reado.app/de/lists/a")

    plan = plan_reado_lists(read_profile=lambda _: pytest.fail("no profile configured"))

    assert plan.ordered() == [
        ("wishlist", "https://reado.app/de/lists/w"),
        ("abandoned", "https://reado.app/de/lists/a"),
    ]
    assert plan.warnings == []


def test_profile_wins_and_skips_lists_it_no_longer_shows(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("READO_FINISHED_LISTS", "true")
    monkeypatch.setenv("READO_PROFILE", "someone")
    monkeypatch.setenv("READO_WISHLIST_URL", "https://reado.app/de/lists/old-id")
    monkeypatch.setenv("READO_ABANDONED_URL", "https://reado.app/de/lists/deleted")
    profiles: list[str] = []

    def read_profile(url: str):  # type: ignore[no-untyped-def]
        profiles.append(url)
        return parse_profile_lists(profile_html(["Wishlist", "Stack"]))

    plan = plan_reado_lists(read_profile=read_profile)

    assert profiles == ["https://reado.app/de/profile/someone"]
    assert plan.ordered() == [
        ("wishlist", LIST.format(IDS["Wishlist"])),
        ("tbr", LIST.format(IDS["Stack"])),
    ]
    assert plan.notes == ["READO-Liste Abgebrochen steht nicht mehr im Profil, übersprungen"]
    assert plan.warnings == []


def test_unreadable_profile_falls_back_to_configured_urls(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("READO_PROFILE", "someone")
    monkeypatch.setenv("READO_WISHLIST_URL", "https://reado.app/de/lists/w")

    def broken(_: str):  # type: ignore[no-untyped-def]
        raise ReadoError("HTTP 500")

    plan = plan_reado_lists(read_profile=broken)

    assert plan.ordered() == [("wishlist", "https://reado.app/de/lists/w")]
    assert plan.warnings == ["READO-Profil nicht lesbar, verwende gespeicherte Listen-Links"]


def test_second_profile_provides_the_second_wishlist(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("READO_FINISHED_LISTS", "1")
    monkeypatch.setenv("READO_PROFILE", "someone")
    monkeypatch.setenv("READO_SECOND_PROFILE", "partner")

    def read_profile(url: str):  # type: ignore[no-untyped-def]
        sections = ["Wishlist"] if url.endswith("/partner") else ["Wishlist", "Read"]
        return parse_profile_lists(profile_html(sections))

    plan = plan_reado_lists(read_profile=read_profile)

    assert [list_type for list_type, _ in plan.ordered()] == [
        "wishlist",
        "second_wishlist",
        "completed",
    ]


def test_only_wishlists_are_read_by_default(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("READO_PROFILE", "someone")
    monkeypatch.setenv("READO_SECOND_PROFILE", "partner")
    monkeypatch.setenv("READO_COMPLETED_URL", "https://reado.app/de/lists/c")

    def read_profile(url: str):  # type: ignore[no-untyped-def]
        sections = ["Wishlist"] if url.endswith("/partner") else ["Wishlist", "Stack", "Read"]
        return parse_profile_lists(profile_html(sections))

    plan = plan_reado_lists(read_profile=read_profile)

    assert [list_type for list_type, _ in plan.ordered()] == ["wishlist", "second_wishlist"]
    assert plan.notes == [
        "READO_COMPLETED_URL ignoriert: abgeschlossene Listen werden nur mit "
        "READO_FINISHED_LISTS=1 gelesen"
    ]
    assert plan.warnings == []


def test_missing_wishlist_is_a_warning(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("READO_PROFILE", "someone")

    plan = plan_reado_lists(read_profile=lambda _: {})

    assert plan.urls == {}
    assert plan.warnings == [
        "Keine READO-Wunschliste gefunden (READO_PROFILE oder READO_WISHLIST_URL)"
    ]


def test_without_reado_variables_nothing_is_read_and_nothing_warns() -> None:
    plan = plan_reado_lists(read_profile=lambda _: pytest.fail("no profile configured"))

    assert plan.urls == {}
    assert plan.warnings == []
    assert plan.notes == ["READO nicht eingerichtet: Wunschlisten kommen per /wunschliste vom Bot"]


def test_bot_check_on_profile_blocks_without_extra_warnings(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("READO_PROFILE", "someone")
    monkeypatch.setenv("READO_SECOND_PROFILE", "partner")
    monkeypatch.setenv("READO_WISHLIST_URL", "https://reado.app/de/lists/w")
    profiles: list[str] = []

    def blocked(url: str):  # type: ignore[no-untyped-def]
        profiles.append(url)
        raise ReadoBlockedError("Cloudflare")

    plan = plan_reado_lists(read_profile=blocked)

    assert plan.blocked
    assert profiles == ["https://reado.app/de/profile/someone"]  # second profile not tried
    assert plan.warnings == []
