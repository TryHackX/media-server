"""What somebody without an account hears and sees behind a shared link."""
from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest
from browser_harness import Site, Viewer, ffmpeg_binary, make_film

MEDIA = ".guest-player__media"


@pytest.fixture(scope="module")
def shared(_site_session: Site) -> None:
    music = _site_session.media / "music" / "Trzy krótkie"
    music.mkdir(parents=True, exist_ok=True)
    for number in (1, 2, 3):
        subprocess.run([ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={300 * number}:duration=2",
                        "-metadata", f"title=Utwór {number}", str(music / f"{number:02}.mp3")], check=True)
    movies = _site_session.media / "movies" / "Dla gościa"
    make_film(movies / "Film.mp4", seconds=150, megabits=4, tones=["pol"], embedded_subtitles=False)
    make_film(movies / "Obcy.mp4", seconds=20, codec="mpeg4", tones=["pol"], embedded_subtitles=False)


def _open(site: Site, viewer: Viewer, folder: str, kind: str, downloads: int = 0) -> None:
    site.catalogue()
    site.database.user("gospodarz")
    site.database.setting("guest_links_enabled", "1")
    link = site.runner.run(
        "$links = new GuestLinks($db);"
        "out($links->issue(identity($db, 'gospodarz'), ['target_kind' => 'directory', 'target_id' => %d, 'days' => 1, 'max_downloads' => %d], %s)['token']);"
        % (site.database.directory_id(folder, kind), downloads, json.dumps(site.url))
    )
    viewer.page.goto(f"{site.url}/guest/#{link}")
    viewer.page.wait_for_selector(".guest-item")


def _press(viewer: Viewer, title: str) -> None:
    viewer.page.locator(".guest-item", has_text=title).get_by_role("button", name="Odtwórz").click()


def _media(viewer: Viewer) -> dict[str, Any]:
    return viewer.page.evaluate("""(selector) => {
      const media = document.querySelector(selector);
      return {
        time: media?.currentTime ?? -1, running: Boolean(media) && !media.paused && media.readyState >= 3,
        title: document.querySelector(".guest-player__title")?.textContent ?? "",
        said: document.querySelector(".guest-header .form-status")?.textContent ?? "",
        same: media === window.__first
      };
    }""", MEDIA)


def test_the_key_of_a_link_is_never_part_of_an_address_the_server_sees(shared: None, site: Site, viewer: Viewer) -> None:
    """In the query it stood in the log of every web server on the way, good for ninety days; links made that way still open."""
    asked: list[str] = []
    viewer.page.on("request", lambda request: asked.append(request.url))
    _open(site, viewer, "Trzy krótkie", "music")
    key = viewer.page.url.partition("#")[2]
    assert len(key) == 32 and not [url for url in asked if key in url.partition("#")[0]]
    viewer.page.goto(f"{site.url}/guest/?token={key}")
    viewer.page.wait_for_selector(".guest-item")
    assert viewer.page.url == f"{site.url}/guest/#{key}"


def test_one_film_is_shared_from_its_card_with_a_code_to_scan(shared: None, site: Site, viewer: Viewer) -> None:
    site.catalogue()
    site.database.user("gospodarz")
    site.database.setting("guest_links_enabled", "1")
    viewer.sign_in("gospodarz")
    page = viewer.page
    page.goto(f"{site.url}/movies/?directory={site.database.directory_id('Dla gościa', 'movies')}")
    page.locator(".media-card", has_text="Film").first.get_by_role("button", name="Więcej").click()
    page.get_by_role("menuitem", name="Link dla osoby bez konta").click()
    page.get_by_role("button", name="Utwórz link").click()
    address = page.get_by_role("textbox", name="Adres linku")
    viewer.wait_until(lambda: "/guest/#" in address.input_value(), "nie ma adresu")
    code = page.get_by_role("img", name="Kod QR do zeskanowania telefonem").bounding_box()
    assert code is not None and min(code["width"], code["height"]) > 150
    page.goto(f"{site.url}/guest/{address.input_value().partition('/guest/')[2]}")
    page.wait_for_selector(".guest-header h1")
    assert page.locator(".guest-header").inner_text().splitlines()[:2] == ["UDOSTĘPNIONY FILM", "Film"]
    assert page.locator(".guest-item").count() == 0
    page.get_by_role("button", name="Odtwórz").click()
    viewer.wait_until(lambda: _media(viewer)["running"] and _media(viewer)["time"] > 1, "film nie ruszył")


def test_a_link_with_a_password_asks_for_it_once(shared: None, site: Site, viewer: Viewer) -> None:
    site.catalogue()
    site.database.user("gospodarz")
    site.database.setting("guest_links_enabled", "1")
    key = site.runner.run(
        "$links = new GuestLinks($db);"
        "out($links->issue(identity($db, 'gospodarz'), ['target_kind' => 'directory', 'target_id' => %d, 'password' => 'sesam'], '')['token']);" % site.database.directory_id("Trzy krótkie", "music")
    )
    page = viewer.page
    page.goto(f"{site.url}/guest/#{key}")
    password = page.get_by_label("Hasło")
    password.fill("sezam")
    password.press("Enter")
    viewer.wait_until(lambda: "To nie jest hasło" in page.locator(".guest-password").inner_text(), "brak słowa o złym haśle")
    password.fill("sesam")
    password.press("Enter")
    page.wait_for_selector(".guest-item")
    _press(viewer, "Utwór 1")
    viewer.wait_until(lambda: _media(viewer)["running"], "utwór nie ruszył mimo hasła")


