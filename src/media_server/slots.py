"""How much one account, and everybody together, may be sent at once."""
from __future__ import annotations

import asyncio
from collections.abc import Callable

from fastapi import HTTPException

from .security import TransferGrant


class SubjectStreams:
    """The films in compatibility mode each account watches, by the player's own ``stream_id``: a seek is the same stream."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._streams: dict[str, dict[str, int]] = {}

    async def try_claim(self, subject: str, stream_id: str, generation: int, limit: int, processes) -> bool:
        async with self._lock:
            streams = self._streams.setdefault(subject, {})
            for other_id, other_generation in list(streams.items()):
                if other_id == stream_id:
                    continue
                if not await processes.is_current(other_id, other_generation):
                    del streams[other_id]
            others = sum(1 for other_id in streams if other_id != stream_id)
            if limit > 0 and others >= limit:
                return False
            streams[stream_id] = generation
            return True

    async def release(self, subject: str, stream_id: str, generation: int) -> None:
        async with self._lock:
            streams = self._streams.get(subject)
            if streams is not None and streams.get(stream_id) == generation:
                del streams[stream_id]
                if not streams:
                    del self._streams[subject]


class SubjectTransfers:
    """The files each account is downloading, or playing. No awaits inside, so no lock is needed."""

    def __init__(self) -> None:
        self._active: dict[str, int] = {}

    def try_acquire(self, subject: str, limit: int) -> bool:
        current = self._active.get(subject, 0)
        if limit > 0 and current >= limit:
            return False
        self._active[subject] = current + 1
        return True

    def release(self, subject: str) -> None:
        current = self._active.get(subject, 0)
        if current <= 1:
            self._active.pop(subject, None)
        else:
            self._active[subject] = current - 1

    def __bool__(self) -> bool:
        return bool(self._active)

    def active(self, subject: str) -> int:
        return self._active.get(subject, 0)


class TransferLease:
    """One place among those a semaphore holds, given back once however many times that is asked for."""

    def __init__(self, semaphore: asyncio.Semaphore, on_release: Callable[[], None] | None = None) -> None:
        self._semaphore = semaphore
        self._on_release = on_release
        self.released = False

    def give_back(self) -> None:
        if self.released:
            return
        self.released = True
        self._semaphore.release()
        if self._on_release is not None:
            self._on_release()

    async def release(self) -> None:
        self.give_back()


async def take_lease(semaphore: asyncio.Semaphore, timeout: float | None, on_release: Callable[[], None] | None = None) -> TransferLease:
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=timeout)
    except BaseException as exc:
        if on_release is not None:
            on_release()
        if isinstance(exc, TimeoutError):
            raise HTTPException(status_code=503, detail="Serwer transferowy jest zajęty") from exc
        raise
    return TransferLease(semaphore, on_release)


def _counted_as(subject: str) -> str:
    """Whoever came by a guest link is counted with every other guest, whichever link it was: together they are one account."""
    return "link:" if subject.startswith("link:") else subject


def download_slot(registry: SubjectTransfers, grant: TransferGrant, limit: int) -> Callable[[], None] | None:
    """A place among the account's downloads, or 429; what gives it back. None when there is nobody to count."""
    if grant.disposition != "attachment" or not grant.subject:
        return None
    subject = _counted_as(grant.subject)
    if not registry.try_acquire(subject, grant.max_downloads or limit):
        raise HTTPException(
            status_code=429,
            detail="Przekroczono limit równoczesnych pobrań dla tego konta",
            headers={"Retry-After": "30"},
        )
    return lambda: registry.release(subject)


def inline_slot(registry: SubjectTransfers, grant: TransferGrant, limit: int) -> Callable[[], None] | None:
    """The same among the files the account is playing: a playback grant is good for any number of connections."""
    if grant.disposition != "inline" or not grant.subject:
        return None
    subject = _counted_as(grant.subject)
    if not registry.try_acquire(subject, limit):
        raise HTTPException(
            status_code=429,
            detail="Przekroczono limit równoczesnych odtworzeń dla tego konta",
            headers={"Retry-After": "5"},
        )
    return lambda: registry.release(subject)


def subject_ceiling(max_concurrent_transfers: int) -> int:
    """How many files one account may be sent at once: all but two of the slots, and never under two."""
    return max(2, max_concurrent_transfers - 2)
