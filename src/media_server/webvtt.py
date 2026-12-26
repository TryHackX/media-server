"""Text subtitles as a browser shows them, made once and kept."""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from .config import StereoConfig
from .disks import on_disk
from .ffmpeg_process import LOGGER, OutputTooLarge, StereoTranscodeError, ffmpeg_reason, run_ffmpeg
from .media_info import RESTAMPED_SUFFIXES
from .paths import ResolvedItem
from .sidecars import LEGACY_CHARSET, is_microdvd, sidecar_charset

_SUBTITLE_CACHE: dict[tuple[str, int, int, int], bytes] = {}
# One lock per track being converted, with how many are holding or waiting for
# it: the entry goes when the last of them is done (see _subtitle_lock).
_SUBTITLE_LOCKS: dict[tuple[str, int, int, int], list[Any]] = {}
# Tracks are named by number, 0..63, on every route that takes one.
MAX_SUBTITLE_TRACKS = 64
# Bound the in-memory subtitle cache by total bytes, not entry count: a plain
# count cap let 64 large tracks pin ~1 GiB resident. Oldest entries evict first.
_SUBTITLE_CACHE_BUDGET_BYTES = 32 * 1024 * 1024


@asynccontextmanager
async def _subtitle_lock(cache_key: tuple[str, int, int, int]) -> AsyncIterator[None]:
    """One conversion of a track at a time — and no trace of the lock afterwards."""
    entry = _SUBTITLE_LOCKS.get(cache_key)
    if entry is None:
        entry = _SUBTITLE_LOCKS[cache_key] = [asyncio.Lock(), 0]
    entry[1] += 1
    try:
        async with entry[0]:
            yield
    finally:
        entry[1] -= 1
        if entry[1] == 0 and _SUBTITLE_LOCKS.get(cache_key) is entry:
            del _SUBTITLE_LOCKS[cache_key]


def _cache_subtitle(cache_key: tuple[str, int, int, int], payload: bytes) -> None:
    _SUBTITLE_CACHE.pop(cache_key, None)
    total = sum(len(value) for value in _SUBTITLE_CACHE.values())
    while _SUBTITLE_CACHE and total + len(payload) > _SUBTITLE_CACHE_BUDGET_BYTES:
        oldest_key = next(iter(_SUBTITLE_CACHE))
        total -= len(_SUBTITLE_CACHE.pop(oldest_key))
    _SUBTITLE_CACHE[cache_key] = payload


_VTT_TIMING = re.compile(
    r"^(?P<start>(?:\d{2}:)?\d{2}:\d{2}\.\d{3})\s+-->\s+"
    r"(?P<end>(?:\d{2}:)?\d{2}:\d{2}\.\d{3})(?P<settings>.*)$"
)
# A WebVTT conversion bigger than this is not a subtitle.
_WEBVTT_MAX_BYTES = 16 * 1024 * 1024
# What FFmpeg says, once per packet, about subtitle text that is not UTF-8.
_INVALID_UTF8 = b"Invalid UTF-8 in decoded subtitles text"


def _in_another_codepage(returncode: int, stdout: bytes, stderr: bytes) -> bool:
    """Whether a conversion read as UTF-8 says the text was in another code page."""
    unreadable = stderr.count(_INVALID_UTF8)
    if unreadable == 0:
        return False
    return returncode != 0 or unreadable * 10 >= unreadable + stdout.count(b"-->")


def _read_bounded(path: Path, limit: int) -> bytes:
    """A file's bytes, or nothing when it is larger than ``limit`` — decided before it is read."""
    try:
        return path.read_bytes() if path.stat().st_size <= limit else b""
    except OSError:
        return b""


