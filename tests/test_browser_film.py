"""A film in a real browser: what the clock says, what the picture shows, what is heard and written."""
from __future__ import annotations

import time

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
    make_film(movies / "Serial" / "Serial.S01E01.mkv", seconds=150, megabits=8)
    make_film(movies / "Serial" / "Serial.S01E02.mkv", seconds=20, megabits=2, keyframe_every=2)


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

    # A server further away than this one: the film goes on for a while after the press.
    household.page.route("**/*action=stereo*", lambda route: (time.sleep(1), route.continue_()))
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
    # At its own speed again: on a busy machine the page takes a moment to close, and the film runs on.
    household.hurry(1)
    left, since = household.clock(), time.monotonic()
    household.page.goto("about:blank")
    ran_on = time.monotonic() - since
    household.wait_until(lambda: -7 < place(household, LONG) - left < 7 + ran_on, "zamknięta strona nie zapisała miejsca")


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
        household.hurry(1)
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


@pytest.mark.parametrize("ahead", ["60", "0"])
def test_a_silent_break_does_not_end_a_film_in_compatibility_mode(household: Viewer, ahead: str) -> None:
    household.site.database.setting("video_buffer_seconds", ahead)
    household.open_film(LONG)
    household.page.wait_for_timeout(4000)
    start = household.clock()
    household.site.hush()
    household.page.wait_for_timeout(6000)
    household.site.silent = False
    household.hurry()
    household.wait(lambda: household.clock() > start + 100, "film nie wrócił po cichej przerwie", 100)
    household.assert_in_step()


