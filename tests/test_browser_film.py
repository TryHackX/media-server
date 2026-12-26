"""A film in a real browser: what the clock says, what the picture shows, what is heard and written.

Run by hand before every release that touches the player (see browser_harness.py).
"""
from __future__ import annotations

import pytest
from browser_harness import Site, Viewer, make_film

LONG = "Zgodny.mkv"
OLD = "Stary.avi"
PLAIN = "Wprost.mp4"


@pytest.fixture(scope="module")
def films(_site_session: Site) -> None:
    movies = _site_session.media / "movies"
    # Heavier than what the player loads ahead and the service reads ahead taken together.
    make_film(movies / LONG, seconds=150, megabits=8)
    make_film(movies / OLD, seconds=60, codec="mpeg4", tones=["pol"], embedded_subtitles=False)
    make_film(movies / PLAIN, seconds=150, megabits=4, tones=["pol"], embedded_subtitles=False)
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


@pytest.mark.xfail(strict=True, reason="pakiet 2.1")
def test_a_film_left_in_the_middle_goes_on_in_step(household: Viewer) -> None:
    resume(household, LONG, 37)
    assert 25 < household.clock() < 45
    household.assert_in_step()
    household.page.get_by_role("combobox", name="Napisy").select_option(index=1)
    household.wait(lambda: household.caption() >= 0, "napisy się nie pokazały")
    household.assert_in_step(captions=True)


def test_an_old_film_that_is_encoded_anew_stays_in_step_after_a_jump(household: Viewer) -> None:
    household.open_film(OLD)
    household.seek(37)
    household.assert_in_step()


@pytest.mark.xfail(strict=True, reason="pakiet 2.1")
def test_another_sound_track_is_heard(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(1000)
    assert household.tone() == "pol"
    household.page.get_by_role("combobox", name="Ścieżka dźwiękowa").select_option(index=1)
    household.wait(lambda: household.tone() == "eng", "po zmianie ścieżki słychać dalej poprzednią", 12)
    household.assert_in_step()


@pytest.mark.xfail(strict=True, reason="pakiet 2.1")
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


@pytest.mark.xfail(strict=True, reason="pakiet 2.1")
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
    household.assert_in_step()


@pytest.mark.xfail(strict=False, reason="pakiet 2.1, nie za każdym razem")
def test_an_episode_ends_and_the_next_one_is_offered(household: Viewer) -> None:
    household.open_film("Serial/Serial.S01E01.mkv")
    household.hurry(8)
    household.wait(lambda: household.page.locator(".viewer__up-next").count() > 0, "nie ma „Co dalej” po końcu odcinka", 40)
    assert household.page.locator(".viewer__up-next-card.is-primary").inner_text().find("S01E02") >= 0


@pytest.mark.xfail(strict=True, reason="pakiet 2.1")
def test_a_dead_encoder_is_not_the_end_of_the_film(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(2000)
    assert household.site.kill_encoder() > 0
    start = household.clock()
    household.hurry()
    household.wait(lambda: household.clock() > start + 120, "film nie wrócił po awarii kodera", 80)
    assert household.page.locator(".viewer__up-next").count() == 0
    household.assert_in_step()


@pytest.mark.xfail(strict=True, reason="pakiet 2.2")
def test_a_ticket_past_its_time_is_renewed_without_a_word(household: Viewer) -> None:
    household.open_film(PLAIN)
    household.page.wait_for_timeout(1500)
    household.site.expire_tickets()
    household.site.cut()
    household.page.evaluate("() => { document.querySelector('video.viewer__video').currentTime = 120; }")
    household.wait(lambda: household.clock() > 122, "film nie ruszył z nowym biletem", 20)
    household.assert_in_step()


@pytest.mark.xfail(strict=True, reason="pakiet 2.2")
def test_subtitles_chosen_after_the_ticket_ran_out_still_come(household: Viewer) -> None:
    household.open_film(LONG)
    household.page.wait_for_timeout(1500)
    household.site.expire_tickets()
    household.page.get_by_role("combobox", name="Napisy").select_option(index=1)
    household.wait(lambda: household.caption() >= 0, "napisy się nie pokazały")
    household.assert_in_step(captions=True)
