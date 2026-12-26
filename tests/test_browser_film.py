"""A film in a real browser: what the clock says, what the picture shows, what is heard and written.

Run by hand before every release that touches the player (see browser_harness.py).
"""
from __future__ import annotations

import pytest
from browser_harness import Site, Viewer, make_film

LONG = "Zgodny.mkv"
OLD = "Stary.avi"
PLAIN = "Wprost.mp4"
DRAWN = "Obrazkowe.mkv"
WINDOWS = "Windows.wmv"
FOREIGN = "Obcy.mp4"


@pytest.fixture(scope="module")
def films(_site_session: Site) -> None:
    movies = _site_session.media / "movies"
    # Heavier than what the player loads ahead and the service reads ahead taken together.
    make_film(movies / LONG, seconds=150, megabits=8)
    make_film(movies / OLD, seconds=60, codec="mpeg4", tones=["pol"], embedded_subtitles=False)
    make_film(movies / PLAIN, seconds=150, megabits=4, tones=["pol"], embedded_subtitles=False)
    make_film(movies / DRAWN, seconds=150, megabits=2, tones=["pol"], drawn_subtitles=True)
    make_film(movies / WINDOWS, seconds=60, codec="wmv2", tones=["pol"], embedded_subtitles=False)
    # An mp4 like any other by its name, with a picture no browser decodes.
    make_film(movies / FOREIGN, seconds=60, codec="mpeg4", tones=["pol"], embedded_subtitles=False)
    make_film(movies / "Serial" / "Serial.S01E01.mkv", seconds=150, megabits=8, embedded_subtitles=False)
    make_film(movies / "Serial" / "Serial.S01E02.mkv", seconds=20, megabits=2, keyframe_every=2, embedded_subtitles=False)


@pytest.fixture
def household(films: None, site: Site, viewer: Viewer) -> Viewer:
    site.catalogue()
    site.database.user("widz")
    viewer.sign_in("widz")
    return viewer


def resume(viewer: Viewer, name: str, seconds: int) -> None:
    """Open a film where it was left, from the start page."""
    item = viewer.site.database.item_id(name, "movies")
    for event, position in (("start", 0), ("progress", seconds * 1000)):
        assert viewer.bridge("playback", {"media_item_id": item, "event": event, "position_ms": position})["status"] == 200
    viewer.page.goto(viewer.site.url + "/")
    viewer.page.get_by_role("button", name="Wznów").first.click()
    viewer.wait_for_picture()
    viewer.page.wait_for_timeout(1200)


def test_a_film_starts_and_a_jump_lands_where_it_was_asked(household: Viewer) -> None:
    household.open_film(LONG)
    household.assert_in_step()
    household.seek(97)
    household.assert_in_step()
    household.seek(33)
    household.assert_in_step()


def test_a_film_left_in_the_middle_goes_on_in_step(household: Viewer) -> None:
    resume(household, LONG, 37)
    assert 25 < household.clock() < 45
    household.assert_in_step()
    household.page.get_by_role("combobox", name="Napisy").select_option(index=1)
    household.wait(lambda: household.caption() >= 0, "napisy się nie pokazały")
    household.assert_in_step(captions=True)


def test_an_old_film_that_is_encoded_anew_stays_in_step_after_a_jump(household: Viewer) -> None:
    resume(household, OLD, 37)
    assert 36 < household.clock() < 45, "a picture encoded anew starts at the very second"
    household.assert_in_step()
    household.seek(12)
    household.assert_in_step()


def place(viewer: Viewer, name: str) -> float:
    """The second the account's place in the film is stored at."""
    return float(viewer.site.database.value(
        "SELECT last_position_ms FROM playback_stats WHERE media_item_id = %s", (viewer.site.database.item_id(name, "movies"),)
    ) or 0) / 1000


def note(viewer: Viewer) -> str:
    found = viewer.page.locator(".viewer__note")
    return found.first.inner_text() if found.count() else ""