def test_a_long_silent_break_is_named_and_ends_by_itself(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(1500)
    household.site.hush()
    household.seek_blindly(130)
    household.wait(lambda: "Brak połączenia z serwerem" in note(household), "nie ma słowa o braku połączenia", 30)
    household.site.silent = False
    household.wait(lambda: household.clock() > 131 and not note(household), "film nie wrócił sam", 60)
    household.assert_in_step()


def test_a_film_played_as_it_is_outlives_a_silent_break(household: Viewer) -> None:
    household.open_film(PLAIN)
    household.page.wait_for_timeout(3000)
    start = household.clock()
    household.site.hush()
    household.page.wait_for_timeout(5000)
    household.site.silent = False
    household.hurry()
    household.wait(lambda: household.clock() > start + 90, "film nie wrócił po cichej przerwie", 60)
    household.assert_in_step()
    assert not any("/v1/stereo/" in path for _method, path, _query, _status in household.site.requests), "film był przerabiany"


def test_an_episode_ends_and_the_next_one_is_offered(household: Viewer) -> None:
    household.open_film("Serial/Serial.S01E01.mkv")
    household.hurry(8)
    household.wait(lambda: household.page.locator(".viewer__up-next").count() > 0, "nie ma „Co dalej” po końcu odcinka", 40)
    assert household.page.locator(".viewer__up-next-card.is-primary").inner_text().find("S01E02") >= 0


def test_a_series_goes_on_with_the_sound_and_the_subtitles_chosen_once(household: Viewer) -> None:
    household.open_film("Serial/Serial.S01E01.mkv")
    household.page.get_by_role("combobox", name="Napisy").select_option(index=1)
    household.page.get_by_role("combobox", name="Ścieżka dźwiękowa").select_option(index=1)
    household.wait(lambda: household.tone() == "eng" and household.caption() >= 0, "wybrane ścieżki nie zadziałały")
    before = len(household.site.streams())
    # Another device of the same account would open it just so.
    household.open_film("Serial/Serial.S01E02.mkv")
    household.wait(lambda: household.tone() == "eng" and household.caption() >= 0, "następny odcinek zaczął od nowa")
    assert [query for _method, _path, query, _status in household.site.streams()[before:] if "audio_track=0" in query] == [], "film ruszył dwa razy"
    household.assert_in_step(captions=True)


def test_subtitles_made_for_another_release_are_moved_and_stay_moved(household: Viewer) -> None:
    def lag() -> float:
        """How many seconds the line on screen is behind the picture."""
        said, shown = household.caption(), household.picture()
        return (shown - said + 30) % 60 - 30 if said >= 0 and shown >= 0 else 99

    page = household.page
    household.open_film(LONG)
    page.get_by_role("combobox", name="Napisy").select_option(index=1)
    household.wait(lambda: abs(lag()) <= 1.2, "napisy się nie pokazały")
    for _ in range(6):
        page.get_by_role("button", name="Napisy później o pół sekundy").click()
    assert page.get_by_role("button", name="+3,0 s").count() == 1
    household.wait(lambda: 1.8 <= lag() <= 4.2, "napisy nie przyszły później")
    page.wait_for_timeout(1200)

    page.reload()
    household.open_film(LONG)
    household.wait(lambda: 1.8 <= lag() <= 4.2, "przesunięcie nie zostało zapamiętane")
    page.get_by_role("button", name="+3,0 s").click()
    household.wait(lambda: abs(lag()) <= 1.2, "napisy nie wróciły do czasu z pliku")


def test_a_film_played_as_it_is_shows_the_file_that_lies_beside_it(household: Viewer) -> None:
    """Nothing said that the subtitles were there: one had to know that compatibility mode has them, and the computer converted a film that needed none of it."""
    beside = household.site.media / "movies" / f"{PLAIN.rpartition('.')[0]}.pl.srt"
    beside.write_text("".join(f"{second + 1}\n00:{second // 60:02}:{second % 60:02},000 --> 00:{second // 60:02}:{second % 60:02},950\nsekunda {second % 60}\n\n" for second in range(170)), encoding="utf-8")
    try:
        page = household.page
        tracks = "() => Array.from(document.querySelector('video.viewer__video').textTracks, (track) => [track.label, track.mode])"
        household.open_film(PLAIN)
        assert page.locator("video.viewer__video[controls]").count() == 1
        household.wait(lambda: len(page.evaluate(tracks)) == 1, "przeglądarka nie dostała napisów")
        assert page.evaluate(tracks)[0][0].startswith("Polski") and page.evaluate(tracks)[0][1] != "showing"
        page.get_by_text("Napisy z pliku obok filmu włączysz w menu odtwarzacza.").wait_for()
        # What a press in the player's own menu does.
        page.evaluate("() => { document.querySelector('video.viewer__video').textTracks[0].mode = 'showing'; }")
        household.wait(lambda: household.caption() >= 0, "napisy się nie pokazały")
        household.assert_in_step(captions=True)
        page.wait_for_timeout(600)
        household.open_film(PLAIN)
        household.wait(lambda: household.caption() >= 0, "wybór nie został zapamiętany")
        assert not any("/v1/stereo/" in path for _method, path, _query, _status in household.site.requests), "film był przerabiany"
    finally:
        beside.unlink()


def test_a_dead_encoder_is_not_the_end_of_the_film(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(2000)
    assert household.site.kill_encoder() > 0
    start = household.clock()
    household.hurry()
    household.wait(lambda: household.clock() > start + 120, "film nie wrócił po awarii kodera", 80)
    assert household.page.locator(".viewer__up-next").count() == 0
    household.hurry(1)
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


FULL = "Boolean(document.fullscreenElement)"
MUSIC = "document.documentElement.classList.contains('is-audio-playing')"


@pytest.mark.parametrize("name", [LONG, PLAIN])
def test_a_film_in_full_screen_answers_the_keyboard(household: Viewer, name: str) -> None:
    page = household.page

    def video(what: str):
        return page.evaluate(f"document.querySelector('video.viewer__video').{what}")

    household.open_film(name)
    if name == LONG:
        page.get_by_role("button", name="Pełny ekran").click()
    else:
        page.keyboard.press("f")
    household.wait(lambda: page.evaluate(FULL), "nie ma pełnego ekranu")
    page.wait_for_timeout(500)
    page.keyboard.press("Space")
    household.wait(lambda: video("paused"), "spacja nie wstrzymała filmu")
    page.keyboard.press("k")
    household.wait(lambda: not video("paused"), "K nie wznowiło filmu")
    start = household.clock()
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    household.wait(lambda: start + 18 < household.clock() < start + 30, "strzałki nie przewinęły o 20 sekund")
    before = video("volume")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("m")
    household.wait(lambda: video("muted") and before - 0.06 < video("volume") < before - 0.04, "głośność albo wyciszenie nie działa")
    page.keyboard.press("f")
    household.wait(lambda: not page.evaluate(FULL), "F nie zamknęło pełnego ekranu")


@pytest.mark.parametrize("name", [LONG, PLAIN])
def test_a_cursor_that_rests_over_a_film_is_out_of_the_way(household: Viewer, name: str) -> None:
    page = household.page

    def cursor(x: float, y: float) -> str:
        return page.evaluate("([x, y]) => getComputedStyle(document.elementFromPoint(x, y)).cursor", [x, y])

    household.open_film(name)
    box = page.locator("video.viewer__video").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 3
    page.mouse.move(x - 40, y)
    page.mouse.move(x, y)
    page.wait_for_timeout(1500)
    assert cursor(x, y) != "none"
    household.wait(lambda: cursor(x, y) == "none", "kursor nie znika w oknie", 4)
    page.mouse.move(x + 5, y)
    assert cursor(x + 5, y) != "none"
    page.keyboard.press("f")
    household.wait(lambda: page.evaluate(FULL), "nie ma pełnego ekranu")
    page.mouse.move(600, 300)
    page.mouse.move(610, 300)
    assert cursor(610, 300) != "none"
    household.wait(lambda: cursor(610, 300) == "none", "kursor nie znika na pełnym ekranie", 5)
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(300)
    assert cursor(610, 300) == "none", "klawisz pokazał kursor"
    page.mouse.move(700, 400)
    assert cursor(700, 400) != "none"


def test_headphones_reach_the_film_and_after_it_the_music(_songs_session: None, household: Viewer) -> None:
    page = household.page
    page.context.add_init_script("""
      window.keys = {};
      const set = navigator.mediaSession.setActionHandler.bind(navigator.mediaSession);
      navigator.mediaSession.setActionHandler = (action, handler) => { window.keys[action] = handler; set(action, handler); };
    """)
    page.goto(f"{household.site.url}/music/?directory={household.site.database.directory_id('Album', 'music')}")
    page.locator(".media-card__open").first.click()
    household.wait(lambda: page.evaluate(MUSIC), "muzyka nie ruszyła")
    page.evaluate("keys.pause()")
    household.wait(lambda: not page.evaluate(MUSIC), "muzyka nie stanęła")
    household.open_film(LONG)
    named = "navigator.mediaSession.metadata.title"
    assert page.evaluate(named) == "Zgodny"
    page.evaluate("keys.pause()")
    household.wait(lambda: household.state()["video"]["paused"], "pauza ze słuchawek nie zatrzymała filmu")
    page.evaluate("keys.play()")
    household.wait(lambda: not household.state()["video"]["paused"], "film nie ruszył ze słuchawek")
    start = household.clock()
    page.evaluate("keys.seekforward({})")
    household.wait(lambda: household.clock() > start + 9, "słuchawki nie przewinęły filmu")
    assert not page.evaluate(MUSIC)
    page.keyboard.press("Escape")
    household.wait(lambda: page.evaluate(named) == "Utwór 8", "system dalej pokazuje film")
    page.evaluate("keys.play()")
    household.wait(lambda: page.evaluate(MUSIC), "muzyka nie wróciła do słuchawek")


def test_subtitles_are_chosen_without_leaving_full_screen(household: Viewer) -> None:
    page = household.page
    household.open_film(LONG)
    page.get_by_role("button", name="Pełny ekran").click()
    household.wait(lambda: page.evaluate(FULL), "nie ma pełnego ekranu")
    page.mouse.move(600, 300)
    page.get_by_role("button", name="Napisy i dźwięk").click()
    page.get_by_role("combobox", name="Napisy").select_option(index=1)
    household.wait(lambda: household.caption() >= 0, "napisy się nie pokazały")
    assert page.evaluate(FULL)
    assert page.evaluate("document.querySelector('.viewer__video-frame').getBoundingClientRect().width === screen.width || innerWidth - document.querySelector('.viewer__video-frame').getBoundingClientRect().width < 1")
    household.assert_in_step(captions=True)


def test_n_is_the_next_episode_and_back_closes_the_film_over_the_same_folder(household: Viewer) -> None:
    page = household.page
    page.goto(f"{household.site.url}/movies/")
    page.locator(".media-card", has_text="Serial").first.locator(".media-card__open").click()
    household.wait(lambda: page.locator(".media-card--film").count() == 2, "folder się nie otworzył")
    folder = page.url
    page.locator(".media-card--film .media-card__open").first.click()
    household.wait_for_picture()
    page.keyboard.press("n")
    household.wait(lambda: "S01E02" in page.locator(".viewer h2").first.inner_text(), "N nie włączyło następnego odcinka")
    household.wait_for_picture()
    page.keyboard.press("n")
    page.locator(".toast", has_text="Nie ma następnego odcinka.").wait_for()
    page.go_back()
    household.wait(lambda: not page.locator(".viewer").first.is_visible(), "Wstecz nie zamknęło filmu")
    assert page.url == folder and page.locator(".media-card--film").count() == 2
    page.wait_for_timeout(300)
    page.go_back()
    household.wait(lambda: page.url == f"{household.site.url}/movies/", "drugie Wstecz nie wyszło z folderu")


@pytest.mark.parametrize("viewer", [{"viewport": {"width": width, "height": height}} for width, height in ((2560, 1300), (1500, 900), (1366, 768), (390, 844))], indirect=True)
def test_the_controls_are_always_on_the_screen(household: Viewer) -> None:
    household.open_film(LONG)
    box = household.page.locator(".viewer-controls__primary").bounding_box()
    size = household.page.viewport_size
    assert box["x"] >= 0 and box["x"] + box["width"] <= size["width"] and box["y"] + box["height"] <= size["height"]
    if size["width"] == 2560:
        assert household.page.locator(".viewer__video-frame").bounding_box()["width"] > 1700


def test_the_loudness_set_in_the_browsers_own_player_is_kept(household: Viewer) -> None:
    page = household.page
    household.open_film(PLAIN)
    page.evaluate("document.querySelector('video.viewer__video').volume = 0.3")
    page.wait_for_timeout(300)
    household.open_film(LONG)
    assert page.evaluate("document.querySelector('video.viewer__video').volume") == 0.3
