"""The library page in a real browser: long folders, folders come back to, the keyboard, links to one title.

Run by hand before a release that touches the library page (see browser_harness.py).
"""
from __future__ import annotations

import hashlib
import re
import shutil

import pytest
from browser_harness import Viewer

TITLES = "Array.from(document.querySelectorAll('.media-card__title'), (title) => title.textContent)"


@pytest.fixture
def long_folder(listener: Viewer):
    """Two hundred tracks; all but the first are known to the catalogue only."""
    database, music = listener.site.database, listener.site.media / "music"
    (music / "Duzy").mkdir(exist_ok=True)
    shutil.copy(next((music / "Album").glob("*.mp3")), music / "Duzy" / "000 - Nagranie.mp3")
    listener.site.catalogue()
    known = database.rows("SELECT * FROM media_items WHERE relative_path LIKE 'Duzy/%%'")[0]
    for number in range(1, 200):
        path = f"Duzy/{number:03} - Nagranie.mp3"
        database.insert("media_items", root_id=known["root_id"], relative_path=path, path_hash=hashlib.sha256(path.encode()).digest(),
                        directory_hash=known["directory_hash"], media_kind="audio", mime_type="audio/mpeg", file_extension="mp3",
                        title=f"Nagranie {number:03}", duration_ms=1000 * (1000 - number), size_bytes=1000, catalog_status="ready")
    yield database.directory_id("Duzy", "music")
    shutil.rmtree(music / "Duzy")


def _open(viewer: Viewer, address: str) -> None:
    viewer.page.goto(f"{viewer.site.url}/{address}")
    viewer.page.wait_for_selector(".media-card:not(.media-card--skeleton)")


def _shown(viewer: Viewer) -> list[str]:
    return viewer.page.evaluate(TITLES)


def _to_the_end(viewer: Viewer, count: int) -> None:
    def there() -> bool:
        viewer.page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        return len(_shown(viewer)) >= count

    viewer.wait(there, f"nie ma {count} kart")


def test_a_part_that_did_not_come_is_asked_for_again_and_nothing_is_lost(listener: Viewer, long_folder: int) -> None:
    page = listener.page
    broken = re.compile(r"action=browse.*[?&]page=3(&|$)")
    page.route(broken, lambda route: route.abort())
    _open(listener, f"music/?directory={long_folder}")
    _to_the_end(listener, 96)
    again = page.get_by_role("button", name="Nie udało się wczytać dalszej części")
    again.wait_for()
    assert len(_shown(listener)) == 96
    page.unroute(broken)
    again.click()
    _to_the_end(listener, 200)
    names = _shown(listener)
    assert names[1:] == [f"Nagranie {number:03}" for number in range(1, 200)]


def test_scrolling_while_the_order_changes_skips_nothing(listener: Viewer, long_folder: int) -> None:
    page = listener.page
    _open(listener, f"music/?directory={long_folder}")
    page.route(re.compile("sort=duration_asc.*"), lambda route: (page.wait_for_timeout(700), route.continue_()))
    page.get_by_label("Sortowanie biblioteki").select_option("duration_asc")
    for _ in range(5):
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        page.wait_for_timeout(100)
    page.unroute_all(behavior="wait")
    _to_the_end(listener, 200)
    assert _shown(listener)[1:] == [f"Nagranie {number:03}" for number in range(199, 0, -1)]


