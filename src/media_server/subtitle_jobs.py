from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

from .config import AppConfig
from .database import connect_rows
from .ffmpeg_process import StereoTranscodeError
from .media_info import probe_media_info_patiently
from .paths import PathAccessError, ResolvedItem, resolve_item
from .security import GrantItem
from .sidecars import external_subtitle_path
from .subtitle_pictures import (
    _PICTURE_RENDER_VERSION,
    _RESTAMPED_RENDER_VERSION,
    RENDER_SLOTS,
    render_film_pictures,
    sweep_stale_work,
)
from .webvtt import (
    WEBVTT_VERSION,
    extract_film_webvtt,
    extract_subtitle_webvtt,
    invalidate_subtitle_cache,
    subtitle_cache_file,
)

# Bumping this discards the record and walks everything again, which is what should happen if what "done" means ever
# changes.
_STATE_VERSION = f"3/{_PICTURE_RENDER_VERSION}/{_RESTAMPED_RENDER_VERSION}/{WEBVTT_VERSION}"

# How often the record is written out.
_STATE_EVERY = 25

# Films in flight at once: one being read while the one before it is drawn.
_FILMS_IN_FLIGHT = 2

# How many of a run's failures its status keeps: the latest few, enough to see
# what kind of trouble it is. Every one of them is in the service log.
_RECENT_FAILURES = 10

LOGGER = logging.getLogger("media_server.subtitle_jobs")


def _failed(
    status: MutableMapping[str, Any],
    film: str,
    state: str,
    reason: str | None,
    *,
    track: int | None = None,
    codec: str | None = None,
    exc_info: bool = False,
) -> None:
    """Count one failure, keep it among the latest, and log it: one line per film or track."""
    status["errors"] = int(status.get("errors", 0)) + 1
    root, _, relative_path = film.partition("/")
    entry = {
        "path": film, "track": track, "codec": codec, "state": state,
        "reason": (reason or "no reason given")[:300],
    }
    recent = status.setdefault("recent_failures", [])
    recent.append(entry)
    del recent[:-_RECENT_FAILURES]
    LOGGER.warning(
        "subtitle cache: %s failed",
        "film" if track is None else "track",
        extra={
            "event": "subtitle_cache_failure",
            "root": root,
            "path": relative_path,
            "track": track,
            "codec": codec,
            "state": state,
            "reason": entry["reason"],
        },
        exc_info=exc_info,
    )


def _catalog_videos(config: AppConfig, root_slug: str | None, item_ids: list[int]) -> list[tuple[str, str]]:
    connection = connect_rows(config.database)
    try:
        where = ["mi.media_kind = 'video'", "mi.deleted_at IS NULL", "mi.catalog_status = 'ready'", "mr.is_enabled = 1"]
        params: list[Any] = []
        if root_slug is not None:
            where.append("mr.slug = %s")
            params.append(root_slug)
        if item_ids:
            where.append("mi.id IN (" + ",".join(["%s"] * len(item_ids)) + ")")
            params.extend(item_ids)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT mr.slug, mi.relative_path FROM media_items mi "
                "INNER JOIN media_roots mr ON mr.id = mi.root_id WHERE " + " AND ".join(where) + " ORDER BY mi.id",
                params,
            )
            return [(str(row["slug"]), str(row["relative_path"])) for row in cursor.fetchall()]
    finally:
        connection.close()


def _resolved(config: AppConfig, root_slug: str, relative_path: str) -> ResolvedItem | None:
    """A catalogued film on the disk, by the same rules every transfer goes by (paths.resolve_item)."""
    try:
        return resolve_item(GrantItem(root=root_slug, path=relative_path), config.roots)
    except PathAccessError:
        return None


def _state_path(config: AppConfig) -> Path:
    return Path(config.stereo.subtitle_cache_path) / "warm-state.json"


def _load_state(config: AppConfig) -> dict[str, str]:
    """Which films have already been walked, and what they looked like at the time."""
    try:
        raw = json.loads(_state_path(config).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict) or raw.get("version") != _STATE_VERSION:
        return {}
    done = raw.get("done")
    return {str(k): str(v) for k, v in done.items()} if isinstance(done, dict) else {}


def _save_state(config: AppConfig, done: dict[str, str]) -> None:
    path = _state_path(config)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written beside the target and moved into place, so a service killed
        # mid-write leaves the previous record rather than half of a new one.
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps({"version": _STATE_VERSION, "done": done}, separators=(",", ":")),
            encoding="utf-8",
        )
        temporary.replace(path)
    except OSError:
        # A record that cannot be written costs time on the next run, nothing more.
        pass


def _fingerprint(item: ResolvedItem) -> str:
    """Enough of a film's identity to notice it was replaced or re-muxed."""
    return f"{item.size}:{item.mtime_ns}"