async def _run_webvtt(command: list[str], config: StereoConfig) -> tuple[int, bytes, bytes]:
    """One conversion to WebVTT on stdout: its return code, the output, what FFmpeg said."""
    try:
        return await run_ffmpeg(command, _conversion_seconds(config), output=_WEBVTT_MAX_BYTES)
    except OutputTooLarge as exc:
        raise StereoTranscodeError("Subtitle conversion failed: the track is implausibly large") from exc
    except TimeoutError as exc:
        raise StereoTranscodeError("Subtitle conversion timed out") from exc
    except OSError as exc:
        raise StereoTranscodeError(f"Subtitle conversion failed: FFmpeg could not be started: {exc}") from exc


def _conversion_seconds(config: StereoConfig) -> float:
    return max(180.0, min(float(config.timeout_seconds), 600.0))


def subtitle_webvtt_command(
    item: ResolvedItem,
    config: StereoConfig,
    subtitle_track: int,
    source: Path | None = None,
    charset: str | None = None,
    frame_rate: str | None = None,
) -> list[str]:
    """Convert one subtitle track to WebVTT. A MicroDVD file counts in frames: at the rate it names itself, else at the film's."""
    if config.ffmpeg_path is None:
        raise StereoTranscodeError("FFmpeg compatibility mode is not configured")
    command = [config.ffmpeg_path, "-nostdin", "-hide_banner", "-loglevel", "error"]
    if source is not None and charset is not None:
        command.extend(["-sub_charenc", charset])
    elif charset is not None:
        # An embedded track whose text is in another code page: the subtitle
        # decoders only, the film's video and audio have no text to convert.
        command.extend(["-sub_charenc:s", charset])
    if source is not None and is_microdvd(source):
        command.extend(["-f", "microdvd"])
        if frame_rate is not None:
            command.extend(["-subfps", frame_rate])
    command.extend(
        [
            "-i",
            str(source if source is not None else item.path),
            "-map",
            "0:s:0" if source is not None else f"0:s:{subtitle_track}",
            "-map_metadata",
            "-1",
            "-c:s",
            "webvtt",
            "-f",
            "webvtt",
            "pipe:1",
        ]
    )
    return command


def sanitize_webvtt(payload: bytes) -> bytes:
    """Drop the number of the next cue where an SRT without an empty line left it under the words of this one."""
    text = payload.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    blocks = text.split("\n\n")
    sanitized: list[str] = []
    cues = 0
    for block in blocks:
        lines = block.split("\n")
        timestamp_index = next((index for index, line in enumerate(lines) if "-->" in line), -1)
        if timestamp_index >= 0:
            prefix = lines[: timestamp_index + 1]
            cue_text = lines[timestamp_index + 1 :]
            cues += 1
            while cue_text and not cue_text[-1].strip():
                cue_text.pop()
            if len([line for line in cue_text if line.strip()]) > 1 and cue_text[-1].strip() == str(cues + 1):
                cue_text.pop()
            lines = [*prefix, *cue_text]
        sanitized.append("\n".join(lines).rstrip())
    return ("\n\n".join(sanitized).rstrip() + "\n").encode("utf-8")


def _parse_vtt_time(value: str) -> float:
    parts = value.split(":")
    if len(parts) == 2:
        hours = 0
        minutes, seconds = parts
    else:
        hours, minutes, seconds = parts
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _format_vtt_time(value: float) -> str:
    milliseconds = max(0, round(value * 1000))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{milliseconds:03d}"


def shift_webvtt(payload: bytes, start_seconds: float) -> bytes:
    """Shift a cached full-track WebVTT to the local timeline of a seeked MP4 stream."""
    if start_seconds <= 0:
        return payload
    text = payload.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    shifted: list[str] = []
    for block in text.split("\n\n"):
        lines = block.split("\n")
        timing_index = next((index for index, line in enumerate(lines) if "-->" in line), -1)
        if timing_index < 0:
            if block.strip():
                shifted.append(block.rstrip())
            continue
        match = _VTT_TIMING.match(lines[timing_index].strip())
        if match is None:
            continue
        cue_start = _parse_vtt_time(match.group("start"))
        cue_end = _parse_vtt_time(match.group("end"))
        if cue_end <= start_seconds:
            continue
        lines[timing_index] = (
            f"{_format_vtt_time(max(0.0, cue_start - start_seconds))} --> "
            f"{_format_vtt_time(cue_end - start_seconds)}{match.group('settings')}"
        )
        shifted.append("\n".join(lines).rstrip())
    return ("\n\n".join(shifted).rstrip() + "\n").encode("utf-8")