def test_a_folder_come_back_to_is_drawn_as_it_would_be_now(listener: Viewer) -> None:
    page = listener.page
    _open(listener, "music/")
    folder = page.locator(".media-card__open[aria-label*=Album]")
    folder.first.click()
    listener.wait(lambda: len(_shown(listener)) == 8, "folder się nie otworzył")
    for card in (0, 1):
        page.locator(".media-card").nth(card).locator(".media-check").click()
    assert page.get_by_role("button", name="Pobierz wybrane").is_enabled()
    crumbs = page.locator(".breadcrumbs button")
    crumbs.first.click()
    listener.wait(lambda: "Album" in _shown(listener), "powrót się nie udał")
    folder.first.click()
    listener.wait(lambda: len(_shown(listener)) == 8, "folder się nie otworzył drugi raz")
    assert page.locator(".media-check input:checked").count() == 0
    assert page.get_by_role("button", name="Pobierz wybrane").count() == 0
    order = _shown(listener)
    crumbs.first.click()
    listener.wait(lambda: "Album" in _shown(listener), "powrót się nie udał")
    page.get_by_label("Sortowanie biblioteki").select_option("title_asc")
    page.wait_for_timeout(500)
    page.go_back()
    listener.wait(lambda: _shown(listener) == sorted(order), "folder wrócił w starej kolejności")
    # A filter is part of the address, and Back brings both back.
    page.get_by_label("Format").select_option("flac")
    listener.wait(lambda: len(_shown(listener)) == 4, "filtr nie działa")
    page.get_by_label("Format").select_option("")
    listener.wait(lambda: len(_shown(listener)) == 8, "filtr został")


def test_the_keyboard_keeps_its_place_when_the_list_grows_and_when_a_track_moves(listener: Viewer, long_folder: int) -> None:
    page = listener.page
    focused = "document.activeElement.getAttribute('aria-label')"
    _open(listener, f"music/?directory={long_folder}")
    card = page.get_by_role("button", name="Odtwórz Nagranie 040")
    card.focus()
    page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    listener.wait(lambda: len(_shown(listener)) > 48, "lista nie urosła")
    assert page.evaluate(focused) == "Odtwórz Nagranie 040"
    songs = [listener.site.database.item_id(f"Duzy/{number:03} - Nagranie.mp3") for number in range(1, 5)]
    listener.bridge("collection_create", {"name": "Moja lista", "description": "", "media_kind": "music", "rules": None})
    playlist = listener.site.database.value("SELECT id FROM user_collections WHERE name = 'Moja lista'")
    for song in songs:
        listener.bridge("collection_item", {"collection_id": playlist, "media_item_id": song, "present": True})
    _open(listener, f"music/?collection={playlist}")
    assert page.locator(".library-filters:visible, .filter-toggle:visible").count() == 0
    up = page.get_by_role("button", name="Przenieś wyżej: Nagranie 004")
    up.focus()
    for expected in (["Nagranie 001", "Nagranie 002", "Nagranie 004", "Nagranie 003"], ["Nagranie 001", "Nagranie 004", "Nagranie 002", "Nagranie 003"]):
        page.keyboard.press("Enter")
        listener.wait(lambda: _shown(listener) == expected, "utwór się nie przesunął")
        page.wait_for_timeout(200)
        assert page.evaluate(focused) == "Przenieś wyżej: Nagranie 004"


def test_a_line_of_the_history_opens_that_very_track(listener: Viewer) -> None:
    page, database = listener.page, listener.site.database
    track = database.item_id("Album/06 - Plik.mp3")
    listener.bridge("playback", {"media_item_id": track, "event": "start"})
    page.goto(f"{listener.site.url}/account/")
    page.locator(".account-entry", has_text="Utwór 3").first.click()
    listener.wait(lambda: page.locator(".audio-dock__title").inner_text() == "Utwór 3" and len(_shown(listener)) == 8, "nie ruszył ten utwór")
    assert f"directory={database.directory_id('Album', 'music')}" in page.url
    page.goto(f"{listener.site.url}/music/?play=999999")
    page.locator(".toast", has_text="Tej pozycji nie ma już w bibliotece.").wait_for()
    listener.wait(lambda: "Album" in _shown(listener), "biblioteka się nie otworzyła")


def test_what_goes_wrong_is_said_where_it_can_be_seen(listener: Viewer, long_folder: int) -> None:
    page = listener.page
    _open(listener, f"music/?directory={long_folder}")
    heart = page.get_by_role("button", name=re.compile("Więcej działań: Nagranie 040"))
    heart.scroll_into_view_if_needed()
    page.wait_for_timeout(300)
    page.route(re.compile("action=file"), lambda route: route.abort())
    page.locator(".media-card", has_text="Nagranie 040").locator(".media-card__open").click()
    message = page.locator(".toast, .audio-dock__subtitle.is-status").first
    message.wait_for()
    on_screen = "(node) => { const box = node.getBoundingClientRect(); return box.top >= 0 && box.bottom <= innerHeight; }"
    listener.wait(lambda: message.evaluate(on_screen), "komunikat jest poza ekranem", 5)
    page.goto(f"{listener.site.url}/music/?directory=999999")
    page.get_by_text("Folder jest niedostępny.").wait_for()
    page.get_by_role("link", name="Przejdź do biblioteki").click()
    listener.wait(lambda: "Album" in _shown(listener), "nie ma wyjścia do biblioteki")