def test_a_film_pressed_in_the_library_goes_on_where_it_was_left(household: Viewer) -> None:
    item = household.site.database.item_id(LONG, "movies")
    household.bridge("playback", {"media_item_id": item, "event": "progress", "position_ms": 77_000})
    household.page.goto(household.site.url + "/movies/")
    household.page.get_by_role("button", name="Odtwórz Zgodny").first.click()
    household.wait_for_picture()
    household.page.wait_for_timeout(1200)
    assert 65 < household.clock() < 85
    assert "Wznowiono od 1:17" in note(household)
    household.assert_in_step()

    household.page.get_by_role("button", name="Od początku").click()
    household.wait(lambda: household.clock() < 20, "film nie zaczął od początku")
    household.wait_for_picture()
    household.page.wait_for_timeout(2500)
    household.page.keyboard.press("Escape")
    household.page.wait_for_timeout(800)
    assert 70 < place(household, LONG) < 85, "a look at the beginning is no reason to lose the place"
    line = household.page.locator(f'[data-place-of="item:{item}"]').first
    assert "hidden" not in (line.get_attribute("class") or "")


def test_a_step_back_and_a_closed_page_are_remembered(household: Viewer) -> None:
    household.open_film(LONG)
    household.seek(97)
    household.wait(lambda: 85 < place(household, LONG) < 105, "miejsce po skoku nie zostało zapisane")
    household.seek(33)
    household.wait(lambda: 25 < place(household, LONG) < 45, "cofnięcie nie zostało zapisane")
    household.hurry()
    household.page.wait_for_timeout(2500)
    left = household.clock()
    household.page.goto("about:blank")
    household.wait_until(lambda: abs(place(household, LONG) - left) < 7, "zamknięta strona nie zapisała miejsca")


def test_a_film_seen_to_the_end_can_be_seen_again(household: Viewer) -> None:
    household.open_film(OLD)
    household.hurry(8)
    household.wait(lambda: household.state()["video"]["ended"], "film się nie skończył", 40)
    household.hurry(1)
    household.page.wait_for_timeout(700)
    assert place(household, OLD) == 0
    household.page.get_by_role("button", name="Zamknij", exact=True).last.click()
    household.page.locator(".viewer-controls").get_by_role("button", name="Obejrzyj jeszcze raz").click()
    household.wait(lambda: 1 < household.clock() < 15, "film nie ruszył drugi raz")
    household.assert_in_step()


