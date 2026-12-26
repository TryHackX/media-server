"""The music player in a real browser: the queue against the page it was started from, and two tabs of one browser.

Run by hand before a release that touches the player or the library (see browser_harness.py).
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from browser_harness import Site, Viewer, ffmpeg_binary

STATE = """() => ({
  title: document.querySelector(".audio-dock__title")?.textContent ?? "",
  button: document.querySelector(".audio-dock .player-control--primary")?.getAttribute("aria-label") ?? "",
  elapsed: document.querySelector(".audio-dock__time--elapsed")?.textContent ?? "",
  queue: [...document.querySelectorAll(".queue-item")].map((row) => row.querySelector(".queue-item__index")?.textContent + " " + row.querySelector("strong").textContent)
})"""


@pytest.fixture(scope="module")
def songs(_site_session: Site) -> None:
    folder = _site_session.media / "music" / "Album"
    folder.mkdir(parents=True, exist_ok=True)
    for number in range(1, 9):
        # Every other one lossless; the title says the opposite order of the file names.
        file: Path = folder / f"{number:02} - Plik.{'flac' if number % 2 else 'mp3'}"
        subprocess.run([ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={200 + number * 40}:duration=40",
                        "-metadata", f"title=Utwór {9 - number}", str(file)], check=True)


@pytest.fixture
def listener(songs: None, site: Site, viewer: Viewer) -> Viewer:
    site.catalogue()
    site.database.user("sluchacz", group=site.database.group("sluchacze", can_access_music=1, can_download_selection=1))
    viewer.sign_in("sluchacz")
    return viewer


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
