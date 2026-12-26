"""Music a browser does not know, turned once into what every browser plays, and kept.

WMA, AIFF, WavPack, APE, Musepack and ALAC are in the library like any other
track and play in few browsers or in none. The page asks for such a track here,
and downloads still give the file as it is.

A track is encoded whole before a byte of it is sent: only a finished file has a
length and can be jumped about in, and the second time it starts at once. Those
listened to longest ago make room for new ones.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import subprocess
import time
import uuid
from contextlib import suppress
from pathlib import Path

import pymysql

from .config import AppConfig, DatabaseConfig
from .database import connect_rows
from .paths import ResolvedItem
from .stereo import _communicate_bounded, ffmpeg_reason

LOGGER = logging.getLogger("media_server.audio")

# Raised when what is made changes, so that everything is made again.
_AUDIO_VERSION = 1
# The panel's setting, in gigabytes; at about 2 MB a minute ten hold eighty hours. Zero makes nothing.
_ROOM_SETTING = "audio_cache_gb"
_DEFAULT_GIGABYTES = 10
_TIMEOUT_SECONDS = 900.0
_DAY_SECONDS = 86400


class AudioError(RuntimeError):
    pass


def audio_cache_name(item: ResolvedItem) -> str:
    """What one track is kept under; pruning computes it for every track there is."""
    identity = f"{item.path}\0{item.size}\0{item.mtime_ns}\0{_AUDIO_VERSION}"
    return hashlib.sha256(identity.encode("utf-8", errors="surrogatepass")).hexdigest() + ".m4a"


def _command(ffmpeg: str, source: Path, target: Path) -> list[str]:
    return [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
        "-map", "0:a:0", "-vn", "-map_metadata", "-1",
        "-af", "aformat=sample_rates=44100|48000:channel_layouts=mono|stereo", "-c:a", "aac", "-b:a", "256k",
        "-movflags", "+faststart", "-f", "mp4", str(target),
    ]


def _room(database: DatabaseConfig) -> int:
    """How many bytes the folder may hold."""
    gigabytes = _DEFAULT_GIGABYTES
    with suppress(pymysql.MySQLError, ValueError), connect_rows(database) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT setting_value FROM app_settings WHERE setting_key = %s", (_ROOM_SETTING,))
        row = cursor.fetchone()
        if row:
            gigabytes = max(0, int(row["setting_value"]))
    return gigabytes * 1024**3


def _kept(folder: Path, name: str) -> ResolvedItem | None:
    path = folder / name
    try:
        facts = path.stat()
        # Marked as used once a day: every mark changes the file's ETag, and one playing asks for many ranges.
        if time.time() - facts.st_mtime > _DAY_SECONDS:
            os.utime(path)
            facts = path.stat()
    except OSError:
        return None
    return ResolvedItem(path=path, archive_name=name, size=facts.st_size, mtime_ns=facts.st_mtime_ns)


def _make_room(folder: Path, room: int, newest: str) -> None:
    files = []
    with os.scandir(folder) as listing:
        for entry in listing:
            if entry.name.endswith(".m4a"):
                facts = entry.stat()
                files.append((facts.st_mtime, facts.st_size, Path(entry.path)))
    total = sum(size for _, size, _ in files)
    for _, size, path in sorted(files):
        if total <= room:
            return
        if path.name != newest:
            with suppress(OSError):
                path.unlink()
                total -= size


async def _encode(ffmpeg: str, source: Path, target: Path) -> None:
    process = await asyncio.create_subprocess_exec(
        *_command(ffmpeg, source, target),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        _, said = await _communicate_bounded(process, _TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise AudioError("the encoding took too long") from exc
    if process.returncode != 0:
        raise AudioError(ffmpeg_reason(said, source))


async def playable_audio(item: ResolvedItem, config: AppConfig, turn: asyncio.Semaphore) -> ResolvedItem:
    """The track as a browser plays it: kept from before, or made now. ``turn`` lets one be made at a time."""
    folder, ffmpeg = config.stereo.audio_cache_path, config.stereo.ffmpeg_path
    if folder is None or ffmpeg is None:
        raise AudioError("no folder for it, or no FFmpeg")
    name = audio_cache_name(item)
    if (kept := await asyncio.to_thread(_kept, folder, name)) is not None:
        return kept
    async with turn:
        if (kept := await asyncio.to_thread(_kept, folder, name)) is not None:
            return kept
        room = await asyncio.to_thread(_room, config.database)
        if room == 0:
            raise AudioError("switched off in the panel")
        work = folder / f"{name}.{uuid.uuid4().hex}.tmp"
        try:
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
            await _encode(ffmpeg, item.path, work)
            await asyncio.to_thread(os.replace, work, folder / name)
            await asyncio.to_thread(_make_room, folder, room, name)
        except OSError as exc:
            raise AudioError(f"it could not be kept: {exc.strerror or type(exc).__name__}") from exc
        finally:
            with suppress(OSError):
                work.unlink(missing_ok=True)
        if (kept := await asyncio.to_thread(_kept, folder, name)) is None:
            raise AudioError("it could not be kept")
        return kept
