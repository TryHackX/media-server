"""Moving between pages in a real browser: a slow server, no network, a new build, Back."""
from __future__ import annotations

import hashlib
import re
import time

import pytest
from browser_harness import Viewer


def _heading(viewer: Viewer) -> str:
    return viewer.page.locator(".topbar h1").inner_text()


def _menu(viewer: Viewer, name: str) -> None:
    viewer.page.locator(".nav-list").get_by_role("link", name=name).click()


def _play(viewer: Viewer) -> None:
    viewer.page.goto(f"{viewer.site.url}/music/?directory={viewer.site.database.directory_id('Album', 'music')}")
    viewer.page.locator(".media-card__open").first.click()
    viewer.wait(lambda: viewer.page.evaluate("document.documentElement.classList.contains('is-audio-playing')"), "muzyka nie ruszyła")


def _plays(viewer: Viewer) -> bool:
    clock = viewer.page.locator(".audio-dock__time--elapsed")
    before = clock.inner_text()
    viewer.page.wait_for_timeout(1500)
    return clock.inner_text() != before


def test_the_menu_answers_at_once_while_the_page_before_still_waits_for_the_server(listener: Viewer) -> None:
    page = listener.page
    given_up: list[str] = []
    page.on("requestfailed", lambda request: given_up.append(request.url))
    page.route(re.compile("action=home"), lambda route: None)
    page.goto(listener.site.url + "/")
    page.wait_for_selector(".home-skeleton")
    started = time.monotonic()
    _menu(listener, "Muzyka")
    page.wait_for_selector(".media-card:not(.media-card--skeleton)")
    assert time.monotonic() - started < 3
    assert (_heading(listener), page.title()) == ("Muzyka", "Muzyka · TryHackX Media") and page.url.endswith("/music/")
    assert any("action=home" in url for url in given_up)
    # The page left halfway does not come back with a title, an address or a scroll of its own.
    page.route(re.compile("action=account&|action=account$"), lambda route: (page.wait_for_timeout(1200), route.continue_()))
    _menu(listener, "Moje konto")
    _menu(listener, "Muzyka")
    page.wait_for_timeout(2500)
    assert (_heading(listener), page.url) == ("Muzyka", listener.site.url + "/music/")


def test_without_the_network_a_page_never_opened_leaves_the_music_playing(listener: Viewer) -> None:
    page = listener.page
    _play(listener)
    page.evaluate("window.ta_sama_karta = true")
    address = page.url
    page.context.set_offline(True)
    _menu(listener, "Moje konto")
    page.locator(".toast", has_text="Brak połączenia z serwerem").wait_for()
    assert page.url == address and _heading(listener) == "Muzyka"
    assert page.evaluate("window.ta_sama_karta") is True and _plays(listener)
    page.context.set_offline(False)
    _menu(listener, "Moje konto")
    listener.wait(lambda: _heading(listener) == "Moje konto", "strona nie otworzyła się po powrocie sieci")
    assert page.evaluate("window.ta_sama_karta") is True


def test_a_new_build_is_loaded_with_the_page_that_was_asked_for(listener: Viewer) -> None:
    page = listener.page
    page.goto(f"{listener.site.url}/music/")
    page.wait_for_selector(".media-card")
    page.evaluate("window.ta_sama_karta = true")
    gone = re.compile(r"/assets/account-[\w-]+\.js")
    page.route(gone, lambda route: route.fulfill(status=404, body=""))
    page.on("framenavigated", lambda _frame: page.unroute(gone))
    _menu(listener, "Moje konto")
    listener.wait(lambda: "/account/" in page.url and page.locator(".account-stats").count() == 1, "nowa wersja się nie otworzyła")
    assert page.evaluate("window.ta_sama_karta === undefined")


# The service worker asks for files on its own, past what the test puts in the way.
@pytest.mark.parametrize("viewer", [{"service_workers": "block"}], indirect=True)
def test_a_visualizer_that_is_gone_with_the_old_build_does_not_cut_the_music(listener: Viewer) -> None:
    page = listener.page
    _play(listener)
    page.evaluate("window.ta_sama_karta = true")
    loaded = set(page.evaluate("performance.getEntriesByType('resource').map((entry) => entry.name)"))
    page.route(re.compile(r"/assets/[^/]+\.js"), lambda route: route.continue_() if route.request.url in loaded else route.fulfill(status=404, body=""))
    page.get_by_role("button", name="Wizualizacja").first.click()
    page.locator(".toast", has_text="Jest nowa wersja strony").wait_for()
    assert page.evaluate("window.ta_sama_karta") is True and _plays(listener)


