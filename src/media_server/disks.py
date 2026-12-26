"""Blocking work on the media disks, done on a few threads of each source's own.

A share that went silent, or a disk that is spinning up, holds every thread that
asks it something. With one pool for all sources a single such disk stopped the
films and the music of all the others; now it holds its own threads only.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from concurrent.futures import Executor, ThreadPoolExecutor
from typing import TypeVar

T = TypeVar("T")

THREADS = 4
# A large disk takes well over ten seconds to spin up; what was asked for simply starts later then.
PATIENCE_SECONDS = 25.0


class DiskSilentError(Exception):
    """The disk that holds the file did not answer in time."""


def disk_pools(roots: Iterable[str]) -> dict[str, ThreadPoolExecutor]:
    return {root: ThreadPoolExecutor(THREADS, thread_name_prefix=f"disk-{root}") for root in roots}


async def on_disk(disk: Executor | None, work: Callable[..., T], *args: object, limited: bool = True) -> T:
    """``work(*args)`` on the disk's threads, or on the shared ones when it is nobody's disk in particular (a cache)."""
    asked = asyncio.get_running_loop().run_in_executor(disk, work, *args)
    try:
        return await asyncio.wait_for(asked, PATIENCE_SECONDS if limited else None)
    except TimeoutError as exc:
        raise DiskSilentError from exc