def test_a_film_that_keeps_breaking_in_one_place_says_so_and_waits_for_a_person(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(1500)
    for _ in range(3):
        household.wait(lambda: household.site.kill_encoder() > 0, "nie ma czego zepsuć", 60)
        household.hurry(8)
        asked = len(household.site.streams())
        household.wait(lambda: len(household.site.streams()) > asked or "urwał się" in note(household), "nic się nie stało", 60)
    household.wait(lambda: "Film urwał się w tym miejscu" in note(household), "nie ma komunikatu", 60)
    asked = len(household.site.streams())
    household.page.wait_for_timeout(5000)
    assert len(household.site.streams()) == asked, "FFmpeg is started over and over"
    assert household.page.locator(".viewer__up-next").count() == 0
    stopped = household.clock()
    household.page.get_by_role("button", name="Spróbuj ponownie").click()
    household.wait(lambda: household.clock() > stopped + 3 and not note(household), "film nie ruszył po naciśnięciu")
    household.assert_in_step()


def test_a_long_break_in_the_network_is_named_and_ends_by_itself(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(1500)
    household.site.unreachable = True
    household.site.cut()
    household.seek_blindly(130)
    household.wait(lambda: "Brak połączenia z serwerem" in note(household), "nie ma słowa o braku połączenia")
    household.page.wait_for_timeout(4000)
    household.site.unreachable = False
    household.wait(lambda: household.clock() > 131 and not note(household), "film nie wrócił sam", 40)
    household.assert_in_step()


def test_another_sound_track_is_heard(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(1000)
    assert household.tone() == "pol"
    household.page.get_by_role("combobox", name="Ścieżka dźwiękowa").select_option(index=1)
    household.wait(lambda: household.tone() == "eng", "po zmianie ścieżki słychać dalej poprzednią", 12)
    household.assert_in_step()


def test_after_a_connection_lost_in_a_pause_one_press_is_enough(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(2500)
    household.page.locator(".viewer-controls").get_by_role("button", name="Pauza").click()
    before = household.clock()
    assert household.site.cut() > 0
    household.page.wait_for_timeout(1500)
    household.page.locator(".viewer-controls").get_by_role("button", name="Odtwórz", exact=True).click()
    household.hurry()
    household.wait(lambda: household.clock() > before + 80, "film nie gra dalej po jednym naciśnięciu", 60)
    household.assert_in_step()
    assert all("video_profile=native_copy" in query for _method, _path, query, _status in household.site.streams())


def test_a_short_break_in_the_network_does_not_stop_the_film(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(4000)
    household.site.unreachable = True
    household.site.cut()
    start = household.clock()
    household.page.wait_for_timeout(8000)
    assert household.clock() > start + 6, f"film stanął mimo zapasu: {household.state()}"
    household.site.unreachable = False
    household.hurry()
    household.wait(lambda: household.clock() > start + 90, "film nie wrócił po przerwie", 60)
    assert household.page.evaluate("() => document.querySelector('video.viewer__video').playbackRate") == 4, "nowy strumień zmienił szybkość"
    household.assert_in_step()


def test_an_episode_ends_and_the_next_one_is_offered(household: Viewer) -> None:
    household.open_film("Serial/Serial.S01E01.mkv")
    household.hurry(8)
    household.wait(lambda: household.page.locator(".viewer__up-next").count() > 0, "nie ma „Co dalej” po końcu odcinka", 40)
    assert household.page.locator(".viewer__up-next-card.is-primary").inner_text().find("S01E02") >= 0


def test_a_dead_encoder_is_not_the_end_of_the_film(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(2000)
    assert household.site.kill_encoder() > 0
    start = household.clock()
    household.hurry()
    household.wait(lambda: household.clock() > start + 120, "film nie wrócił po awarii kodera", 80)
    assert household.page.locator(".viewer__up-next").count() == 0
    household.assert_in_step()


def test_a_ticket_past_its_time_is_renewed_without_a_word(household: Viewer) -> None:
    household.open_film(PLAIN)
    household.page.wait_for_timeout(1500)
    household.site.expire_tickets()
    household.site.cut()
    household.page.evaluate("() => { document.querySelector('video.viewer__video').currentTime = 120; }")
    household.wait(lambda: household.clock() > 122, "film nie ruszył z nowym biletem", 20)
    household.assert_in_step()
    assert note(household) == ""


def test_drawn_subtitles_outlive_their_ticket(household: Viewer) -> None:
    household.open_film(DRAWN)
    household.page.get_by_role("combobox", name="Napisy").select_option(index=1)
    household.wait(lambda: household.drawn_caption() >= 0, "napisy obrazkowe się nie pokazały", 60)
    household.site.expire_tickets()
    # Past the pictures fetched ahead with the old ticket.
    later = household.clock() + 12
    household.hurry(2)
    household.wait(lambda: household.clock() > later and household.drawn_caption() >= 0, "napisy zniknęły", 30)
    named, shown = household.drawn_caption(), household.picture()
    assert named < 0 or abs((named - shown + 30) % 60 - 30) <= 2, f"napis z sekundy {named}, na obrazie {shown:.0f}"
    assert "napisów" not in household.state()["status"]


def test_a_file_this_browser_cannot_play_plays_anyway(household: Viewer) -> None:
    household.open_film(WINDOWS)
    household.assert_in_step()
    resume(household, FOREIGN, 37)
    household.wait(lambda: household.page.locator(".viewer-controls").count() == 1 and household.picture() >= 0, "film nie przeszedł na tryb zgodny")
    assert 36 < household.clock() < 45
    household.assert_in_step()


def test_without_the_right_to_compatibility_mode_the_player_says_what_is_left(films: None, site: Site, viewer: Viewer) -> None:
    site.catalogue()
    rights = {"can_access_movies": 1, "can_stream_compat": 0}
    site.database.user("ogladajacy", group=site.database.group("ogladajacy", can_download_file=1, **rights))
    site.database.user("patrzacy", group=site.database.group("patrzacy", **rights))
    for account, told in (("ogladajacy", "Tej przeglądarce brakuje dekodera tego filmu. Możesz go pobrać."),
                          ("patrzacy", "Tej przeglądarce brakuje dekodera tego filmu.")):
        viewer.page.context.clear_cookies()
        viewer.sign_in(account)
        viewer.page.goto(f"{site.url}/movies/?play={site.database.item_id(FOREIGN, 'movies')}")
        viewer.wait_until(lambda: note(viewer).strip() == told, f"brak komunikatu, jest „{note(viewer)}”", 20)


def test_subtitles_chosen_after_the_ticket_ran_out_still_come(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(1500)
    household.site.expire_tickets()
    household.page.get_by_role("combobox", name="Napisy").select_option(index=1)
    household.wait(lambda: household.caption() >= 0, "napisy się nie pokazały")
    household.assert_in_step(captions=True)