@pytest.mark.parametrize("viewer", [{"viewport": {"width": 900, "height": 420}}], indirect=True)
def test_back_returns_to_the_same_spot(listener: Viewer) -> None:
    page = listener.page
    page.goto(listener.site.url + "/")
    page.wait_for_selector(".shelf-card:not(.shelf-card--skeleton)")
    page.evaluate("window.scrollTo(0, 500)")
    kept = page.evaluate("Math.round(window.scrollY)")
    assert kept > 200
    page.evaluate("document.querySelector('.nav-link[href$=\"/music/\"]').click()")
    listener.wait(lambda: _heading(listener) == "Muzyka", "biblioteka się nie otworzyła")
    page.wait_for_selector(".media-card")
    assert page.evaluate("window.scrollY") == 0
    page.go_back()
    listener.wait(lambda: page.locator(".shelf-card").count() > 0 and abs(page.evaluate("window.scrollY") - kept) < 2, "Wstecz nie wróciło w to samo miejsce")


def test_a_search_is_part_of_the_address(listener: Viewer) -> None:
    page = listener.page
    page.goto(f"{listener.site.url}/music/")
    page.wait_for_selector(".media-card")
    titles = page.locator(".media-card__title")
    page.get_by_role("searchbox").fill("utwór 8")
    listener.wait(lambda: page.url.endswith("?q=utw%C3%B3r+8") and "Utwór 8" in titles.all_inner_texts(), "wyszukiwania nie ma w adresie")
    found = titles.all_inner_texts()
    assert len(found) < 8
    page.reload()
    listener.wait(lambda: titles.all_inner_texts() == found, "po odświeżeniu inne wyniki")
    # A folder found by its name opens as a folder, and Back brings the results back.
    page.get_by_role("searchbox").fill("Album")
    page.locator(".media-card", has_text="Album").first.locator(".media-card__open").click()
    listener.wait(lambda: "directory=" in page.url and page.get_by_role("searchbox").input_value() == "", "folder otwarty jako wyniki")
    page.go_back()
    listener.wait(lambda: page.get_by_role("searchbox").input_value() == "Album" and page.url.endswith("?q=Album"), "Wstecz zgubiło wyniki")
    page.get_by_role("searchbox").fill("")
    listener.wait(lambda: page.url == f"{listener.site.url}/music/", "stare wyszukiwanie zostało w adresie")


def test_offline_a_page_opened_before_works_and_another_one_says_why_not(listener: Viewer) -> None:
    page = listener.page
    page.goto(f"{listener.site.url}/music/")
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload(wait_until="networkidle")
    listener.wait(lambda: page.evaluate("Boolean(navigator.serviceWorker.controller)"), "pamięć offline nie ruszyła")
    page.wait_for_timeout(500)
    page.context.set_offline(True)
    for path in ("music", "movies"):
        page.goto(f"{listener.site.url}/{path}/")
        page.get_by_role("heading", name="Brak połączenia z serwerem").wait_for()
    assert page.locator(".unreachable").count() == 0
    page.goto(f"{listener.site.url}/music/")
    page.locator(".unreachable").wait_for()
    page.context.set_offline(False)
    page.wait_for_selector(".media-card")


PHONE = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}


@pytest.mark.parametrize("viewer", [PHONE], indirect=True)
def test_back_on_a_phone_closes_what_is_open_before_it_leaves_the_folder(listener: Viewer) -> None:
    page = listener.page
    page.goto(f"{listener.site.url}/music/")
    page.locator(".media-card", has_text="Album").first.locator(".media-card__open").click()
    listener.wait(lambda: "directory=" in page.url, "folder się nie otworzył")
    folder = page.url
    page.locator(".media-card", has_text="Utwór 3").locator(".media-card__open").click()
    listener.wait(lambda: page.evaluate("document.documentElement.classList.contains('is-audio-playing')"), "muzyka nie ruszyła")
    page.locator(".audio-dock__track").click()

    def back_leaves(*left: bool) -> None:
        page.go_back()
        listener.wait(lambda: page.evaluate(
            """() => [".action-menu[aria-hidden=false]", ".queue-panel[aria-hidden=false]", ".has-player-sheet"].map((name) => Boolean(document.querySelector(name)))"""
        ) == list(left), "Wstecz nie zamknęło najwyższego okna")
        assert page.url == folder

    page.locator(".audio-dock__shuffle").click()
    page.locator(".action-menu").wait_for()
    back_leaves(False, False, True)
    page.locator(".audio-dock__queue").click()
    page.locator(".queue-panel[aria-hidden=false]").wait_for()
    back_leaves(False, False, True)
    back_leaves(False, False, False)
    page.locator(".mobile-menu-button").click()
    page.go_back()
    listener.wait(lambda: page.locator(".app-shell").get_attribute("data-sidebar-open") == "false", "menu zostało otwarte")
    assert page.url == folder
    page.wait_for_timeout(300)
    page.go_back()
    listener.wait(lambda: page.url == f"{listener.site.url}/music/" and page.locator(".media-card", has_text="Album").count() > 0, "Wstecz nie wróciło do biblioteki")


