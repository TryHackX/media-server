from __future__ import annotations

import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from browser_harness import Site, Viewer, ffmpeg_binary

ENGINES = ["chrome", "firefox", "webkit"]
SECOND = 40_000
RESERVE = 180 * SECOND
MIX_SECONDS = 3600

HEAR = """(() => {
  const Real = window.Audio;
  const made = [];
  window.Audio = function () { const element = new Real(); made.push(element); return element; };
  localStorage.setItem("media-volume", "0");
  const heard = { silent: 0, last: -1, at: performance.now(), counts: false };
  window.playing = () => made.find((element) => !element.paused) ?? made.find((element) => element.getAttribute("src")) ?? made[0];
  window.waiting = () => made.find((element) => element !== window.playing());
  window.heard = heard;
  setInterval(() => {
    const now = performance.now(), place = window.playing()?.currentTime ?? 0;
    if (heard.counts && place === heard.last) heard.silent += now - heard.at;
    heard.last = place;
    heard.at = now;
  }, 100);
})()"""


class Evening(Viewer):
    def element(self) -> dict:
        return self.page.evaluate("() => { const each = playing(); return { time: each.currentTime, length: each.duration, paused: each.paused, seeking: each.seeking }; }")

    def second(self) -> float:
        return self.element()["time"]

    def title(self) -> str:
        return self.page.locator(".audio-dock__title").inner_text()

    def press(self) -> None:
        self.page.locator(".audio-dock .player-control--primary").click()

    def slide(self, fraction: float, let_go: bool = True) -> None:
        self.page.evaluate("""([fraction, letGo]) => {
          const bar = document.querySelector(".audio-dock__progress");
          bar.value = String(Math.round(fraction * 1000));
          bar.dispatchEvent(new Event("input", { bubbles: true }));
          if (letGo) bar.dispatchEvent(new Event("change", { bubbles: true }));
        }""", [fraction, let_go])

    def jump(self, second: float) -> None:
        self.page.evaluate("(second) => { playing().currentTime = second; }", second)

    def hears(self, place: float, within: float = 15) -> None:
        def sounds() -> bool:
            now = self.element()
            return not now["paused"] and place - 3 <= now["time"] <= place + 25 and self.moves()
        self.wait(sounds, f"nie słychać sekundy {place:.0f} ({self.element()})", within)

    def moves(self) -> bool:
        before = self.second()
        self.page.wait_for_timeout(250)
        return self.second() > before

    def taken(self, doing: Callable[[], None], rest: float) -> int:
        before = self.site.music_sent()
        doing()
        self.page.wait_for_timeout(rest * 1000)
        return self.site.music_sent() - before

    def tickets(self) -> set[str]:
        return {flow.path for flow in self.site.flows if "/v1/files/" in flow.path}

    def network(self, there: bool) -> None:
        if self.page.context.browser.browser_type.name != "webkit":
            self.page.context.set_offline(not there)
        self.site.unreachable = not there
        if not there:
            self.site.cut()