async def _warm_text(
    item: ResolvedItem,
    info: dict[str, Any],
    config: AppConfig,
    status: MutableMapping[str, Any],
    semaphore: asyncio.Semaphore,
    refresh: bool,
    film: str = "",
) -> int:
    """Convert the film's text tracks; how many failed."""
    failed = 0
    tracks = [track for track in info.get("subtitle_tracks", []) if track.get("supported") and not track.get("image")]
    embedded = [int(track["index"]) for track in tracks if track.get("source") != "external"]
    codecs = {int(track["index"]): str(track.get("codec")) for track in tracks}
    if embedded:
        outcomes = await extract_film_webvtt(item, config.stereo, embedded, semaphore, refresh=refresh)
        for index, (state, reason) in outcomes.items():
            if state == "cached":
                status["cached_tracks"] += 1
            elif state == "generated":
                status["generated_tracks"] += 1
            else:
                _failed(status, film, state, reason, track=index, codec=codecs.get(index))
                failed += 1
    # What a MicroDVD sidecar's frames are counted in, when it does not say itself.
    frame_rate = info.get("video_frame_rate")
    for track in tracks:
        if track.get("source") != "external":
            continue
        index = int(track["index"])
        try:
            sidecar = await asyncio.to_thread(external_subtitle_path, item, info, index)
            cache_path = await asyncio.to_thread(
                subtitle_cache_file, item, config.stereo, index, sidecar, frame_rate
            )
            if cache_path is not None and not refresh and await asyncio.to_thread(cache_path.is_file):
                status["cached_tracks"] += 1
                continue
            if refresh and cache_path is not None:
                await invalidate_subtitle_cache(item, config.stereo, index, sidecar, frame_rate)
            await extract_subtitle_webvtt(item, config.stereo, index, 0.0, semaphore, sidecar, frame_rate)
            status["generated_tracks"] += 1
        except StereoTranscodeError as exc:
            _failed(status, film, "failed", str(exc), track=index, codec=codecs.get(index))
            failed += 1
    return failed


async def _warm_pictures(
    item: ResolvedItem,
    info: dict[str, Any],
    config: AppConfig,
    status: MutableMapping[str, Any],
    semaphore: asyncio.Semaphore,
    renders: asyncio.Semaphore,
    refresh: bool,
    film: str = "",
) -> int:
    """Render the film's picture tracks — one read for all of them; how many failed."""
    pictures = [track for track in info.get("subtitle_tracks", []) if track.get("image")]
    if not pictures:
        return 0
    width, height = info.get("video_width"), info.get("video_height")
    video_size = (int(width), int(height)) if width and height else None
    results = await render_film_pictures(
        item, config.stereo, pictures, video_size,
        disk=semaphore, renders=renders, refresh=refresh, background=True,
    )
    codecs = {int(track["index"]): str(track.get("codec")) for track in pictures}
    failed = 0
    for index, result in results.items():
        if result.state == "cached":
            status["cached_tracks"] += 1
        elif result.state == "rendered":
            status["picture_tracks"] = status.get("picture_tracks", 0) + 1
            status["generated_tracks"] += 1
        elif result.state == "empty":
            # Nothing in it to draw — an empty slot, not a failure, so the film
            # can still be recorded as done.
            status["empty_tracks"] = status.get("empty_tracks", 0) + 1
        else:
            # One track that failed used to end the whole film: every track after it went unrendered, run after run.
            _failed(status, film, result.state, result.error, track=index, codec=codecs.get(index))
            failed += 1
    return failed


async def warm_subtitle_cache(
    config: AppConfig,
    status: MutableMapping[str, Any],
    semaphore: asyncio.Semaphore,
    *,
    root_slug: str | None,
    item_ids: list[int],
    refresh: bool,
    renders: asyncio.Semaphore | None = None,
) -> None:
    """Walk the films and fill the subtitle cache, reading each film once."""
    rows = await asyncio.to_thread(_catalog_videos, config, root_slug, item_ids)
    done = await asyncio.to_thread(_load_state, config)
    if refresh:
        # Do these again; what is known of the other films stays.
        for root, relative_path in rows:
            done.pop(f"{root}/{relative_path}", None)
    status.update(
        total_files=len(rows), processed_files=0, generated_tracks=0, cached_tracks=0, errors=0,
        skipped_files=0, picture_tracks=0, empty_tracks=0, recent_failures=[],
    )
    await asyncio.to_thread(sweep_stale_work, config.stereo)
    drawing = renders if renders is not None else asyncio.Semaphore(RENDER_SLOTS)
    since_save = 0

    async def one_film(root: str, relative_path: str) -> None:
        nonlocal since_save
        key = f"{root}/{relative_path}"
        try:
            item = await asyncio.to_thread(_resolved, config, root, relative_path)
            if item is None:
                # Catalogued, and gone from the disk since (or never a plain
                # file): a scan of its root retires it.
                _failed(status, key, "missing", "not on disk at its catalogued path")
                return
            if done.get(key) == _fingerprint(item):
                # Already walked, and the file has not moved since. No ffprobe.
                status["skipped_files"] += 1
                return
            status["current_file"] = item.archive_name
            try:
                async with semaphore:
                    info, problem = await probe_media_info_patiently(item, config.stereo)
                if problem is not None:
                    # Nothing embedded is known, so nothing embedded is converted — which used to pass for a film with
                    # nothing in it.
                    _failed(status, key, "probe_failed", problem)
                failed = await _warm_text(item, info, config, status, semaphore, refresh, key)
                failed += await _warm_pictures(item, info, config, status, semaphore, drawing, refresh, key)
                # Only a film that got all the way through is recorded as done.
                if failed == 0 and problem is None:
                    done[key] = _fingerprint(item)
                    since_save += 1
                    if since_save >= _STATE_EVERY:
                        since_save = 0
                        # A copy: the other film in flight may add to the record
                        # while this one is being written out.
                        await asyncio.to_thread(_save_state, config, dict(done))
            except Exception as exc:
                _failed(status, key, "error", f"{type(exc).__name__}: {exc}", exc_info=True)
        finally:
            status["processed_files"] += 1

    in_flight = asyncio.Semaphore(_FILMS_IN_FLIGHT)
    running: set[asyncio.Task[None]] = set()
    try:
        for root, relative_path in rows:
            await in_flight.acquire()
            task = asyncio.create_task(one_film(root, relative_path))
            running.add(task)
            task.add_done_callback(running.discard)
            task.add_done_callback(lambda _finished: in_flight.release())
        if running:
            await asyncio.gather(*running)
    except BaseException:
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        raise
    await asyncio.to_thread(_save_state, config, dict(done))
    status.update(state="completed", current_file="", finished=True)