def _subtitle_cache_key(
    item: ResolvedItem, subtitle_track: int, source: Path | None = None, frame_rate: str | None = None
) -> tuple[str, int, int, int]:
    # A sidecar is keyed by its own size and timestamp, not the film's: editing the .srt has to invalidate what was
    # cached from it, and re-muxing the film must not throw away a conversion that had nothing to do with the film.
    target = source if source is not None else item.path
    name = str(target)
    if source is not None and is_microdvd(source):
        # A MicroDVD conversion does depend on the film when the file does not
        # name its own rate: the frames are counted at the film's rate.
        name = f"{name}\0subfps={frame_rate or ''}"
    try:
        facts = target.stat()
        return name, facts.st_mtime_ns, facts.st_size, subtitle_track
    except OSError:
        return name, 0, 0, subtitle_track


# Part of the name a conversion is kept under, so that what was converted wrongly is converted again.
WEBVTT_VERSION = 2


def _subtitle_cache_digest(key: tuple[str, int, int, int], *, earlier: bool = False) -> str:
    parts = key if earlier else (*key, WEBVTT_VERSION)
    return hashlib.sha256("\0".join(map(str, parts)).encode("utf-8", errors="surrogatepass")).hexdigest()


def _subtitle_file(root: Path, digest: str) -> Path:
    return root / digest[:2] / f"{digest}.vtt"


def embedded_subtitle_cache_names(item: ResolvedItem, subtitle_track: int) -> tuple[str, str]:
    """The names (without ``.vtt``) one embedded track's conversion is kept under: today's, and the one before it."""
    key = (str(item.path), item.mtime_ns, item.size, subtitle_track)
    return _subtitle_cache_digest(key), _subtitle_cache_digest(key, earlier=True)


def _subtitle_cache_place(
    item: ResolvedItem,
    config: StereoConfig,
    subtitle_track: int,
    source: Path | None = None,
    frame_rate: str | None = None,
) -> tuple[tuple[str, int, int, int], Path | None]:
    """The in-memory key and the file of one track's conversion: one stat, in a thread."""
    key = _subtitle_cache_key(item, subtitle_track, source, frame_rate)
    if config.subtitle_cache_path is None:
        return key, None
    return key, _subtitle_file(config.subtitle_cache_path, _subtitle_cache_digest(key))


def subtitle_cache_file(
    item: ResolvedItem,
    config: StereoConfig,
    subtitle_track: int,
    source: Path | None = None,
    frame_rate: str | None = None,
) -> Path | None:
    """Where one track's WebVTT is kept. Stats the source: blocking, so mind the event loop."""
    return _subtitle_cache_place(item, config, subtitle_track, source, frame_rate)[1]


async def invalidate_subtitle_cache(
    item: ResolvedItem,
    config: StereoConfig,
    subtitle_track: int,
    source: Path | None = None,
    frame_rate: str | None = None,
) -> None:
    key, path = await on_disk(item.disk, _subtitle_cache_place, item, config, subtitle_track, source, frame_rate)
    _SUBTITLE_CACHE.pop(key, None)
    if path is not None:
        await asyncio.to_thread(path.unlink, missing_ok=True)


async def _read_cached_subtitle(path: Path | None) -> bytes | None:
    if path is None:
        return None
    try:
        payload = await asyncio.to_thread(path.read_bytes)
    except OSError:
        return None
    return payload if payload.startswith(b"WEBVTT") else None