def test_typed_tags_are_not_lost_to_a_press_beside_the_window(listener: Viewer) -> None:
    page = listener.page
    page.goto(f"{listener.site.url}/music/?directory={listener.site.database.directory_id('Album', 'music')}")
    page.wait_for_selector(".media-card")
    page.locator(".media-card").first.get_by_role("button", name=re.compile("Więcej działań")).click()
    page.get_by_role("menuitem", name="Edytuj metadane").click()
    window = page.get_by_role("dialog", name="Edytuj metadane i okładkę")
    title = window.get_by_label("Tytuł")
    title.fill("Nowy tytuł")
    question = page.get_by_role("alertdialog", name="Porzucić zmiany?")
    for ask in (lambda: page.keyboard.press("Escape"), lambda: page.mouse.click(5, 450), page.go_back):
        ask()
        question.get_by_role("button", name="Anuluj").click()
        page.wait_for_timeout(300)
        assert title.input_value() == "Nowy tytuł"
    page.keyboard.press("Escape")
    question.get_by_role("button", name="Porzuć zmiany").click()
    listener.wait(lambda: not window.is_visible(), "okno się nie zamknęło")
    assert "directory=" in page.url and page.locator(".media-card").count() == 8


def test_the_keyboard_moves_the_track_by_seconds_and_space_belongs_to_what_has_the_focus(listener: Viewer) -> None:
    page = listener.page
    _play(listener)
    page.get_by_role("button", name="Pauza").click()
    bar = page.get_by_role("slider", name="Pozycja utworu")
    bar.focus()
    page.keyboard.press("Home")
    for _ in range(5):
        page.keyboard.press("ArrowRight")
    listener.wait(lambda: bar.get_attribute("aria-valuetext") == "0:25 z 0:40", "strzałki przesuwają o co innego")
    page.goto(f"{listener.site.url}/account/#collections")
    builder = page.locator("#collection-builder")
    builder.locator("summary").focus()
    page.keyboard.press("Space")
    listener.wait(lambda: builder.get_attribute("open") is not None, "sekcja się nie rozwinęła")
    assert page.get_by_role("button", name="Odtwórz", exact=True).count() == 1


def test_a_profile_that_is_not_there_is_not_a_broken_server(listener: Viewer) -> None:
    listener.site.database.execute("UPDATE permission_groups SET can_browse_profiles = 1")
    page = listener.page
    page.goto(f"{listener.site.url}/account/nikogo-takiego/")
    notice = page.locator(".notice--error")
    notice.wait_for()
    assert "nie istnieje albo jest prywatny" in notice.inner_text() and _heading(listener) == "nikogo-takiego"
    notice.get_by_role("link", name="Własny profil").click()
    page.locator(".account-stats").wait_for()
    assert _heading(listener) == "Moje konto"


def test_a_lost_connection_is_named_and_nothing_pretends_to_be_saved(listener: Viewer) -> None:
    """It said "Failed to fetch", in the browser's language, and the list kept a choice the server never got (M05-17, M05-41)."""
    page = listener.page
    page.goto(f"{listener.site.url}/account/#settings")
    digest = page.get_by_label("Przegląd nowości")
    digest.wait_for()
    listener.wait_until(digest.is_enabled, "ustawienie się nie wczytało")
    page.context.set_offline(True)
    digest.select_option("weekly")
    panel = page.locator(".account-panel", has=digest)
    panel.get_by_text("Brak połączenia z serwerem.").wait_for()
    assert digest.input_value() == "off"


