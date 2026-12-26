"""The music player in a real browser: the queue against the page it was started from, and two tabs of one browser."""
from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Iterator

import pytest
from browser_harness import Site, Viewer, ffmpeg_binary

from media_server.catalog import scan_catalog

STATE = """() => ({
  title: document.querySelector(".audio-dock__title")?.textContent ?? "",
  button: document.querySelector(".audio-dock .player-control--primary")?.getAttribute("aria-label") ?? "",
  elapsed: document.querySelector(".audio-dock__time--elapsed")?.textContent ?? "",
  queue: [...document.querySelectorAll(".queue-item")].map((row) => row.querySelector(".queue-item__index")?.textContent + " " + row.querySelector("strong").textContent)
})"""


def _shown(viewer: Viewer) -> list[str]:
    return viewer.page.locator(".media-card__title").all_inner_texts()


def _state(viewer: Viewer) -> dict:
    return viewer.page.evaluate(STATE)


def _press(viewer: Viewer, title: str) -> None:
    viewer.page.locator(".media-card", has_text=title).first.locator(".media-card__open").click()
    viewer.wait(lambda: _state(viewer)["title"] == title and _state(viewer)["button"] == "Pauza", "utwór nie ruszył")


def _no_shuffle(viewer: Viewer) -> None:
    viewer.page.locator(".audio-dock__shuffle").click()
    viewer.page.get_by_role("menuitemradio", name="Wyłączone").click()


@pytest.fixture
def foreign(_site_session: Site) -> Iterator[None]:
    """Three short tracks Chrome does not play, gone again before the next test counts the library."""
    folder = _site_session.media / "music" / "Obce"
    folder.mkdir(parents=True)
    for name, title, options in (("1.wma", "Obcy WMA", ()), ("2.m4a", "Obcy ALAC", ("-c:a", "alac")), ("3.wv", "Obcy WavPack", ())):
        subprocess.run([ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=duration=4",
                        "-metadata", f"title={title}", *options, str(folder / name)], check=True)
    yield
    shutil.rmtree(folder)


def test_an_album_in_kinds_this_browser_does_not_know_is_heard(foreign: None, listener: Viewer) -> None:
    """It stood on the list with its cover, and the player passed over every track of it."""
    listener.page.goto(f"{listener.site.url}/music/?directory={listener.site.database.directory_id('Obce', 'music')}")
    listener.page.wait_for_selector(".media-card")
    _press(listener, "Obcy WMA")
    _no_shuffle(listener)
    for title in ("Obcy WMA", "Obcy ALAC", "Obcy WavPack"):
        listener.wait_until(lambda: _state(listener)["title"] == title and _state(listener)["elapsed"].endswith("2"), f"nie słychać: {title}")
    played = {path.partition("/v1/")[2].partition("/")[0] for _, path, _, _ in listener.site.requests if "/v1/" in path}
    assert "audio" in played and "files" not in played, "none of them was asked for as it is"


def test_a_filtered_and_sorted_list_plays_as_it_stands(listener: Viewer) -> None:
    album = listener.site.database.directory_id("Album", "music")
    listener.page.goto(f"{listener.site.url}/music/?directory={album}&format=flac")
    listener.page.wait_for_selector(".media-card")
    listener.page.get_by_label("Sortowanie biblioteki").select_option("title_asc")
    listener.wait(lambda: _shown(listener) == ["Utwór 2", "Utwór 4", "Utwór 6", "Utwór 8"], "lista ma inną kolejność")
    assert listener.page.get_by_role("button", name="Odtwórz wyniki").count() == 1
    _press(listener, "Utwór 4")
    _no_shuffle(listener)
    listener.page.locator(".audio-dock__queue").click()
    listener.wait(lambda: _state(listener)["queue"] == ["1 Utwór 2", "2 Utwór 4", "3 Utwór 6", "4 Utwór 8"], "kolejka jest inna niż lista")
    listener.page.reload()
    listener.wait(lambda: _state(listener)["title"] == "Utwór 4", "po odświeżeniu nie ma utworu")
    listener.page.get_by_role("button", name="Następny", exact=True).click()
    listener.wait(lambda: _state(listener)["title"] == "Utwór 6", "następny nie jest z listy")


def test_the_way_back_from_a_second_source_leads_to_the_whole_library(listener: Viewer) -> None:
    """The crumb "Muzyka" opened the second disk again, and Back changed the address and nothing on the screen."""
    site, page = listener.site, listener.page
    second = site.media / "music2"
    (second / "Drugi album").mkdir(parents=True, exist_ok=True)
    shutil.copy(next((site.media / "music" / "Album").glob("*.mp3")), second / "Drugi album" / "1.mp3")
    scan_catalog(database=site.database.config, root_slug="music2", root_path=second, root_kind="music", apply=True)

    def crumbs() -> list[str]:
        return page.locator(".breadcrumbs button").all_inner_texts()

    page.goto(f"{site.url}/music/")
    page.wait_for_selector(".media-card")
    top = _shown(listener)
    assert "Music2" in top and "Album" in top
    for opened, way in (("Music2", ["Muzyka", "Music2"]), ("Drugi album", ["Muzyka", "Music2", "Drugi album"])):
        page.locator(".media-card", has_text=opened).first.locator(".media-card__open").click()
        listener.wait(lambda: crumbs() == way, f"zła droga do: {opened}")
    page.reload()
    listener.wait(lambda: crumbs() == ["Muzyka", "Music2", "Drugi album"], "po odświeżeniu inna droga")
    page.go_back()
    listener.wait(lambda: crumbs() == ["Muzyka", "Music2"], "Wstecz nie wróciło do źródła")
    page.go_back()
    listener.wait(lambda: _shown(listener) == top and crumbs() == ["Muzyka"], "Wstecz nie wróciło na górę")
    page.locator(".media-card", has_text="Music2").first.locator(".media-card__open").click()
    listener.wait(lambda: len(crumbs()) == 2, "drugi raz nie wszedł do źródła")
    page.locator(".breadcrumbs button").first.click()
    listener.wait(lambda: _shown(listener) == top and page.url == f"{site.url}/music/", "okruszek nie prowadzi na górę")