# What the log has been told already: a full disk refuses every film alike.
_UNKEPT: set[str] = set()


async def _write_cached_subtitle(path: Path | None, payload: bytes, earlier: Path | None = None) -> str | None:
    """Keep a conversion; why it could not be kept, or None. The words are worth showing either way."""
    if path is None:
        return None

    def write() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{time.time_ns()}.tmp")
        try:
            temporary.write_bytes(payload)
            temporary.replace(path)
        except OSError:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            raise
        if earlier is not None:
            with suppress(OSError):
                earlier.unlink(missing_ok=True)

    try:
        await asyncio.to_thread(write)
    except OSError as exc:
        problem = f"Subtitles could not be kept: {exc.strerror or type(exc).__name__}"
        if problem not in _UNKEPT:
            _UNKEPT.add(problem)
            LOGGER.warning(problem, extra={"event": "subtitle_cache_unwritable", "path": str(path.parent)})
        return problem
    return None


async def extract_subtitle_webvtt(
    item: ResolvedItem,
    config: StereoConfig,
    subtitle_track: int,
    start_seconds: float = 0.0,
    semaphore: asyncio.Semaphore | None = None,
    source: Path | None = None,
    frame_rate: str | None = None,
    *,
    anew: bool = False,
) -> bytes:
    """One track as WebVTT, from the cache or converted now."""
    cache_key, cache_path = await on_disk(item.disk, _subtitle_cache_place, item, config, subtitle_track, source, frame_rate)
    earlier = None if source is not None or cache_path is None else _subtitle_file(
        Path(str(config.subtitle_cache_path)), _subtitle_cache_digest(cache_key, earlier=True))
    cached = None if anew else _SUBTITLE_CACHE.get(cache_key)
    if cached is None:
        cached = await _read_cached_subtitle(cache_path)
    if cached is None and not anew:
        cached = await _read_cached_subtitle(earlier)
    if cached is not None:
        _cache_subtitle(cache_key, cached)
        return shift_webvtt(cached, start_seconds)

    async with _subtitle_lock(cache_key):
        cached = None if anew else _SUBTITLE_CACHE.get(cache_key)
        if cached is None:
            cached = await _read_cached_subtitle(cache_path)
        if cached is not None:
            _cache_subtitle(cache_key, cached)
            return shift_webvtt(cached, start_seconds)
        charset = await on_disk(item.disk, sidecar_charset, source) if source is not None else None
        acquired = False
        try:
            if semaphore is not None:
                await semaphore.acquire()
                acquired = True
            returncode, stdout, stderr = await _run_webvtt(
                subtitle_webvtt_command(item, config, subtitle_track, source, charset, frame_rate), config
            )
            if charset is None and _in_another_codepage(returncode, stdout, stderr):
                returncode, stdout, stderr = await _run_webvtt(
                    subtitle_webvtt_command(item, config, subtitle_track, source, LEGACY_CHARSET, frame_rate),
                    config,
                )
        finally:
            if acquired and semaphore is not None:
                semaphore.release()
        if returncode != 0 or not stdout.startswith(b"WEBVTT"):
            raise StereoTranscodeError(
                f"Subtitle conversion failed: {ffmpeg_reason(stderr, source if source is not None else item.path)}"
            )
        stdout = sanitize_webvtt(stdout)
        _cache_subtitle(cache_key, stdout)
        # Keyed exactly as it is read back above.
        await _write_cached_subtitle(cache_path, stdout, earlier)
        return shift_webvtt(stdout, start_seconds)


def film_webvtt_command(
    item: ResolvedItem, config: StereoConfig, tracks: list[tuple[int, Path]]
) -> list[str]:
    """Convert several embedded text tracks of one film in one read."""
    if config.ffmpeg_path is None:
        raise StereoTranscodeError("FFmpeg compatibility mode is not configured")
    command = [config.ffmpeg_path, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(item.path)]
    for track, target in tracks:
        command.extend([
            "-map", f"0:s:{track}", "-map_metadata", "-1", "-c:s", "webvtt", "-f", "webvtt", str(target),
        ])
    return command


