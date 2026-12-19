from __future__ import annotations

from types import SimpleNamespace

from backend.api.models.season import SeasonAPIRequestDetached
from backend.utils.season_ordering import order_initial_seasons, season_type_from_name


def _season(name: str, slug: str) -> SeasonAPIRequestDetached:
    return SeasonAPIRequestDetached(name=name, slug=slug)


def _slugs(seasons) -> list[str]:
    return [season.slug for season in seasons]


def test_initial_order_puts_unnumbered_seasons_before_sorted_numbered_seasons():
    seasons = [
        _season("Extras", "extras"),
        _season("Season 2", "debunked-season-2-season"),
        _season("Season 1", "debunked-season-1-season"),
    ]

    ordered = order_initial_seasons(seasons)

    assert _slugs(ordered) == [
        "extras",
        "debunked-season-1-season",
        "debunked-season-2-season",
    ]


def test_initial_order_preserves_api_order_for_multiple_unnumbered_seasons():
    seasons = [
        _season("Extras", "extras"),
        _season("Specials", "specials"),
        _season("Season 3", "example-season-3-season"),
        _season("Season 1", "example-season-1-season"),
        _season("Season 2", "example-season-2-season"),
    ]

    ordered = order_initial_seasons(seasons)

    assert _slugs(ordered) == [
        "extras",
        "specials",
        "example-season-1-season",
        "example-season-2-season",
        "example-season-3-season",
    ]


def test_initial_order_sorts_year_seasons_in_both_dailywire_slug_formats():
    seasons = [
        _season("Extras", "extras"),
        _season("2026", "the-andrew-klavan-show-2026-season"),
        _season("2024", "the-andrew-klavan-show-2024-season"),
        _season("2025", "the-andrew-klavan-show-season-2025"),
        _season("2023", "the-andrew-klavan-show-season-2023"),
    ]

    ordered = order_initial_seasons(seasons)

    assert [season.name for season in ordered] == [
        "Extras",
        "2023",
        "2024",
        "2025",
        "2026",
    ]


def test_initial_order_leaves_fully_unstructured_api_order_unchanged():
    seasons = [
        _season("Bonus", "bonus"),
        _season("Extras", "extras"),
        _season("Archive", "archive"),
    ]

    assert order_initial_seasons(seasons) == seasons


def test_jordan_peterson_keeps_internal_order_but_classifies_extras_by_name():
    seasons = [
        _season("Extras 3", "purple-season-1-season"),
        _season("Extras 2", "purple-season-2-season"),
        _season("Extras 1", "purple-season-3-season"),
        _season("2020", "2020"),
        _season("2021", "2021"),
        _season("2022", "2022"),
        _season("2023", "2023"),
        _season("2024", "2024"),
        _season("2025", "purple-season-4-season"),
    ]

    ordered = order_initial_seasons(seasons)

    assert [season.name for season in ordered] == [
        "2020",
        "2021",
        "2022",
        "2023",
        "2024",
        "Extras 3",
        "Extras 2",
        "Extras 1",
        "2025",
    ]
    assert season_type_from_name("Extras 1", specials_names=(r"(?i)\bextras?\b",)).value == "extra"
    assert season_type_from_name("2025", specials_names=(r"(?i)\bextras?\b",)).value == "normal"


def test_a_season_named_extra_or_extras_starts_as_specials_on_every_site():
    from backend.utils.season_ordering import number_initial_seasons
    from sources import site_for

    youtube = site_for("https://www.youtube.com/@veritasium", "ytdlp").specials_names
    assert season_type_from_name("Extras", specials_names=youtube).value == "extra"
    assert season_type_from_name(" extra ", specials_names=youtube).value == "extra"
    assert season_type_from_name("Specials", specials_names=youtube).value == "extra"
    assert season_type_from_name("special", specials_names=youtube).value == "extra"
    assert season_type_from_name("Christmas Specials", specials_names=youtube).value == "normal"
    # Only the whole name: a playlist called Extra History is a season like the rest.
    assert season_type_from_name("Extra History", specials_names=youtube).value == "normal"
    # A collection type without specials, such as Music, has none at all.
    assert season_type_from_name("Extras", specials_names=None).value == "normal"
    seasons = [SimpleNamespace(name="Extras", slug="extras"), SimpleNamespace(name="Tutorials", slug="tutorials")]
    assert [(season.name, number) for season, _index, _type, number in number_initial_seasons(seasons, specials_names=youtube)] == [
        ("Extras", 0), ("Tutorials", 1),
    ]


def test_the_daily_wire_keeps_its_extras_seasons_as_specials_by_its_contract():
    from sources import site_for

    daily_wire = site_for("https://www.dailywire.com/show/the-ben-shapiro-show", "dailywire").specials_names
    assert season_type_from_name("Bonus Extras", specials_names=daily_wire).value == "extra"
    assert season_type_from_name("Extra History", specials_names=daily_wire).value == "extra"
    assert season_type_from_name("Season 3", specials_names=daily_wire).value == "normal"
    # A Site's own pattern minds case unless it says otherwise.
    assert season_type_from_name("Bonus Extras", specials_names=(r"\bExtras\b",)).value == "extra"
    assert season_type_from_name("bonus extras", specials_names=(r"\bExtras\b",)).value == "normal"


def test_music_has_no_specials():
    from backend.services.sites import specials_names_on
    from backend.types.collection_types import CollectionType
    from sources import site_for

    youtube = site_for("https://www.youtube.com/@veritasium", "ytdlp")
    assert specials_names_on(youtube, CollectionType.MUSIC.value) is None
    assert specials_names_on(youtube, CollectionType.SERIES.value) == ()