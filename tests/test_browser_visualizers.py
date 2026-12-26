"""How the visualizers flash, measured on the page's own picture (flash_meter.js), and who is asked about it.

Run by hand before a release that touches a visualizer (see browser_harness.py). To measure presets of
a pack of one's own, name them, commas between: ``MEDIA_SERVER_TEST_FLASHES=milkdrop:pack/preset,avs:...``.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Iterator

import pytest
from browser_harness import Site, Viewer

METER = Path(__file__).with_name("flash_meter.js")
SECONDS = 6
# WCAG 2.3.1: more than three flashes in a second over a quarter of the picture can bring on a seizure.
LARGEST_SHARE = 0.25


@pytest.fixture(scope="module")
def drawing(_browser_session: Any) -> Iterator[Any]:
    """A browser that draws without a graphics card: the same picture on every machine."""
    browser = _browser_session.browser_type.launch(
        channel=os.environ.get("MEDIA_SERVER_TEST_BROWSER", "chrome"),
        args=["--autoplay-policy=no-user-gesture-required", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    yield browser
    browser.close()


class Listener(Viewer):
    """Somebody with music on and the visualizer panel at hand."""

    def play(self) -> None:
        self.page.goto(f"{self.site.url}/music/")
        self.page.locator(".media-card__play").first.click()
        self.page.locator(".audio-dock__visualizer").click()

    def showing(self) -> bool:
        return self.page.locator(".visualizer-panel > .visualizer-panel__canvas--webgl").count() > 0

    def flashes(self, preset: str, signal: str, *, calm: bool) -> dict[str, float]:
        """What `visualizer:preset` flashes while that signal plays."""
        visualizer, _, name = preset.partition(":")
        self.page.evaluate("(entries) => { for (const [key, value] of Object.entries(entries)) localStorage.setItem(key, value); }", {
            "media-visualizer-flashes": "1", "media-visualizer-calm": "1" if calm else "0",
            "media-visualizer-mode": visualizer, f"media-visualizer-preset:{visualizer}": name,
        })
        self.play()
        self.page.evaluate("() => flashMeter.cover()")
        self.wait(self.showing, f"{visualizer} się nie wczytał", 40)
        self.page.evaluate("([signal, seconds]) => flashMeter.hold(signal, seconds)", [signal, SECONDS + 8])
        for _ in range(20):
            self.page.evaluate("() => flashMeter.run(0.1, true)")
            self.page.wait_for_timeout(200)
        found = self.page.evaluate("(seconds) => flashMeter.run(seconds)", SECONDS)
        assert found["light"] > 0.001, f"{preset}: ciemny obraz"
        return found


@pytest.fixture
def listener(site: Site, drawing: Any) -> Iterator[Listener]:
    track = site.media / "music" / "Ton.mp3"
    if not track.is_file():
        subprocess.run([site.ffmpeg, "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i", "sine=frequency=440:duration=120", str(track)], check=True)
    site.catalogue()
    site.database.user("melomanka")
    context = drawing.new_context(viewport={"width": 1366, "height": 800}, device_scale_factor=0.5, locale="pl-PL")
    context.add_init_script(path=str(METER))
    someone = Listener(context.new_page(), site)
    someone.sign_in("melomanka")
    yield someone
    context.close()


@pytest.mark.parametrize("signal", ["house", "gate"])
@pytest.mark.parametrize("preset", [
    "voltviz:glitchbackgroundsendspin", "voltviz:psychedelicskull", "voltviz:cosmicparticles", "soundforms:mesh-bokeh",
])
def test_what_flashed_by_mistake_is_calm_for_everybody(listener: Listener, preset: str, signal: str) -> None:
    found = listener.flashes(preset, signal, calm=False)
    assert found["share"] < LARGEST_SHARE and found["whole"] <= 3, found
    if "glitchbackground" in preset:
        assert found["light"] > 0.3, f"to nie ta jasna okładka, na której błyskało najmocniej: {found}"


@pytest.mark.parametrize("preset", [
    "voltviz:glitchdatabend", "retro:avm-ring-5x4", "retro:avm-auto-5x8", "retro:vsg-bars",
    *filter(None, os.environ.get("MEDIA_SERVER_TEST_FLASHES", "").split(",")),
])
def test_no_flash_gets_through_the_calm_mode(listener: Listener, preset: str) -> None:
    found = listener.flashes(preset, "house", calm=True)
    assert found["share"] == 0 and found["whole"] <= 1, found


def test_nothing_is_drawn_before_the_listener_has_read_that_some_visualizers_flash(listener: Listener) -> None:
    listener.play()
    question = listener.page.get_by_text("padaczką światłoczułą")
    question.wait_for()
    listener.page.wait_for_timeout(3000)
    assert not listener.showing()
    listener.page.get_by_role("button", name="Tak jak są").click()
    listener.wait(listener.showing, "wizualizacja nie ruszyła")
    assert question.count() == 0
    listener.play()
    listener.wait(listener.showing, "wizualizacja nie ruszyła za drugim razem")
    assert question.count() == 0


def test_a_change_of_the_system_setting_calms_the_picture_without_a_reload(listener: Listener) -> None:
    page = listener.page
    page.evaluate("() => { localStorage.setItem('media-visualizer-flashes', '1'); localStorage.setItem('media-visualizer-mode', 'geiss'); }")
    listener.play()
    listener.wait(listener.showing, "wizualizacja nie ruszyła")
    calm, switch = page.locator(".calm-picture"), page.locator(".visualizer-panel__calm")
    assert (calm.count(), switch.get_attribute("aria-pressed")) == (0, "false")
    page.emulate_media(reduced_motion="reduce")
    listener.wait(lambda: calm.count() == 1, "obraz się nie uspokoił")
    listener.wait(lambda: switch.get_attribute("aria-pressed") == "true", "przełącznik nie mówi, że obraz jest spokojny")
    page.locator(".visualizer-panel").hover()
    switch.click()
    listener.wait(lambda: calm.count() == 0, "przełącznik nie działa")


def _show(listener: Listener, visualizer: str, preset: str = "") -> None:
    listener.page.evaluate("(entries) => { for (const [key, value] of Object.entries(entries)) localStorage.setItem(key, value); }", {
        "media-visualizer-flashes": "1", "media-visualizer-mode": visualizer, **({f"media-visualizer-preset:{visualizer}": preset} if preset else {}),
    })
    listener.play()
    listener.wait(listener.showing, f"{visualizer} się nie wczytał", 40)


def test_escape_goes_one_step_back_at_a_time(listener: Listener) -> None:
    """One Escape in the list of presets put the whole visualizer out, with what had been typed (M08-N12)."""
    page = listener.page
    _show(listener, "retro")
    trigger = page.get_by_role("combobox", name="Preset")
    trigger.focus()
    page.keyboard.press("Enter")
    search = page.locator(".list-picker__search:visible")
    search.wait_for()
    page.keyboard.type("vsg")
    assert search.input_value() == "vsg"
    page.keyboard.press("Escape")
    assert search.input_value() == "" and search.is_visible()
    page.keyboard.press("Escape")
    listener.wait(lambda: search.count() == 0, "lista się nie zamknęła")
    assert page.locator(".visualizer-panel[aria-hidden=false]").count() == 1
    assert trigger.evaluate("(button) => button === document.activeElement")
    page.keyboard.press("Escape")
    listener.wait(lambda: page.locator(".visualizer-panel[aria-hidden=false]").count() == 0, "panel się nie zamknął")


def test_a_preset_of_ones_own_is_removed_without_a_mouse(listener: Listener) -> None:
    """The first press asked "sure?" and took the button away from under the keyboard (M08-14)."""
    page = listener.page
    _show(listener, "geiss-classic")
    page.locator(".geiss-presets__toggle").click()
    for _ in range(2):
        page.locator(".geiss-presets__card button", has_text="Zapisz").first.click()
        page.wait_for_timeout(200)
    remove = page.locator("li .geiss-presets__remove:visible")
    assert remove.count() == 2
    remove.first.focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.getAttribute('aria-label')").startswith("Na pewno usunąć preset")
    page.keyboard.press("Enter")
    listener.wait(lambda: remove.count() == 1, "preset nie zniknął")
    assert remove.first.evaluate("(button) => button === document.activeElement")


def test_the_controls_over_the_icons_keep_the_keyboard(listener: Listener) -> None:
    page = listener.page
    _show(listener, "voltviz", "icons")
    eye = page.locator(".voltviz-overlay button").last
    eye.focus()
    page.keyboard.press("Enter")
    held = "(button) => button === document.activeElement"
    assert eye.evaluate(held) and eye.get_attribute("aria-expanded") == "true"
    shuffle = page.locator(".voltviz-overlay button", has_text="Losuj")
    shuffle.focus()
    page.keyboard.press("Enter")
    page.wait_for_timeout(1500)
    assert shuffle.evaluate(held)