async def extract_film_webvtt(
    item: ResolvedItem,
    config: StereoConfig,
    tracks: list[int],
    semaphore: asyncio.Semaphore | None = None,
    *,
    refresh: bool = False,
    background: bool = True,
) -> dict[int, tuple[str, str | None]]:
    """Make the WebVTT of several tracks of one film in one read; track by track when that fails, or when their clock would move (RESTAMPED_SUFFIXES)."""
    if config.ffmpeg_path is None:
        raise StereoTranscodeError("FFmpeg compatibility mode is not configured")
    if config.subtitle_cache_path is None:
        raise StereoTranscodeError("Subtitle cache is not configured")
    outcome: dict[int, tuple[str, str | None]] = {}
    wanted: list[tuple[int, tuple[str, int, int, int], Path]] = []
    for track in tracks:
        key, path = await asyncio.to_thread(_subtitle_cache_place, item, config, track)
        if path is None:
            raise StereoTranscodeError("Subtitle cache is not configured")
        if not refresh and await asyncio.to_thread(path.is_file):
            outcome[track] = ("cached", None)
            continue
        wanted.append((track, key, path))
    if not wanted:
        return outcome

    async def one_by_one(entries: list[tuple[int, tuple[str, int, int, int], Path]]) -> None:
        for track, key, path in entries:
            if refresh:
                _SUBTITLE_CACHE.pop(key, None)
                await asyncio.to_thread(path.unlink, missing_ok=True)
            try:
                await extract_subtitle_webvtt(item, config, track, 0.0, semaphore, anew=True)
            except StereoTranscodeError as exc:
                outcome[track] = ("failed", str(exc))
                continue
            kept = await asyncio.to_thread(path.is_file)
            outcome[track] = ("generated", None) if kept else ("failed", "Subtitles could not be kept")

    if len(wanted) < 2 or item.path.suffix.lower() in RESTAMPED_SUFFIXES:
        await one_by_one(wanted)
        return outcome

    work = config.subtitle_cache_path / "work" / f"{os.getpid()}-{uuid.uuid4().hex[:12]}"
    targets = [(track, work / f"{track}.vtt") for track, _, _ in wanted]
    failed = False
    acquired = False
    try:
        if semaphore is not None:
            await semaphore.acquire()
            acquired = True
        await asyncio.to_thread(work.mkdir, parents=True, exist_ok=True)
        try:
            returncode, _, stderr = await run_ffmpeg(film_webvtt_command(item, config, targets), _conversion_seconds(config), background=background)
            # A track in another code page comes out of this pass without its unreadable cues, and FFmpeg does not say
            # which track it was.
            failed = returncode != 0 or _INVALID_UTF8 in stderr
        except (OSError, TimeoutError):
            failed = True
        if not failed:
            for (track, key, path), (_, target) in zip(wanted, targets, strict=True):
                # Measured before it is read: empty for a file past the ceiling.
                payload = await asyncio.to_thread(_read_bounded, target, _WEBVTT_MAX_BYTES)
                if not payload.startswith(b"WEBVTT"):
                    outcome[track] = ("failed", "Subtitle conversion failed")
                    continue
                _SUBTITLE_CACHE.pop(key, None)
                problem = await _write_cached_subtitle(
                    path, sanitize_webvtt(payload), _subtitle_file(config.subtitle_cache_path, _subtitle_cache_digest(key, earlier=True)))
                outcome[track] = ("generated", None) if problem is None else ("failed", problem)
    finally:
        if acquired and semaphore is not None:
            semaphore.release()
        await asyncio.to_thread(shutil.rmtree, work, True)
    if failed:
        await one_by_one(wanted)
    return outcome