def test_the_download_takes_what_the_filters_left(listener: Viewer) -> None:
    album = listener.site.database.directory_id("Album", "music")
    listener.page.goto(f"{listener.site.url}/music/?directory={album}&format=mp3")
    listener.page.wait_for_selector(".media-card")
    with listener.page.expect_request(re.compile("action=search_archive")) as asked:
        listener.page.get_by_role("button", name="Pobierz wyniki").click()
    answer = asked.value.response().json()
    assert answer["transfer"]["count"] == 4
    # Results are a selection to the server, a folder is not: each button follows its own right.
    listener.page.get_by_label("Format").select_option("")
    listener.wait(lambda: len(_shown(listener)) == 8, "filtr został")
    assert listener.page.get_by_role("button", name="Pobierz folder").count() == 0


def test_one_of_two_tabs_sounds(listener: Viewer) -> None:
    listener.page.goto(f"{listener.site.url}/music/?directory={listener.site.database.directory_id('Album', 'music')}")
    listener.page.wait_for_selector(".media-card")
    _press(listener, "Utwór 3")
    listener.page.wait_for_timeout(3000)
    other = Viewer(listener.page.context.new_page(), listener.site)
    other.page.goto(listener.site.url + "/")
    other.wait(lambda: _state(other)["title"] == "Utwór 3", "druga karta nie pokazuje kolejki")
    other.page.wait_for_timeout(2000)
    assert (_state(listener)["button"], _state(other)["button"]) == ("Pauza", "Odtwórz")
    other.page.locator(".audio-dock .player-control--primary").click()
    other.wait(lambda: _state(other)["button"] == "Pauza" and _state(listener)["button"] == "Odtwórz", "grają obie karty albo żadna")


def test_a_file_that_is_gone_is_said_so_and_the_music_plays_on(listener: Viewer) -> None:
    """The refusal took the place of the whole page, and the music went with it."""
    listener.site.database.execute("UPDATE permission_groups SET can_download_file = 1 WHERE slug = 'sluchacze'")
    page, album = listener.page, listener.site.media / "music" / "Album"
    page.goto(f"{listener.site.url}/music/?directory={listener.site.database.directory_id('Album', 'music')}")
    _press(listener, "Utwór 8")
    card = page.locator(".media-card", has_text="Utwór 7")

    def save() -> None:
        card.locator(".media-card__more").click()
        page.get_by_role("menuitem", name="Pobierz", exact=True).click()

    with page.expect_download() as saved:
        save()
    assert saved.value.suggested_filename == "02 - Plik.mp3"
    (album / "02 - Plik.mp3").rename(album / "zabrany")
    try:
        save()
        page.locator(".toast", has_text="Tego pliku nie ma już na dysku serwera.").wait_for()
        assert _state(listener)["button"] == "Pauza" and "/music/" in page.url
    finally:
        (album / "zabrany").rename(album / "02 - Plik.mp3")


def test_an_album_described_wrongly_is_corrected_once_and_put_back(listener: Viewer) -> None:
    page, database = listener.page, listener.site.database
    database.execute("UPDATE users SET role = 'admin' WHERE username = %s", (page.locator(".user-chip__name").inner_text(),))
    page.goto(f"{listener.site.url}/music/")
    card = page.locator(".media-card--folder", has_text="Album").first
    card.locator(".media-card__more").click()
    page.get_by_role("menuitem", name="Popraw opisy").click()
    dialog = page.get_by_role("dialog")
    assert dialog.get_by_role("button", name="Zapisz zmiany").is_disabled()
    dialog.get_by_label("Artysta").fill("Zespół Próbny")
    dialog.get_by_text("→ Zespół Próbny").first.wait_for()
    assert dialog.get_by_text("→ Zespół Próbny").count() == dialog.locator("li").count() == 8
    dialog.get_by_role("button", name="Zapisz zmiany").click()
    page.get_by_text("Poprawiono opisy 8 utworów.").wait_for()
    corrected = "SELECT COUNT(*) FROM media_metadata_overrides WHERE artist = 'Zespół Próbny'"
    assert database.value(corrected) == 8
    page.get_by_role("button", name="Cofnij").click()
    listener.wait(lambda: database.value(corrected) == 0, "zmiana nie została cofnięta")