@pytest.fixture(scope="session")
def _long_session(_site_session: Site) -> Iterator[None]:
    folder = _site_session.media / "music" / "Miks"
    folder.mkdir(parents=True)
    album = _site_session.media / "music" / "Krążek"
    album.mkdir(parents=True)

    def sine(target: Path, title: str, seconds: int) -> None:
        subprocess.run([ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={seconds}",
                        "-ac", "2", "-b:a", "320k", "-metadata", f"title={title}", str(target)], check=True)

    part = _site_session.work / "part.mp3"
    sine(part, "", 300)
    parts = _site_session.work / "parts.txt"
    parts.write_text(f"file '{part.as_posix()}'\n" * (MIX_SECONDS // 300), encoding="utf-8")
    subprocess.run([ffmpeg_binary(), "-hide_banner", "-loglevel", "fatal", "-y", "-f", "concat", "-safe", "0", "-i", str(parts), "-c", "copy",
                    "-metadata", "title=Długi mix", str(folder / "mix.mp3")], check=True)
    for number in (1, 2, 3):
        sine(album / f"{number}.mp3", f"Piosenka {number}", 40)
    yield


@pytest.fixture
def evening(_long_session, site: Site, _engine_session) -> Iterator[Evening]:
    site.catalogue()
    site.database.user("sluchacz", group=site.database.group("sluchacze", can_access_music=1))
    context = _engine_session.new_context(viewport={"width": 1500, "height": 900}, locale="pl-PL")
    context.add_init_script(HEAR)
    page = context.new_page()
    faults: list[str] = []
    page.on("pageerror", lambda error: None if "due to access control checks" in str(error) else faults.append(str(error)))
    viewer = Evening(page, site)
    viewer.sign_in("sluchacz")
    yield viewer
    site.unreachable = False
    context.close()
    site.bury()
    site.settle()
    assert faults == [], "błędy na stronie"


def _open(evening: Evening, folder: str, title: str) -> None:
    page = evening.page
    page.wait_for_load_state("load")
    page.goto(f"{evening.site.url}/music/?directory={evening.site.database.directory_id(folder, 'music')}")
    page.wait_for_selector(".media-card")
    page.locator(".media-card", has_text=title).first.locator(".media-card__open").click()
    evening.hears(0)


@pytest.mark.parametrize("_engine_session", ENGINES, indirect=True)
def test_a_long_mix_takes_one_reserve_ahead_wherever_it_plays(evening: Evening) -> None:
    site = evening.site
    _open(evening, "Miks", "Długi mix")
    evening.page.wait_for_timeout(12_000)
    began = site.music_sent()
    assert 60 * SECOND < began < RESERVE + 25 * SECOND + 1_500_000

    evening.press()
    assert evening.taken(lambda: None, 5) < 30 * SECOND
    assert evening.taken(lambda: evening.slide(0.5), 15) < RESERVE + 90 * SECOND
    evening.press()
    evening.hears(MIX_SECONDS / 2)
    evening.page.wait_for_timeout(12_000)
    place = evening.second()
    inside = evening.taken(lambda: evening.jump(place - 8), 4) + evening.taken(lambda: evening.jump(place + 8), 4)
    assert inside < 45 * SECOND
    evening.hears(place + 8)

    def hurry() -> None:
        for step in range(10):
            evening.slide(0.05 + step * 0.09)
            evening.page.wait_for_timeout(200)

    before = len(site.flows)
    assert evening.taken(hurry, 0) < RESERVE
    evening.hears(0.86 * MIX_SECONDS)
    assert len(site.flows) - before <= 6

    def drag() -> None:
        for step in range(40):
            evening.slide(0.2 + step * 0.01, let_go=False)
            evening.page.wait_for_timeout(30)
        evening.slide(0.6)

    before = len(site.flows)
    drag()
    evening.hears(0.6 * MIX_SECONDS)
    assert len(site.flows) - before <= 4


@pytest.mark.parametrize("_engine_session", ENGINES, indirect=True)
def test_a_jump_without_a_network_goes_on_from_there_when_it_is_back(evening: Evening) -> None:
    _open(evening, "Miks", "Długi mix")
    evening.page.wait_for_timeout(3000)
    evening.network(there=False)
    evening.slide(0.4)
    evening.page.wait_for_timeout(8000)
    assert not evening.moves()
    evening.slide(0.7)
    evening.page.wait_for_timeout(4000)
    evening.network(there=True)
    evening.hears(0.7 * MIX_SECONDS, within=40)


@pytest.mark.parametrize("_engine_session", ENGINES, indirect=True)
def test_the_next_track_begins_while_the_network_is_gone(evening: Evening) -> None:
    site, page = evening.site, evening.page
    _open(evening, "Krążek", "Piosenka 1")
    page.locator(".audio-dock__shuffle").click()
    with page.expect_response(lambda answer: "action=queue" in answer.url):
        page.get_by_role("menuitemradio", name="Wyłączone").click()
    page.wait_for_timeout(500)
    ready = "() => Boolean(waiting()?.getAttribute('src')) && waiting().readyState >= 3"
    evening.wait(lambda: page.evaluate(ready), "początek następnego utworu nie czeka", 32)
    tickets = evening.tickets()
    assert len(tickets) == 2
    evening.slide(0.1)
    evening.hears(4)
    evening.slide(0.72)
    evening.hears(29)
    assert page.evaluate(ready) and evening.tickets() == tickets

    evening.wait(lambda: evening.second() >= 30, "utwór stoi")
    page.evaluate("() => { heard.counts = true; }")
    evening.network(there=False)
    gone = time.monotonic()
    evening.wait(lambda: evening.title() == "Piosenka 2", "następny utwór nie zaczął się bez sieci", 20)
    while time.monotonic() - gone < 38:
        page.wait_for_timeout(500)
    assert page.evaluate("heard.silent") < 1500
    assert 20 <= evening.second() <= 32
    evening.network(there=True)
    evening.wait(lambda: evening.title() == "Piosenka 3", "po powrocie sieci muzyka nie poszła dalej", 30)
    evening.hears(0)
    page.evaluate("() => { heard.counts = false; }")
    counted = "SELECT COUNT(*) FROM playback_stats ps JOIN media_items mi ON mi.id = ps.media_item_id WHERE mi.relative_path LIKE %s AND ps.play_count > 0"
    evening.wait(lambda: site.database.value(counted, ("%2.mp3",)) == 1, "drugi utwór nie został policzony")
    assert site.database.value(counted, ("%3.mp3",)) == 0


@pytest.mark.parametrize("_engine_session", ENGINES, indirect=True)
def test_a_connection_that_dies_without_a_word_is_replaced(evening: Evening) -> None:
    site, page = evening.site, evening.page
    site.reserve = 12
    _open(evening, "Miks", "Długi mix")
    evening.slide(0.1)
    evening.hears(0.1 * MIX_SECONDS, within=40)
    page.wait_for_timeout(6000)
    place = evening.second()
    page.evaluate("() => { heard.counts = true; }")
    site.hush()
    page.wait_for_timeout(4000)
    site.silent = False
    evening.hears(place + 18, within=35)
    assert page.evaluate("heard.silent") < (4000 if page.evaluate("playing().buffered.length") else 9000)
    page.evaluate("() => { heard.counts = false; }")

    site.hush()
    evening.wait(lambda: not evening.moves(), "muzyka gra bez sieci dłużej, niż ma z czego", 40)
    place = evening.second()
    evening.wait(lambda: "Brak sieci" in page.locator(".audio-dock").inner_text(), "nikt nie mówi, że sieci nie ma", 25)
    site.silent = False
    evening.hears(place, within=40)

    evening.press()
    site.hush()
    page.wait_for_timeout(1500)
    site.silent = False
    place = evening.second()
    evening.press()
    evening.hears(place + 18, within=45)


@pytest.mark.parametrize("_engine_session", ENGINES, indirect=True)
def test_a_pause_outlives_its_connection(evening: Evening) -> None:
    site, page = evening.site, evening.page
    site.reserve = 12
    _open(evening, "Miks", "Długi mix")
    evening.slide(0.1)
    evening.hears(0.1 * MIX_SECONDS, within=40)
    page.wait_for_timeout(3000)
    evening.press()
    for _time in range(4):
        page.wait_for_timeout(2000)
        site.cut()
    place = evening.second()
    page.evaluate("() => { heard.silent = 0; heard.counts = true; }")
    evening.press()
    evening.hears(place + 20, within=45)
    assert page.evaluate("heard.silent") < 9000
