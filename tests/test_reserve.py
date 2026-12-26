from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from media_tools import item_of, ticket

from media_server import reserve
from media_server.app import create_app
from media_server.config import AppConfig
from media_server.observability import RuntimeMetrics
from media_server.reserve import Hearing, Listener, Listeners, sound_starts
from media_server.slots import take_lease

RATE = 40_000
PIECE = reserve.PIECE_BYTES


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += max(0.0, seconds)
        await asyncio.sleep(0)


class _Room:
    def __init__(self, folder: Path, seconds: int, wants: float, playing: bool = True, head: int = 0) -> None:
        self.path = folder / "mix.mp3"
        self.path.write_bytes(bytes(range(250)) * (seconds * RATE // 250))
        self.clock = _Clock()
        self.places = asyncio.Semaphore(1)
        self.listener = Listener(RATE, head, wants, playing, self.clock, self.clock.sleep)
        self.sent: list[tuple[float, int]] = []

    async def answer(self, start: int, end: int | None = None) -> Hearing:
        item = item_of(self.path)
        return Hearing(self.listener, item, start, item.size - 1 if end is None else end, PIECE, await take_lease(self.places, 5),
                       lambda: take_lease(self.places, None), RuntimeMetrics())

    async def listen(self, start: int, end: int | None = None, until: Callable[[], bool] = lambda: False) -> bytes:
        body = (await self.answer(start, end)).body()
        got = b""
        async for chunk in body:
            got += chunk
            self.sent.append((self.clock.now - 1000.0, start + len(got)))
            if until():
                break
        await body.aclose()
        return got

    async def quiet(self, begun: Awaitable[bytes]) -> tuple[asyncio.Task[bytes], int]:
        task = asyncio.ensure_future(begun)
        await self.rest()
        return task, self.sent[-1][1]

    async def rest(self) -> int:
        seen, since = -1, time.monotonic()
        while time.monotonic() - since < 0.4:
            await asyncio.sleep(0.01)
            if len(self.sent) != seen:
                seen, since = len(self.sent), time.monotonic()
        return self.sent[-1][1]


def test_a_long_recording_goes_out_no_further_ahead_than_the_reserve_and_whole(tmp_path: Path) -> None:
    room = _Room(tmp_path, seconds=600, wants=60)
    assert asyncio.run(room.listen(0)) == room.path.read_bytes()
    ahead = [end - at * RATE for at, end in room.sent]
    assert max(ahead) <= 60 * RATE + PIECE
    playing = [left for (at, end), left in zip(room.sent, ahead, strict=True) if 30 < at and end < 600 * RATE]
    assert min(playing) >= 60 * RATE * (1 - 1 / reserve.PORTIONS) - PIECE
    assert room.clock.now - 1000 == pytest.approx(540, abs=2)
    assert not room.places.locked()


def test_the_first_seconds_go_at_once_and_the_rest_of_the_reserve_much_faster_than_it_is_heard(tmp_path: Path) -> None:
    room = _Room(tmp_path, seconds=600, wants=180)
    asyncio.run(room.listen(0, until=lambda: room.sent[-1][1] >= 170 * RATE))
    assert next(end for at, end in reversed(room.sent) if at == 0) >= reserve.SMALL_BYTES
    assert next(end for at, end in reversed(room.sent) if at < 0.2) < 600_000
    assert room.sent[-1][0] < 10


def test_a_pause_sends_no_more_than_one_reserve_and_playing_goes_on(tmp_path: Path) -> None:
    room = _Room(tmp_path, seconds=600, wants=60)

    async def evening() -> None:
        room.listener.tell(60, playing=False)
        task, sent = await room.quiet(room.listen(0))
        assert sent == 60 * RATE
        assert not room.places.locked()
        room.clock.now += 3600
        room.listener.tell(60, playing=False)
        assert await room.rest() == sent
        room.listener.tell(60, playing=True)
        assert await task == room.path.read_bytes()

    asyncio.run(evening())


def test_a_jump_begins_a_reserve_of_its_own_and_going_on_does_not(tmp_path: Path) -> None:
    room = _Room(tmp_path, seconds=600, wants=60, playing=False)

    async def evening() -> None:
        first, sent = await room.quiet(room.listen(0))
        second, further = await room.quiet(room.listen(sent - 5 * RATE))
        assert sent == further == 60 * RATE
        jumped, there = await room.quiet(room.listen(300 * RATE))
        assert there == 360 * RATE
        back, here = await room.quiet(room.listen(100 * RATE))
        assert here == 160 * RATE
        for task in (first, second, jumped, back):
            task.cancel()

    asyncio.run(evening())


def test_what_the_player_says_it_has_moves_the_reserve(tmp_path: Path) -> None:
    room = _Room(tmp_path, seconds=600, wants=60, playing=False)

    async def evening() -> None:
        task, sent = await room.quiet(room.listen(0))
        room.listener.tell(60, playing=False, ahead=100)
        assert await room.rest() == sent
        room.listener.tell(60, playing=False, ahead=15)
        assert await room.rest() == sent + 45 * RATE
        room.listener.tell(120, playing=False)
        assert await room.rest() == sent + 105 * RATE
        task.cancel()

    asyncio.run(evening())


def test_a_player_that_only_says_how_far_it_jumped_moves_the_reserve_by_as_much(tmp_path: Path) -> None:
    room = _Room(tmp_path, seconds=600, wants=60, playing=False)

    async def evening() -> None:
        task, sent = await room.quiet(room.listen(100 * RATE))
        assert sent == 160 * RATE
        room.listener.tell(60, playing=False, moved=40)
        assert await room.rest() == sent + 40 * RATE
        room.listener.tell(60, playing=False, moved=-15)
        room.listener.tell(60, playing=False, moved=30)
        assert await room.rest() == sent + 55 * RATE
        for outside in (300, -100):
            room.listener.tell(60, playing=False, moved=outside)
            assert await room.rest() == sent + 55 * RATE
        task.cancel()

    asyncio.run(evening())


def test_a_player_that_ran_dry_gets_the_rest_at_once(tmp_path: Path) -> None:
    room = _Room(tmp_path, seconds=600, wants=60, playing=False)

    async def evening() -> None:
        body = (await room.answer(0)).body()
        got = 0
        while got < 20 * RATE:
            got += len(await anext(body))
        room.listener.tell(60, playing=False, ahead=0, dry=True)
        began, end = room.clock.now, got + 55 * RATE
        while got < end:
            got += len(await anext(body))
        assert room.clock.now == began
        await body.aclose()

        task, sent = await room.quiet(room.listen(300 * RATE))
        assert sent == 360 * RATE and room.clock.now > began
        for turn in (1, 2):
            room.listener.tell(60, playing=False, dry=True)
            assert await room.rest() == sent + turn * reserve.SMALL_BYTES
        task.cancel()

    asyncio.run(evening())


def test_a_reserve_taken_back_stops_what_is_on_its_way_and_given_again_lets_it_go_on(tmp_path: Path) -> None:
    room = _Room(tmp_path, seconds=600, wants=180, playing=False)

    async def evening() -> None:
        body = (await room.answer(0)).body()
        got = 0
        while got < 20 * RATE:
            got += len(await anext(body))
        room.listener.tell(1, playing=False)
        more = asyncio.ensure_future(anext(body))
        await asyncio.sleep(0.3)
        assert not more.done() and not room.places.locked()
        room.listener.tell(180, playing=False)
        got += len(await more)
        while got < 180 * RATE:
            got += len(await anext(body))
        assert got == 180 * RATE
        await body.aclose()

    asyncio.run(evening())


def test_a_large_cover_in_front_of_the_music_is_not_a_part_of_the_reserve(tmp_path: Path) -> None:
    room = _Room(tmp_path, seconds=600, wants=30, playing=False, head=100 * RATE)

    async def evening() -> None:
        task, sent = await room.quiet(room.listen(0))
        assert sent == 130 * RATE
        assert next(end for at, end in reversed(room.sent) if at == 0) >= 105 * RATE
        task.cancel()

    asyncio.run(evening())


def test_nobody_has_more_than_the_ceiling_ahead() -> None:
    clock = _Clock()
    assert Listener(350_000, 0, 600, True, clock, clock.sleep).reserve == reserve.MOST_BYTES
    assert Listener(RATE, 0, 600, True, clock, clock.sleep).reserve == 600 * RATE


@pytest.mark.parametrize(("content", "at"), [
    (b"ID3\x04\x00\x00\x00\x00\x02\x01" + b"\0" * 257 + b"\xff\xfb" + b"m" * 500, 267),
    (b"ID3\x04\x00\x10\x00\x00\x02\x01" + b"\0" * 267 + b"\xff\xfb" + b"m" * 500, 277),
    (b"fLaC\x00\x00\x00\x22" + b"\0" * 34 + b"\x86\x00\x01\x00" + b"p" * 256 + b"\xff\xf8" + b"m" * 500, 302),
    (b"\0\0\0\x18ftypM4A " + b"\0" * 12 + b"\0\0\0\1moov\0\0\0\0\0\0\0\x40" + b"\0" * 48 + b"\0\0\1\0mdat" + b"m" * 500, 88),
    (b"\0\0\0\x18ftypM4A " + b"\0" * 12 + b"\0\0\0\0free" + b"m" * 500, 24),
    (b"ID3\x04\x00\x00\x7f\x7f\x7f\x7f" + b"m" * 500, 0),
    (b"OggS" + b"m" * 500, 0),
    (b"ID3", 0),
])
def test_where_the_music_begins(tmp_path: Path, content: bytes, at: int) -> None:
    file = tmp_path / "track"
    file.write_bytes(content)
    assert sound_starts(file, len(content)) == at


def test_only_so_many_listeners_are_remembered() -> None:
    known = Listeners()
    for number in range(reserve.LISTENERS_KEPT + 1):
        known.listener(str(number), 1000, 10, 0, 60, True)
    assert known.known("0") is None and known.known("1") is not None


def test_only_the_player_that_asks_gets_its_track_piece_by_piece(app_config: AppConfig, media_root: Path) -> None:
    music = bytes(range(256)) * 8192
    (media_root / "track.mp3").write_bytes(music)
    playing = ticket(app_config, "track.mp3", subject="42", purpose="play")
    saving = ticket(app_config, "track.mp3", subject="42", disposition="attachment", purpose="download")
    asks = "?reserve=2&length=0.5&playing=1"
    application = create_app(replace(app_config, transfer=replace(app_config.transfer, chunk_size=PIECE)))
    with TestClient(application) as client:
        whole = client.get(f"/v1/files/{playing}{asks}")
        assert (whole.status_code, whole.headers["content-length"], whole.content == music) == (200, str(len(music)), True)
        part = client.get(f"/v1/files/{playing}{asks}", headers={"Range": "bytes=1000-"})
        assert (part.status_code, part.headers["content-range"]) == (206, f"bytes 1000-{len(music) - 1}/{len(music)}")
        assert part.content == music[1000:]
        assert application.state.subject_inline.active("42") == 0

        assert client.post(f"/v1/reserve/{playing}?reserve=60&playing=0&ahead=3").status_code == 204
        assert client.post(f"/v1/reserve/{playing}?reserve=60&playing=2").status_code == 422
        assert client.post(f"/v1/reserve/{playing}?reserve=60&playing=1&ahead=nan").status_code == 422
        for wrong in ("?reserve=x&length=9", "?reserve=0&length=9", "?reserve=60", "?reserve=60&length=0", "?reserve=60&length=9&playing=yes"):
            assert client.get(f"/v1/files/{playing}{wrong}").status_code == 422

        slow = "?reserve=1&length=1000&playing=0"
        assert client.get(f"/v1/files/{saving}{slow}").content == music
        assert client.post(f"/v1/reserve/{saving}?reserve=60&playing=1").status_code == 404
        other = ticket(app_config, "track.mp3", purpose="play")
        assert client.get(f"/v1/files/{other}{slow}", headers={"Range": f"bytes={len(music) - 1000}-"}).content == music[-1000:]
        assert client.head(f"/v1/files/{other}{slow}").headers["content-length"] == str(len(music))
