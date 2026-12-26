from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

from .config import ThumbnailConfig
from .mediatypes import AUDIO_EXTENSIONS, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS
from .paths import ResolvedItem

LOGGER = logging.getLogger("media_server.thumbnails")

# How long a file that gave no picture is left alone: a week when FFmpeg looked and found none, an hour when the
# disk was too slow to tell.
_NO_PICTURE_SECONDS = {"none": 7 * 24 * 60 * 60, "timeout": 60 * 60}
# One frame out of one file. A healthy disk answers in well under a second.
_FFMPEG_TIMEOUT_SECONDS = 45.0
# An image no larger than this is its own thumbnail.
SMALL_IMAGE_BYTES = 300 * 1024
_unusable_folders: set[Path] = set()
_unusable_programs: set[str] = set()

_SMALLER = "scale='min(960,iw)':'min(960,ih)':force_original_aspect_ratio=decrease"
# The brightness and the colours of an HDR film brought down to an ordinary picture; without it the frame is grey.
_FROM_HDR = (
    "scale=960:960:force_original_aspect_ratio=decrease,zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,"
    "tonemap=mobius:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
)
_HDR_VIDEO = re.compile(rb"Stream [^\n]*Video:[^\n]*(?:smpte2084|arib-std-b67)")


def is_image(item: ResolvedItem) -> bool:
    return item.path.suffix.lower() in IMAGE_EXTENSIONS


def _cache_root(config: ThumbnailConfig) -> Path | None:
    if config.cache_path is None:
        return None
    folder = config.cache_path.expanduser()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        return folder.resolve(strict=True)
    except OSError as exc:
        if folder not in _unusable_folders:
            _unusable_folders.add(folder)
            LOGGER.error(
                "the thumbnail folder cannot be used: %s", exc,
                extra={"event": "thumbnail_folder_unusable", "path": str(folder)},
            )
        return None


def _cache_names(item: ResolvedItem, config: ThumbnailConfig) -> tuple[str, str, str, str]:
    """The picture's name, the two names it had before, and the name of its "there is none" marker.

    The name is made of the file's path, the place the frame is taken from, and
    the file's size and time — so a film replaced by another under the same name
    gets a picture of its own instead of wearing the old one for ever. Pictures
    under the former names are still good, but for the grey ones of HDR films
    (``_adopt_former``), so hardly any has to be made again.
    """
    canonical_media_path = str(item.path.resolve(strict=True))
    before = f"{canonical_media_path}\0{config.seek_seconds}\0{item.size}\0{item.mtime_ns}"
    current, second, first = (
        hashlib.sha1(text.encode("utf-8")).hexdigest() for text in (f"{before}\0colours", before, f"{canonical_media_path}{config.seek_seconds}")
    )
    return f"thumb_{current}.jpg", f"thumb_{second}.jpg", f"thumb_{first}.jpg", f"thumb_{current}.missing"


def _resolved_cache_item(cache_root: Path, name: str) -> ResolvedItem | None:
    try:
        candidate = cache_root.joinpath(name).resolve(strict=True)
        if os.path.commonpath((str(cache_root), str(candidate))) != str(cache_root) or not candidate.is_file():
            return None
        stat = candidate.stat()
    except (OSError, ValueError):
        return None
    if stat.st_size <= 0:
        return None
    return ResolvedItem(
        path=Path(candidate),
        archive_name=name,
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
    )


def cached_thumbnail(item: ResolvedItem, config: ThumbnailConfig) -> ResolvedItem | None:
    """The picture already made for this file, from the configured private cache."""
    cache_root = _cache_root(config)
    if cache_root is None:
        return None
    try:
        return _resolved_cache_item(cache_root, _cache_names(item, config)[0])
    except OSError:
        return None


