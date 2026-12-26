from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from .observability import RuntimeMetrics, accounted
from .paths import ResolvedItem
from .slots import TransferLease
from .streaming import file_chunks

MOST_BYTES = 50_000_000
PIECE_BYTES = 65_536
SMALL_BYTES = 262_144
START_SECONDS = 5.0
FILL_TIMES = 16
FILL_BYTES = 1_000_000
PORTION_SECONDS = 20.0
PORTIONS = 6
HURRY_SECONDS = 3.0
SHORTEST_WAIT = 0.05
LISTENERS_KEPT = 500


def sound_starts(path: Path, size: int) -> int:
    with open(path, "rb") as file:
        def look(at: int, count: int) -> bytes:
            file.seek(at)
            return file.read(count)

        at = 0
        mark = look(0, 10)
        if mark[:3] == b"ID3" and len(mark) == 10:
            at = 10 + sum((byte & 0x7F) << shift for byte, shift in zip(mark[6:], (21, 14, 7, 0), strict=True)) + (10 if mark[5] & 0x10 else 0)
            mark = look(at, 10)
        if mark[:4] == b"fLaC":
            at += 4
            while len(block := look(at, 4)) == 4:
                at += 4 + int.from_bytes(block[1:], "big")
                if block[0] & 0x80:
                    break
        elif mark[4:8] == b"ftyp":
            while len(box := look(at, 16)) == 16 and box[4:8] != b"mdat":
                length = int.from_bytes(box[8:], "big") if box[:4] == b"\0\0\0\1" else int.from_bytes(box[:4], "big")
                if length < 8:
                    break
                at += length
    return at if at < size else 0


@dataclass(slots=True)
class Stretch:
    start: int
    heard: float
    since: float
    sent: int


class Listener:
    def __init__(self, rate: float, head: int, reserve: float, playing: bool, clock: Callable[[], float],
                 sleep: Callable[[float], Awaitable[None]]) -> None:
        self.rate, self.head, self.clock, self.sleep = rate, head, clock, sleep
        self.stretches: list[Stretch] = []
        self.reserve = 0.0
        self._played = 0.0
        self._since: float | None = None
        self._news = asyncio.Event()
        self._hurry_until = 0.0
        self.tell(reserve, playing)

    @property
    def playing(self) -> bool:
        return self._since is not None

    def played(self) -> float:
        return self._played + (0.0 if self._since is None else self.clock() - self._since)

    @property
    def hurries(self) -> bool:
        return self.clock() < self._hurry_until

    @property
    def portion(self) -> float:
        return max(1.0, min(PORTION_SECONDS * self.rate, self.reserve / PORTIONS, SMALL_BYTES if self.hurries else MOST_BYTES))

    def tell(self, reserve: float, playing: bool, ahead: float | None = None, moved: float = 0.0, dry: bool = False) -> None:
        self.reserve = min(reserve * self.rate, MOST_BYTES)
        self._played = self.played()
        self._since = self.clock() if playing else None
        if self.stretches:
            stretch = self.stretches[0]
            heard = self.heard(stretch) + moved * self.rate if ahead is None else stretch.sent - ahead * self.rate
            if ahead is None and not stretch.start <= heard <= stretch.sent:
                heard = self.heard(stretch)
            if dry:
                heard = max(heard, stretch.sent + SMALL_BYTES - self.reserve)
                self._hurry_until = self.clock() + HURRY_SECONDS
            stretch.heard, stretch.since = heard, self._played
        self._news.set()
        self._news = asyncio.Event()

    def heard(self, stretch: Stretch) -> float:
        return stretch.heard + (self.played() - stretch.since) * self.rate

    def stretch(self, start: int) -> Stretch:
        found = next((each for each in self.stretches if self.heard(each) <= start <= each.sent), None)
        if found is None:
            found = Stretch(start, max(start, self.head), self.played(), start)
            self._hurry_until = 0.0
        self.stretches = [found, *(each for each in self.stretches if each is not found)][:4]
        return found

    def room(self, stretch: Stretch, at: int) -> float:
        return self.heard(stretch) + self.reserve - at

    async def changed(self, seconds: float) -> None:
        waits = [asyncio.ensure_future(self._news.wait())]
        if self.playing:
            waits.append(asyncio.ensure_future(self.sleep(seconds)))
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for each in waits:
                each.cancel()


class Hearing:
    def __init__(self, listener: Listener, item: ResolvedItem, start: int, end: int, chunk_size: int, lease: TransferLease,
                 turn: Callable[[], Awaitable[TransferLease]], metrics: RuntimeMetrics) -> None:
        self.listener, self.item, self.start, self.end = listener, item, start, end
        self.chunk_size, self.lease, self.turn, self.metrics = min(chunk_size, PIECE_BYTES), lease, turn, metrics

    async def release(self) -> None:
        await self.lease.release()

    async def _portion(self, stretch: Stretch, at: int) -> int:
        listener = self.listener
        while True:
            wanted = min(self.end + 1 - at, listener.portion)
            room = listener.room(stretch, at)
            if room >= wanted:
                return min(self.end, at + int(room) - 1)
            await self.lease.release()
            await listener.changed(max(SHORTEST_WAIT, (wanted - room) / listener.rate))

    async def body(self) -> AsyncIterator[bytes]:
        listener, item = self.listener, self.item
        stretch = listener.stretch(self.start)
        at = self.start
        quick = max(at, listener.head) + max(SMALL_BYTES, int(START_SECONDS * listener.rate))
        fill = max(FILL_BYTES, FILL_TIMES * listener.rate)
        free = 0.0
        try:
            with accounted("file", self.metrics) as add:
                while at <= self.end:
                    last = await self._portion(stretch, at)
                    if self.lease.released:
                        self.lease = await self.turn()
                    before = at
                    async for chunk in file_chunks(item.path, start=at, end=last, chunk_size=self.chunk_size, disk=item.disk):
                        add(len(chunk))
                        yield chunk
                        at += len(chunk)
                        stretch.sent = max(stretch.sent, at)
                        if listener.room(stretch, at) <= 0:
                            break
                        if quick < at <= last and not listener.hurries:
                            free = max(free, listener.clock()) + len(chunk) / fill
                            await listener.sleep(free - listener.clock())
                    if at == before:
                        return
        finally:
            await self.release()


class Listeners:
    def __init__(self, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self.clock, self.sleep = clock, sleep
        self._known: OrderedDict[str, Listener] = OrderedDict()

    def known(self, token: str) -> Listener | None:
        return self._known.get(token)

    def listener(self, token: str, size: int, length: float, head: int, reserve: float, playing: bool) -> Listener:
        found = self._known.pop(token, None) or Listener(size / length, head, reserve, playing, self.clock, self.sleep)
        self._known[token] = found
        while len(self._known) > LISTENERS_KEPT:
            self._known.popitem(last=False)
        return found
