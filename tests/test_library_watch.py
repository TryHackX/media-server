"""New files find their way to the catalogue by themselves (library_watch.py)."""
from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from media_server import library_watch
from media_server.catalog import CatalogBusyError, Part, is_of_interest, never_scanned
from media_server.config import AppConfig
from media_server.jobs import Jobs
from media_server.library_watch import LibraryWatch, Waiting, differences, listed, read_settings


def _file(root: Path, path: str, content: bytes = b"x") -> Path:
    target = root.joinpath(*path.split("/"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return target


def test_a_file_is_due_once_it_was_left_alone_and_stopped_growing(tmp_path: Path) -> None:
    film = _file(tmp_path, "Film.mkv")
    waiting = Waiting(tmp_path, quiet=180)
    waiting.touch("Film.mkv", 0)
    waiting.touch("Film.mkv", 100)
    assert waiting.due(200) == []
    # Quiet for long enough, but looked at for the first time: whether it grows is not known yet.
    assert waiting.due(300) == []
    film.write_bytes(b"longer than before")
    assert waiting.due(320) == [] and waiting.due(340) == ["Film.mkv"]
    assert waiting.take(["Film.mkv"]) == Part(folders=frozenset({""})) and waiting.places == {}


def test_a_folder_waits_for_everything_that_is_being_copied_into_it(tmp_path: Path) -> None:
    _file(tmp_path, "Album/01.mp3")
    _file(tmp_path, "Album/02.mp3")
    _file(tmp_path, "Gotowe/01.mp3")
    waiting = Waiting(tmp_path, quiet=180)
    for path, when in (("Album", 0), ("Album/01.mp3", 10), ("Album/02.mp3", 170), ("Gotowe/01.mp3", 0)):
        waiting.touch(path, when)
    assert waiting.due(200) == [] and waiting.due(220) == ["Gotowe/01.mp3"]
    assert waiting.due(360) == ["Gotowe/01.mp3"]
    assert sorted(waiting.due(380)) == ["Album", "Album/01.mp3", "Album/02.mp3", "Gotowe/01.mp3"]


def test_a_file_somebody_still_writes_is_waited_for_but_not_for_ever(tmp_path: Path, monkeypatch) -> None:
    _file(tmp_path, "Film.mkv")
    waiting = Waiting(tmp_path, quiet=180)
    waiting.touch("Film.mkv", 0)

    def held(*_args, **_kwargs):
        raise PermissionError("used by another process")

    monkeypatch.setattr(Path, "open", held)
    assert waiting.due(1000) == [] and waiting.due(2000) == []
    assert waiting.due(library_watch._HELD_FOR_SECONDS + 1) == ["Film.mkv"]


def test_what_is_gone_may_have_been_a_file_or_a_folder(tmp_path: Path) -> None:
    (tmp_path / "Nowy").mkdir()
    waiting = Waiting(tmp_path, quiet=1)
    paths = ["Nowy", "Album/Stary", "luzem.mp3"]
    for path in paths:
        waiting.touch(path, 0)
    assert sorted(waiting.due(10)) == sorted(paths)
    assert waiting.take(paths) == Part(whole=frozenset({"Nowy", "Album/Stary", "luzem.mp3"}), folders=frozenset({"Album", ""}))
    many = [f"{number}/a.mp3" for number in range(300)]
    assert waiting.take(many) is None, "trzysta miejsc naraz to po prostu cała biblioteka"


@pytest.mark.parametrize(("path", "at_drive", "skipped"), [
    ("$RECYCLE.BIN/S-1/film.mkv", True, True), (".Trash-1000/files/film.mkv", False, True), ("Album/._01.mp3", False, True), ("Album/01.mp3", True, False),
])
def test_the_bin_and_the_notes_of_a_mac_are_no_news(path: str, at_drive: bool, skipped: bool) -> None:
    assert never_scanned(path, at_drive=at_drive) is skipped


def test_a_download_under_its_working_name_is_no_news() -> None:
    assert [is_of_interest(name) for name in ("Film.mkv", "Film.srt", "cover.jpg", "Film.mkv.!qB", "Film.mkv.part", "~tmp0001")] == [True, True, True, False, False, False]


def test_a_folder_on_another_computer_is_compared_with_what_it_held(tmp_path: Path) -> None:
    for path in ("Album/01.mp3", "Album/02.mp3", "Inny/01.mp3"):
        _file(tmp_path, path)
    before = listed(tmp_path, {})
    assert differences(before, listed(tmp_path, before)) == set()
    (tmp_path / "Album" / "02.mp3").unlink()
    _file(tmp_path, "Album/03.mp3")
    _file(tmp_path, "Inny/CD2/01.mp3")
    for number, folder in enumerate(("Album", "Inny")):
        os.utime(tmp_path / folder, (2_000_000_000 + number, 2_000_000_000 + number))
    now = listed(tmp_path, before)
    assert differences(before, now) == {"Album/02.mp3", "Album/03.mp3", "Inny/CD2"}
    assert now["Album"].files == {"01.mp3", "03.mp3"}


class _House:
    """A watch over one source, with everything it would have scanned."""

    def __init__(self, config: AppConfig, root: Path, monkeypatch: pytest.MonkeyPatch, *, answers: list[Exception] | None = None) -> None:
        self.root, self.scans, self.wanted, self.answers = root, [], True, answers or []
        monkeypatch.setattr(library_watch, "scan_catalog", self._scan)
        monkeypatch.setattr(library_watch, "known_places", lambda _config, _slug, paths: {path for path in paths if path.startswith("Znane")})
        self.watch = LibraryWatch(replace(config, roots={"music": root}), Jobs(), tick=0.05, poll=0.2, settings=lambda _config: (self.wanted, 0.2, {"music": "music"}))

    def _scan(self, **options) -> dict[str, int]:
        self.scans.append((options["root_slug"], options["part"]))
        if self.answers:
            raise self.answers.pop(0)
        return {"metadata_jobs": 0}

    def live(self, story: Callable[["_House"], object]) -> None:
        async def life() -> None:
            running = asyncio.create_task(self.watch.run())
            try:
                await self.until(lambda: "music" in self.watch.states)
                await asyncio.sleep(0.3)
                await story(self)
            finally:
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)
        asyncio.run(life())

    async def until(self, true: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 20
        while not true():
            assert time.monotonic() < deadline, f"nic się nie stało: {self.scans} {self.watch.states}"
            await asyncio.sleep(0.02)


def test_a_file_copied_into_the_library_is_scanned_by_itself(app_config: AppConfig, tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "music"
    _file(root, "Znane/01.mp3")
    (root / "Pobieranie").mkdir()
    house = _House(app_config, root, monkeypatch)

    async def story(house: _House) -> None:
        assert house.watch.states == {"music": "listening"}
        _file(root, "Album/01.mp3")
        _file(root, "Pobieranie/film.mkv.part")
        await house.until(lambda: house.scans)
        assert house.scans[0][0] == "music" and "Album" in house.scans[0][1].whole
        await asyncio.sleep(1)
        seen = len(house.scans)
        (root / "Pobieranie" / "film.mkv.part").unlink()
        await asyncio.sleep(1)
        assert len(house.scans) == seen, "plik, którego katalog nigdy nie znał, nie jest nowością"
        (root / "Znane" / "01.mp3").unlink()
        await house.until(lambda: len(house.scans) > seen)
        assert house.scans[-1][1] == Part(whole=frozenset({"Znane/01.mp3"}), folders=frozenset({"Znane"}))

    house.live(story)


def test_a_library_that_is_being_scanned_gets_its_turn_later(app_config: AppConfig, tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "music"
    root.mkdir()
    house = _House(app_config, root, monkeypatch, answers=[CatalogBusyError("Skan tej biblioteki już trwa", "music")])

    async def story(house: _House) -> None:
        _file(root, "01.mp3")
        await house.until(lambda: len(house.scans) == 2)
        assert house.scans[0] == house.scans[1] == ("music", Part(folders=frozenset({""})))

    house.live(story)


def test_switched_off_it_lets_go_of_the_disk(app_config: AppConfig, tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "music"
    root.mkdir()
    house = _House(app_config, root, monkeypatch)

    async def story(house: _House) -> None:
        house.wanted = False
        await house.until(lambda: house.watch.states == {})
        _file(root, "01.mp3")
        await asyncio.sleep(1)
        assert house.scans == []
        root.rename(tmp_path / "wypiety")

    house.live(story)


def test_a_source_on_another_computer_is_looked_at_from_time_to_time(app_config: AppConfig, tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "music"
    _file(root, "Album/01.mp3")
    monkeypatch.setattr(library_watch, "lies_elsewhere", lambda _root: True)
    house = _House(app_config, root, monkeypatch)

    async def story(house: _House) -> None:
        assert house.watch.states == {"music": "polling"}
        _file(root, "Album/02.mp3")
        os.utime(root / "Album", (2_000_000_000, 2_000_000_000))
        await house.until(lambda: house.scans)
        assert house.scans == [("music", Part(folders=frozenset({"Album"})))]

    house.live(story)


def test_a_new_track_is_in_the_catalogue_with_the_defaults_of_the_panel(app_config: AppConfig, bridge_db, bridge_library, monkeypatch) -> None:
    """From the settings in the database to the row of the new file, with nothing taken out."""
    bridge_library.scan("music", "music", ["Album/01.mp3"])
    root = bridge_library.root_path("music")
    config = replace(app_config, database=bridge_db.config, roots={"music": root})
    assert read_settings(config) == (True, 180.0, {"music": "music"})
    bridge_db.setting("library_watch_minutes", "7")
    bridge_db.setting("library_watch", "0")
    assert read_settings(config)[:2] == (False, 420.0)
    watch = LibraryWatch(config, Jobs(), tick=0.05, settings=lambda given: (True, 0.2, read_settings(given)[2]))

    async def life() -> None:
        running = asyncio.create_task(watch.run())
        try:
            deadline = time.monotonic() + 30
            while watch.states.get("music") != "listening":
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.3)
            _file(root, "Album/02.mp3", b"a new track")
            while not bridge_db.value("SELECT COUNT(*) FROM media_items WHERE relative_path = 'Album/02.mp3' AND deleted_at IS NULL"):
                assert time.monotonic() < deadline, "nowy utwór nie trafił do katalogu"
                await asyncio.sleep(0.1)
        finally:
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
            for job in list(watch.jobs.running.values()):
                await asyncio.gather(job, return_exceptions=True)

    asyncio.run(life())
    assert bridge_db.value("SELECT part FROM catalog_scans ORDER BY id DESC LIMIT 1") == "Album"