def _former_thumbnail(item: ResolvedItem, config: ThumbnailConfig, cache_root: Path) -> ResolvedItem | None:
    """The picture made for this file under one of its former names."""
    _current, second, first, _missing = _cache_names(item, config)
    if (resolved := _resolved_cache_item(cache_root, second)) is not None:
        return resolved
    # The first name knew only the path: right for as long as the file has not been touched since.
    resolved = _resolved_cache_item(cache_root, first)
    return resolved if resolved is not None and resolved.mtime_ns >= item.mtime_ns else None


def _adopt_former(former: ResolvedItem, target: Path) -> ResolvedItem | None:
    try:
        os.replace(former.path, target)
    except OSError:
        return former
    return _resolved_cache_item(target.parent, target.name)


def _known_to_have_none(cache_root: Path, name: str, ffmpeg_path: str) -> bool:
    """Whether this very FFmpeg has lately looked into the file and come back without a picture."""
    try:
        marker = cache_root.joinpath(name)
        why, _, program = marker.read_text(encoding="utf-8").partition("\n")
        return program == ffmpeg_path and time.time() - marker.stat().st_mtime <= _NO_PICTURE_SECONDS[why]
    except (OSError, ValueError, KeyError):
        return False


def _seek_attempts(item: ResolvedItem, config: ThumbnailConfig) -> tuple[int | None, ...]:
    """Where to look for a frame, in order; ``None`` is "no seeking" (an image, or a track's embedded cover).

    The configured place first — two minutes in is past the studio logos — and
    then nearer the start: a clip shorter than that has no frame there at all,
    and twenty catalogued videos never got a picture because the only place
    asked was beyond their end.
    """
    suffix = item.path.suffix.lower()
    if suffix in VIDEO_EXTENSIONS:
        attempts: list[int | None] = []
        for seconds in (config.seek_seconds, config.seek_seconds // 10, 1, 0):
            if seconds >= 0 and seconds not in attempts:
                attempts.append(seconds)
        return tuple(attempts)
    if suffix in AUDIO_EXTENSIONS or suffix in IMAGE_EXTENSIONS:
        return (None,)
    return ()


def _thumbnail_command(item: ResolvedItem, ffmpeg_path: str, target: Path, seek_seconds: int | None, picture_filter: str) -> list[str]:
    command = [ffmpeg_path, "-nostdin", "-hide_banner", "-loglevel", "error"]
    if seek_seconds is not None:
        command.extend(["-ss", str(seek_seconds)])
    # A "%" in the name of an image is a letter of it and not the number of a frame; these two kinds are read by name anyway.
    if is_image(item) and "%" in item.path.name and item.path.suffix.lower() not in {".avif", ".gif"}:
        command.extend(["-f", "image2", "-pattern_type", "none"])
    command.extend(["-i", str(item.path)])
    if seek_seconds is None:
        # A track: the picture is the cover stored in the file, if it has one.
        command.extend(["-map", "0:v:0"])
    command.extend([
        "-frames:v",
        "1",
        "-vf",
        picture_filter,
        "-q:v",
        "4",
        "-y",
        str(target),
    ])
    return command


async def _run(command: list[str]) -> bool:
    """Whether FFmpeg finished and said it succeeded. ``TimeoutError`` when it had to be stopped."""
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        return await asyncio.wait_for(process.wait(), timeout=_FFMPEG_TIMEOUT_SECONDS) == 0
    except TimeoutError:
        process.kill()
        await process.wait()
        raise


async def _is_hdr(item: ResolvedItem, ffmpeg_path: str) -> bool:
    if item.path.suffix.lower() not in VIDEO_EXTENSIONS:
        return False
    process = await asyncio.create_subprocess_exec(
        ffmpeg_path, "-nostdin", "-hide_banner", "-i", str(item.path),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        _, said = await asyncio.wait_for(process.communicate(), timeout=_FFMPEG_TIMEOUT_SECONDS)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise
    return _HDR_VIDEO.search(said) is not None


async def generate_thumbnail(
    item: ResolvedItem,
    config: ThumbnailConfig,
    ffmpeg_path: str | None,
    semaphore: asyncio.Semaphore,
) -> ResolvedItem | None:
    """Lazily extract embedded audio art, a video frame or a smaller copy of an image into the private cache.

    Nothing here ever removes a picture: the cache grows with the library, and
    what belongs to files that are gone is cleared by ``media-server
    cache-prune`` (maintenance.py).

    Every look at the cache resolves and stats paths — the film's among them — so
    it happens in a thread: on a network share each one is a round trip the event
    loop would otherwise sit through.
    """
    existing = await asyncio.to_thread(cached_thumbnail, item, config)
    if existing is not None:
        return existing
    cache_root = await asyncio.to_thread(_cache_root, config)
    if cache_root is None:
        return None
    try:
        primary_name, *former_names, negative_name = await asyncio.to_thread(_cache_names, item, config)
        if ffmpeg_path is None:
            return await asyncio.to_thread(_former_thumbnail, item, config, cache_root)
    except OSError:
        return None
    if await asyncio.to_thread(_known_to_have_none, cache_root, negative_name, ffmpeg_path):
        return None
    attempts = _seek_attempts(item, config)
    if not attempts:
        return None

    async with semaphore:
        existing = await asyncio.to_thread(cached_thumbnail, item, config)
        if existing is not None:
            return existing
        if await asyncio.to_thread(_known_to_have_none, cache_root, negative_name, ffmpeg_path):
            return None
        target = cache_root.joinpath(primary_name)
        temporary = cache_root.joinpath(f".{primary_name}.{uuid.uuid4().hex}.tmp.jpg")
        why = "none"
        try:
            hdr = await _is_hdr(item, ffmpeg_path)
            former = None if hdr else await asyncio.to_thread(_former_thumbnail, item, config, cache_root)
            if former is not None:
                return await asyncio.to_thread(_adopt_former, former, target)
            # An FFmpeg without zscale takes the frame as it is, which is better than none.
            for picture_filter in (_FROM_HDR, _SMALLER) if hdr else (_SMALLER,):
                for seek_seconds in attempts:
                    if await _run(_thumbnail_command(item, ffmpeg_path, temporary, seek_seconds, picture_filter)):
                        stored = await asyncio.to_thread(_store_thumbnail, cache_root, temporary, target, (*former_names, negative_name))
                        if stored is not None:
                            return stored
        except TimeoutError:
            # A file that could not give one frame in the time allowed will not
            # give it nearer the start either; the slot is wanted by the next.
            why = "timeout"
        except OSError as exc:
            # FFmpeg itself did not start: that says nothing about the file.
            if ffmpeg_path not in _unusable_programs:
                _unusable_programs.add(ffmpeg_path)
                LOGGER.warning("no pictures: FFmpeg does not start: %s", exc, extra={"event": "thumbnail_ffmpeg_unusable", "path": ffmpeg_path})
            return None
        finally:
            # Synchronous on purpose: the private cache is local, and a cleanup that
            # awaits can be cancelled before it runs.
            temporary.unlink(missing_ok=True)
        await asyncio.to_thread(_mark_missing, cache_root, negative_name, why, ffmpeg_path)
        return None


def _store_thumbnail(cache_root: Path, temporary: Path, target: Path, outdated: tuple[str, ...]) -> ResolvedItem | None:
    if not temporary.is_file() or temporary.stat().st_size <= 0:
        return None
    os.replace(temporary, target)
    for name in outdated:
        cache_root.joinpath(name).unlink(missing_ok=True)
    return _resolved_cache_item(cache_root, target.name)


def _mark_missing(cache_root: Path, negative_name: str, why: str, ffmpeg_path: str) -> None:
    with contextlib.suppress(OSError):
        cache_root.joinpath(negative_name).write_text(f"{why}\n{ffmpeg_path}", encoding="utf-8")