def test_an_empty_library_says_what_it_waits_for_and_fills_by_itself(listener: Viewer) -> None:
    page, database = listener.page, listener.site.database
    database.execute("UPDATE media_roots SET is_enabled = 0")
    page.goto(f"{listener.site.url}/music/")
    page.get_by_text("Ta biblioteka nie ma jeszcze folderu z plikami.").wait_for()
    assert page.locator(".notice--error").count() == 0
    database.execute("UPDATE media_roots SET is_enabled = 1")
    database.execute("UPDATE media_directories SET deleted_at = CURRENT_TIMESTAMP(6)")
    page.reload()
    page.get_by_text("Trwa pierwszy skan.").wait_for()
    database.execute("UPDATE media_directories SET deleted_at = NULL")
    listener.wait(lambda: "Album" in _shown(listener), "strona sama nie zajrzała ponownie", 25)
    assert page.get_by_role("button", name="Odtwórz folder").count() == 1


@pytest.mark.parametrize("viewer", [{"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True}], indirect=True)
def test_the_menu_of_a_card_can_be_used_without_a_mouse(listener: Viewer) -> None:
    """The entry stood on could not be seen, the stars moved into the menu could not be reached, and Tab went to the top of the page (M07-14)."""
    page = listener.page
    listener.site.database.execute("UPDATE permission_groups SET can_rate = 1 WHERE name = 'sluchacze'")
    _open(listener, "music/")
    page.locator(".media-card__open[aria-label*=Album]").first.click()
    listener.wait(lambda: len(_shown(listener)) == 8, "folder się nie otworzył")
    # A phone's card has no room for the stars; its menu carries them.
    more = page.locator(".media-card").nth(1).locator("[aria-haspopup=menu]")
    more.focus()
    page.keyboard.press("Enter")
    menu = page.locator(".action-menu")
    first = menu.get_by_role("menuitem").first
    first.wait_for()
    assert first.evaluate("(entry) => entry === document.activeElement && getComputedStyle(entry).outlineStyle") == "solid"
    page.keyboard.press("ArrowUp")
    stars = menu.get_by_role("slider")
    assert stars.evaluate("(slider) => slider === document.activeElement")
    page.keyboard.press("Tab")
    assert first.evaluate("(entry) => entry === document.activeElement")
    page.keyboard.press("Escape")
    listener.wait(lambda: page.locator(".action-menu[aria-hidden=false]").count() == 0, "menu się nie zamknęło")
    assert more.evaluate("(button) => button === document.activeElement")
    page.keyboard.press("Enter")
    first.wait_for()
    page.keyboard.press("Tab")
    assert page.evaluate("() => document.activeElement.closest('.media-card') !== null"), "Tab goes on from the card"


def test_the_sections_stay_in_reach_under_the_header(listener: Viewer) -> None:
    page = listener.page
    page.goto(f"{listener.site.url}/account/")
    page.locator(".admin-subnav-bar").wait_for()
    for size in ({"width": 1280, "height": 800}, {"width": 390, "height": 844}):
        page.set_viewport_size(size)
        page.evaluate("document.querySelector('.admin-stage').style.minHeight = '3000px'")
        page.wait_for_timeout(200)
        page.evaluate("window.scrollTo(0, 900)")
        page.wait_for_timeout(200)
        header, bar = page.locator(".topbar").bounding_box(), page.locator(".admin-subnav-bar").bounding_box()
        assert 0 < bar["y"] - (header["y"] + header["height"]) < 16, size
        page.evaluate("window.scrollTo(0, 0)")
