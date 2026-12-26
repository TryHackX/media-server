"""One thing done to many ticked files, in a real browser. Run by hand before a release that touches the library page (see browser_harness.py)."""
from __future__ import annotations

import re

import pytest
from browser_harness import Viewer


@pytest.fixture
def ticking(listener: Viewer) -> Viewer:
    """In the album of eight, with every right the bar asks for."""
    database = listener.site.database
    database.execute("UPDATE permission_groups SET can_favorite = 1 WHERE name = 'sluchacze'")
    listener.page.goto(f"{listener.site.url}/music/?directory={database.directory_id('Album', 'music')}")
    listener.page.locator(".media-check").nth(7).wait_for()
    return listener


def _tick(viewer: Viewer, *places: int) -> None:
    for place in places:
        # Not before the cards have settled: a press on one still moving in lands beside its box.
        viewer.page.locator(".media-check").nth(place).click()


def _press(viewer: Viewer, name: str) -> None:
    viewer.page.locator(".selection-bar").get_by_role("button", name=name, exact=True).click()


def _undo(viewer: Viewer, said: str | re.Pattern[str]) -> None:
    toast = viewer.page.locator(".toast", has_text=said)
    toast.wait_for()
    toast.get_by_role("button", name="Cofnij").click()


def test_ticked_tracks_go_to_a_list_as_they_stand_on_the_page_and_come_back(ticking: Viewer) -> None:
    page, database = ticking.page, ticking.site.database
    assert not page.locator(".selection-bar").is_visible()
    _tick(ticking, 4, 1)
    names = page.locator(".media-card__title").all_inner_texts()
    _press(ticking, "Dodaj do kolekcji")
    window = page.get_by_role("dialog", name="Dodaj do kolekcji")
    window.get_by_label("Nazwa nowej playlisty").fill("Dwa")
    window.get_by_role("button", name="Utwórz i dodaj").click()
    page.locator(".toast", has_text="Dodano 2 pozycje do listy „Dwa”.").wait_for()
    on_list = "SELECT mi.title FROM user_collection_items i JOIN media_items mi ON mi.id = i.media_item_id ORDER BY i.position"
    assert [row["title"] for row in database.rows(on_list)] == [names[1], names[4]]
    _undo(ticking, "Dodano 2 pozycje do listy „Dwa”.")
    ticking.wait_until(lambda: database.rows(on_list) == [], "„Cofnij” nie zdjęło ich z listy")


def test_hearts_a_genre_and_a_queue_for_all_that_is_ticked(ticking: Viewer) -> None:
    page, database = ticking.page, ticking.site.database
    _tick(ticking, 0)
    _press(ticking, "Zaznacz wszystkie")
    assert page.locator(".selection-bar__count").inner_text() == "Wybrano: 8" and page.locator(".media-check input:checked").count() == 8
    _press(ticking, "Ulubione")
    hearts = page.locator(".media-card__favorite[aria-pressed=true]")
    ticking.wait(lambda: hearts.count() == 8, "karty nie pokazały serc")
    _undo(ticking, "Dodano do ulubionych: 8 pozycji.")
    ticking.wait(lambda: hearts.count() == 0, "„Cofnij” nie zabrało serc")

    _press(ticking, "Gatunek")
    page.get_by_role("dialog", name="Gatunek").get_by_label("Gatunek").fill("Ambient")
    page.keyboard.press("Enter")
    genres = "SELECT COUNT(*) FROM media_metadata_overrides WHERE genre = 'Ambient'"
    ticking.wait_until(lambda: database.value(genres) == 8, "gatunek się nie zapisał")
    _undo(ticking, "Zmieniono gatunek 8 pozycji.")
    ticking.wait_until(lambda: database.value(genres) == 0, "„Cofnij” nie przywróciło gatunku")

    _press(ticking, "Odznacz wszystkie")
    assert not page.locator(".selection-bar").is_visible() and page.locator(".media-check input:checked").count() == 0
    _tick(ticking, 2, 5)
    _press(ticking, "Odtwórz")
    page.locator(".audio-dock__queue").click()
    ticking.wait(lambda: page.locator(".queue-item").count() == 2, "w kolejce nie ma dwóch utworów")


def test_a_folder_goes_to_a_list_from_its_menu(ticking: Viewer) -> None:
    page = ticking.page
    made = ticking.bridge("collection_create", {"name": "Cały", "media_kind": "music"})["body"]["id"]
    page.goto(f"{ticking.site.url}/music/")
    page.locator(".media-card--folder", has_text="Album").get_by_role("button", name=re.compile("Więcej działań")).click()
    page.get_by_role("menuitem", name="Dodaj folder do kolekcji").click()
    page.get_by_role("dialog", name="Dodaj do kolekcji").get_by_role("button", name="Dodaj", exact=True).click()
    page.get_by_text("Dodano 8 pozycji do listy „Cały”.").wait_for()
    assert ticking.site.database.value("SELECT COUNT(*) FROM user_collection_items WHERE collection_id = %s", (made,)) == 8