def test_a_guest_hears_a_recording_their_browser_does_not_know(shared: None, site: Site, viewer: Viewer) -> None:
    folder = site.media / "music" / "Dla gościa obce"
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run([ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=duration=5", "-metadata", "title=Obcy", str(folder / "1.wma")], check=True)
    _open(site, viewer, "Dla gościa obce", "music")
    _press(viewer, "Obcy")
    viewer.wait_until(lambda: _media(viewer)["running"] and _media(viewer)["time"] > 1, "gość nie słyszy nagrania")
    assert _media(viewer)["said"] == ""


def test_the_last_download_takes_the_buttons_with_it(shared: None, site: Site, viewer: Viewer) -> None:
    _open(site, viewer, "Trzy krótkie", "music", downloads=1)
    save = viewer.page.get_by_role("button", name="Pobierz")
    assert save.count() == viewer.page.locator(".guest-item").count()
    with viewer.page.expect_download():
        save.first.click()
    viewer.wait_until(lambda: save.count() == 0, "przyciski zostały")
    assert "Pobrania: 1 z 1" in viewer.page.locator(".guest-header").inner_text()


def test_an_album_goes_on_by_itself_in_one_player(shared: None, site: Site, viewer: Viewer) -> None:
    """A phone lets a page start sound by itself only on the element a finger has started."""
    _open(site, viewer, "Trzy krótkie", "music")
    _press(viewer, "Utwór 1")
    viewer.wait_until(lambda: _media(viewer)["running"], "pierwszy utwór nie ruszył")
    viewer.page.evaluate("(selector) => { window.__first = document.querySelector(selector); }", MEDIA)
    for title in ("Utwór 2", "Utwór 3"):
        viewer.wait_until(lambda: _media(viewer)["title"] == title and _media(viewer)["running"], f"nie gra {title}")
        assert _media(viewer)["same"]


def test_a_shared_film_outlives_its_ticket(shared: None, site: Site, viewer: Viewer) -> None:
    _open(site, viewer, "Dla gościa", "movies")
    _press(viewer, "Film")
    viewer.wait_until(lambda: _media(viewer)["running"] and _media(viewer)["time"] > 1, "film nie ruszył")
    site.expire_tickets()
    site.cut()
    viewer.page.evaluate("(selector) => { document.querySelector(selector).currentTime = 120; }", MEDIA)
    viewer.wait_until(lambda: _media(viewer)["time"] > 122 and _media(viewer)["running"], "film nie gra dalej od wybranego miejsca", 20)
    assert _media(viewer)["said"] == ""


def test_a_shared_film_outlives_a_silent_break(shared: None, site: Site, viewer: Viewer) -> None:
    _open(site, viewer, "Dla gościa", "movies")
    _press(viewer, "Film")
    viewer.wait_until(lambda: _media(viewer)["running"] and _media(viewer)["time"] > 1, "film nie ruszył")
    site.hush()
    viewer.page.evaluate("(selector) => { document.querySelector(selector).currentTime = 120; }", MEDIA)
    viewer.page.wait_for_timeout(3000)
    site.silent = False
    viewer.wait_until(lambda: _media(viewer)["time"] > 122 and _media(viewer)["running"], "film nie gra dalej od wybranego miejsca", 40)
    assert _media(viewer)["said"] == ""


def test_a_file_no_browser_plays_is_named_and_the_next_one_plays(shared: None, site: Site, viewer: Viewer) -> None:
    _open(site, viewer, "Dla gościa", "movies")
    _press(viewer, "Obcy")
    viewer.wait_until(lambda: "nie pokazuje obrazu tego filmu" in _media(viewer)["said"], "brak komunikatu")
    _press(viewer, "Film")
    viewer.wait_until(lambda: _media(viewer)["running"] and _media(viewer)["said"] == "", "następny film nie ruszył")


@pytest.mark.parametrize("viewer", [{"locale": "de-DE"}], indirect=True)
def test_a_visitor_from_abroad_reads_english_and_a_link_for_listening_offers_no_downloads(shared: None, site: Site, viewer: Viewer) -> None:
    """Everything but the English browser's got Polish, the refusals Polish always, and a link that allows no download said "no limit" (M05-40, M05-N31)."""
    _open(site, viewer, "Trzy krótkie", "music")
    page = viewer.page
    assert (page.title(), page.locator("html").get_attribute("lang")) == ("Trzy krótkie · TryHackX Media", "en")
    assert "No downloads" in page.locator(".guest-header").inner_text()
    buttons = page.locator(".guest-item").first.get_by_role("button")
    assert buttons.all_inner_texts() == ["Play"]
    page.context.set_offline(True)
    buttons.first.click()
    viewer.wait_until(lambda: _media(viewer)["said"].startswith("No connection to the server."), "brak komunikatu o połączeniu")
    page.context.set_offline(False)
    site.database.execute("UPDATE guest_links SET revoked_at = CURRENT_TIMESTAMP(6)")
    buttons.first.click()
    viewer.wait_until(lambda: _media(viewer)["said"] == "This link has expired or does not exist.", "brak odmowy po angielsku")
