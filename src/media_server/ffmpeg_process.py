"""One FFmpeg from its start to its end, whatever breaks it off."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
from contextlib import suppress
from pathlib import Path

import anyio

from .priority import read_at_normal_priority

LOGGER = logging.getLogger("media_server.stereo")


class StereoTranscodeError(RuntimeError):
    pass


# FFmpeg's log prefixes: which component spoke, at which address. Neither says
# anything to whoever reads why a film failed.
_FFMPEG_CONTEXT = re.compile(r"^(?:\[[^\]]*@\s*(?:0x)?[0-9A-Fa-f]+\]\s*)+")
# Lines FFmpeg ends every failure with, which repeat the line before them less precisely — and the one it ends every
# description with, since ``ffmpeg -i`` is asked for no output.
_FFMPEG_GENERIC = (
    "Task finished with error",
    "Terminating thread with error",
    "Conversion failed!",
    "At least one output file must be specified",
)


def ffmpeg_reason(stderr: bytes | None, path: Path | None = None) -> str:
    """FFmpeg's own words for what went wrong: its last line that says something."""
    telling: list[str] = []
    for raw in (stderr or b"").decode("utf-8", errors="replace").splitlines():
        line = _FFMPEG_CONTEXT.sub("", raw.strip())
        if path is not None:
            line = line.replace(str(path), "").lstrip(": ").strip()
        if line and not line.startswith(_FFMPEG_GENERIC):
            telling.append(line)
    return telling[-1][:200] if telling else "FFmpeg said nothing"


# How long a stopped FFmpeg gets to leave by itself, and how long it is waited for after the kill.
_STOP_GRACE_SECONDS = 3.0
_REAP_SECONDS = 5.0


def _release_pipes(process: asyncio.subprocess.Process) -> None:
    """Close our ends of the child's pipes: ``wait()`` waits for them too, and one nobody reads any more never ends."""
    transport = getattr(process, "_transport", None)
    get_pipe = getattr(transport, "get_pipe_transport", None)
    if get_pipe is None:
        return
    for fd in (1, 2):
        pipe = get_pipe(fd)
        if pipe is not None and not pipe.is_closing():
            pipe.close()


async def _exited_within(process: asyncio.subprocess.Process, seconds: float) -> bool:
    try:
        await asyncio.wait_for(process.wait(), timeout=seconds)
    except TimeoutError:
        return False
    return True


async def stop_process(process: asyncio.subprocess.Process) -> None:
    """Stop a child for good and wait for it. Shielded: a stop cancelled halfway would leave FFmpeg running and its place taken."""
    with anyio.CancelScope(shield=True):
        if process.returncode is None:
            with suppress(OSError):
                process.terminate()
        _release_pipes(process)
        if await _exited_within(process, _STOP_GRACE_SECONDS):
            return
        with suppress(OSError):
            process.kill()
        if not await _exited_within(process, _REAP_SECONDS):
            LOGGER.warning(
                "ffmpeg did not exit after kill",
                extra={"event": "ffmpeg_stop_timeout", "pid": process.pid},
            )


class OutputTooLarge(Exception):
    """A child wrote more than its ceiling."""


_NOTES_MAX_BYTES = 4 * 1024 * 1024


async def _read_capped(stream: asyncio.StreamReader | None, limit: int, *, strict: bool) -> bytes:
    """What a pipe says, up to ``limit`` bytes. What is over is too much when ``strict``, and otherwise read and let go: a full pipe would stop the child."""
    if stream is None:
        return b""
    kept: list[bytes] = []
    size = 0
    while chunk := await stream.read(64 * 1024):
        if size < limit:
            kept.append(chunk[: limit - size])
        size += len(chunk)
        if strict and size > limit:
            raise OutputTooLarge
    return b"".join(kept)


async def run_ffmpeg(
    command: list[str], seconds: float, *, output: int = 0, notes: int = _NOTES_MAX_BYTES, urgent: bool = False, background: bool = False,
) -> tuple[int, bytes, bytes]:
    """One FFmpeg to its end: how it ended, what it wrote and what it said of it. Whatever breaks this off, FFmpeg is stopped first.

    ``output`` is how much it may write (``OutputTooLarge``); with none nobody listens. ``notes`` is how much of its talk is kept.
    ``urgent`` is for somebody waiting, ``background`` for nobody.
    """
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE if output else subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | (getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0) if background else 0),
    )

    async def collect() -> tuple[bytes, bytes]:
        said = asyncio.ensure_future(_read_capped(process.stderr, notes, strict=False))
        try:
            written = await _read_capped(process.stdout, output, strict=True)
            words = await said
        except BaseException:
            said.cancel()
            await asyncio.gather(said, return_exceptions=True)
            raise
        await process.wait()
        return written, words

    try:
        if urgent:
            read_at_normal_priority(process.pid)
        elif background and hasattr(os, "setpriority"):
            with suppress(OSError):
                os.setpriority(os.PRIO_PROCESS, process.pid, 10)
        written, words = await asyncio.wait_for(collect(), timeout=seconds)
    except BaseException:
        await stop_process(process)
        raise
    return -1 if process.returncode is None else process.returncode, written, words