def test_a_track_goes_to_a_playlist_from_any_page(listener: Viewer) -> None:
    """The player's "add to a playlist" worked on the library's own pages only, and offered other people's lists as well."""
    page = listener.page
    _play(listener)
    _menu(listener, "Start")
    listener.wait(lambda: _heading(listener) == "Panel główny" or page.locator(".home-libraries").count() == 1, "strona główna się nie otworzyła")
    page.locator(".audio-dock__queue").click()
    page.locator(".queue-panel [aria-current=true], .queue-item.is-current").first.hover()
    page.get_by_role("button", name=re.compile("do kolekcji$")).first.click()
    window = page.get_by_role("dialog", name="Dodaj do kolekcji")
    window.get_by_text("Utwórz pierwszą playlistę poniżej.").wait_for()
    window.get_by_label("Nazwa nowej playlisty").fill("Z odtwarzacza")
    window.get_by_role("button", name="Utwórz i dodaj").click()
    page.get_by_text("Dodano 1 pozycję do listy „Z odtwarzacza”.").wait_for()
    assert window.count() == 0
    database = listener.site.database
    assert database.value("SELECT COUNT(*) FROM user_collection_items i JOIN user_collections c ON c.id = i.collection_id WHERE c.name = 'Z odtwarzacza'") == 1


def test_a_press_anywhere_beside_the_queue_closes_it(listener: Viewer) -> None:
    page = listener.page
    _play(listener)
    queue, open_queue = page.locator(".queue-panel"), page.locator(".queue-panel[aria-hidden=false]")
    button = page.locator(".audio-dock__queue")
    bar = page.locator(".audio-dock__bar")
    for close in (lambda: bar.click(position={"x": 4, "y": 4}), lambda: page.locator(".audio-dock__title, .audio-dock__copy strong").first.click(),
                  lambda: page.locator(".page-content").click(position={"x": 30, "y": 30}, force=True), lambda: page.keyboard.press("Escape"), button.click):
        button.click()
        open_queue.wait_for()
        # Inside it a press changes nothing.
        queue.get_by_role("heading", name="Kolejka").click()
        assert open_queue.count() == 1
        close()
        queue.wait_for(state="hidden")


def test_a_list_of_the_account_is_searched_narrowed_and_turned_page_by_page(listener: Viewer) -> None:
    page, database = listener.page, listener.site.database
    user = database.value("SELECT id FROM users WHERE username = 'sluchacz'")
    root = database.value("SELECT root_id FROM media_items LIMIT 1")
    for number in range(23):
        path = f"Dawne/{number:02}.mp3"
        item = database.insert("media_items", root_id=root, relative_path=path, path_hash=hashlib.sha256(path.encode()).digest(),
                               directory_hash=hashlib.sha256(b"Dawne").digest(), media_kind="audio", mime_type="audio/mpeg", file_extension="mp3",
                               title=f"Dawny {number:02}", duration_ms=1000, size_bytes=1000, catalog_status="ready")
        database.insert("playback_stats", user_id=user, media_item_id=item, play_count=1, last_played_at=f"2026-01-01 03:04:{number:02}")
        if number < 3:
            database.insert("user_ratings", user_id=user, media_item_id=item, rating=4)
    page.goto(f"{listener.site.url}/account/#overview")
    panel = page.locator(".account-panel--entries", has=page.get_by_role("heading", name="Ostatnio odtwarzane")).first
    rows = panel.locator(".account-entry strong")
    listener.wait(lambda: rows.count() == 20, "pierwsza strona nie ma dwudziestu pozycji")
    assert rows.first.inner_text() == "Dawny 22" and panel.get_by_text("1 z 2", exact=True).count() == 1
    panel.get_by_role("button", name="Następna strona").click()
    listener.wait(lambda: rows.count() == 3, "druga strona nie przyszła")
    assert panel.get_by_role("button", name="Następna strona").is_disabled()
    panel.get_by_label("Ile pozycji na stronie").select_option("10")
    listener.wait(lambda: rows.count() == 10 and panel.get_by_text("1 z 3", exact=True).count() == 1, "lista nie wróciła na pierwszą stronę po dziesięć")
    panel.get_by_label("Szukaj: Ostatnio odtwarzane").fill("dawny 07")
    listener.wait(lambda: rows.all_inner_texts() == ["Dawny 07"], "szukanie nie zadziałało")
    panel.get_by_label("Szukaj: Ostatnio odtwarzane").fill("")
    panel.get_by_label("Filtr: Ostatnio odtwarzane").select_option("rated")
    listener.wait(lambda: rows.all_inner_texts() == ["Dawny 02", "Dawny 01", "Dawny 00"], "filtr nie zadziałał")
    # The size is remembered, the rest starts anew.
    page.reload()
    listener.wait(lambda: rows.count() == 10, "strona nie zapamiętała wielkości")
