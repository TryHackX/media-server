from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import hmac
import itertools
import logging
import math
import re
import time
from collections.abc import Callable, Mapping
from concurrent.futures import Executor
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import anyio
import pymysql
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__
from .audio import AudioError, playable_audio
from .catalog import scan_catalog
from .config import PROJECT_ROOT, AppConfig
from .database import load_archive_manifest
from .disks import DiskSilentError, disk_pools, on_disk
from .mediatypes import AUDIO_EXTENSIONS, mime_type_for
from .metadata_worker import run_metadata_worker
from .observability import RuntimeMetrics, sanitize_route
from .paths import PathAccessError, ResolvedItem, resolve_available, resolve_grant
from .probe import ffprobe_for
from .ranges import ByteRangeError, if_range_matches, make_etag, parse_single_range
from .refusals import refusal_page
from .security import MAX_TOKEN_BYTES, TokenError, TransferGrant, manifest_items, open_grant
from .stats import StatsSampler, summarise, thinned
from .stereo import (
    AUDIO_PROFILE_NAMES,
    VIDEO_PROFILE_NAMES,
    CompatibleProcessRegistry,
    StereoTranscodeError,
    compatible_media_chunks,
    copies_video,
    extract_subtitle_webvtt,
    find_external_subtitle,
    probe_media_info,
    resolve_seek_plan,
)
from .streaming import content_disposition, file_chunks, last_modified
from .subtitle_jobs import warm_subtitle_cache
from .subtitle_pictures import (
    EmptySubtitleTrack,
    find_picture_track,
    picture_frame_file,
    render_subtitle_pictures,
)
from .thumbnails import SMALL_IMAGE_BYTES, cached_thumbnail, generate_thumbnail, is_image
from .title_worker import lookups_stopped, run_title_lookups
from .zipstream import async_zip_chunks

LOGGER = logging.getLogger("media_server.transfer")
_SECURITY_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)


class _SecurityAndMetricsMiddleware:
    """Pure ASGI middleware that preserves disconnect events for streamed responses."""

    def __init__(self, app: ASGIApp, metrics: RuntimeMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.monotonic()
        route = sanitize_route(str(scope.get("path", "")))
        method = str(scope.get("method", "GET"))
        status = 500

        async def send_with_headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers.extend((name, value) for name, value in _SECURITY_HEADERS if name not in present)
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except asyncio.CancelledError:
            self.metrics.record_request(499)
            LOGGER.warning(
                "request cancelled",
                extra={"event": "request_cancelled", "method": method, "route": route, "status": 499},
            )
            raise
        except Exception:
            self.metrics.record_request(500)
            LOGGER.exception(
                "request failed",
                extra={"event": "request_failed", "method": method, "route": route, "status": 500},
            )
            raise
        self.metrics.record_request(status)
        LOGGER.info(
            "request complete",
            extra={
                "event": "request_complete",
                "method": method,
                "route": route,
                "status": status,
                "duration_ms": round((time.monotonic() - started) * 1000, 3),
            },
        )




class _SubjectStreamRegistry:
    """Track distinct compatibility streams per token subject.

    A stream is one player session identified by its client-chosen stream_id;
    a seek re-uses the same stream_id and must not count twice. Entries are
    pruned lazily against the process registry, so an abandoned stream frees
    its slot as soon as its generation is superseded or reaped.
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._streams: dict[str, dict[str, int]] = {}

    async def try_claim(
        self,
        subject: str,
        stream_id: str,
        generation: int,
        limit: int,
        process_registry,
    ) -> bool:
        async with self._lock:
            streams = self._streams.setdefault(subject, {})
            for other_id, other_generation in list(streams.items()):
                if other_id == stream_id:
                    continue
                if not await process_registry.is_current(other_id, other_generation):
                    del streams[other_id]
            others = sum(1 for other_id in streams if other_id != stream_id)
            if limit > 0 and others >= limit:
                if not streams:
                    del self._streams[subject]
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


class _SubjectDownloadRegistry:
    """Count in-flight downloads (attachment files and archives) per token subject.

    The cap travels in the grant (``max_downloads``), so the transfer service can
    enforce a per-account ceiling on simultaneous downloads — protecting the
    uplink from download managers opening many segments — without a database.
    Inline playback is deliberately not counted. Single-threaded asyncio, no
    awaits inside, so no lock is needed.
    """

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

    def active(self, subject: str) -> int:
        return self._active.get(subject, 0)


class _TransferLease:
    def __init__(self, semaphore: asyncio.Semaphore, on_release: Callable[[], None] | None = None) -> None:
        self._semaphore = semaphore
        self._on_release = on_release
        self._released = False

    def give_back(self) -> None:
        """Only the first call does anything."""
        if self._released:
            return
        self._released = True
        self._semaphore.release()
        if self._on_release is not None:
            self._on_release()

    async def release(self) -> None:
        self.give_back()


async def _lease(
    semaphore: asyncio.Semaphore,
    timeout: float,
    on_release: Callable[[], None] | None = None,
) -> _TransferLease:
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=timeout)
    except BaseException as exc:
        if on_release is not None:
            on_release()
        if isinstance(exc, TimeoutError):
            raise HTTPException(status_code=503, detail="Serwer transferowy jest zajęty") from exc
        raise
    return _TransferLease(semaphore, on_release)


def _counted_as(subject: str) -> str:
    """Whoever came by a guest link is counted with every other guest, whichever link it was: together they are one account."""
    return "link:" if subject.startswith("link:") else subject


def _download_slot(
    registry: _SubjectDownloadRegistry, grant: TransferGrant, limit: int
) -> Callable[[], None] | None:
    """Claim a per-subject download slot for an attachment grant, or raise 429.

    Returns the release callback to attach to the transfer lease, or None when
    there is nobody to count (inline playback, diagnostic tokens). A group with
    no cap of its own has ``limit``.
    """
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


def _inline_slot(
    registry: _SubjectDownloadRegistry, grant: TransferGrant, limit: int
) -> Callable[[], None] | None:
    """Claim one of an account's places among the files being played, or raise 429.

    A playback grant is good for its whole life and for any number of
    connections, and nothing counted them: one account — one browser with a few
    tabs, or one script — could hold every transfer slot the server has, and
    everybody else's film answered "busy". ``limit`` leaves room for the others
    (``_inline_ceiling``). Downloads have a cap of their own, sealed into the
    grant; a grant without a subject (a diagnostic token) is not counted.
    """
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


def _inline_ceiling(max_concurrent_transfers: int) -> int:
    """How many files one account may be playing at once: all but two of the slots, and never under two."""
    return max(2, max_concurrent_transfers - 2)


# How many thumbnails are sent at once. They are small and a page asks for
# dozens together, so they have a queue of their own: behind eight films being
# played they used to wait ten seconds and then come back as "busy".
_THUMBNAIL_TRANSFERS = 16

# How long a picture-subtitle track that failed to render is answered "failed"
# before a request may start the work again. A track that turned out empty is
# empty for as long as the file is what it was, which the key already says.
_PICTURE_RETRY_SECONDS = 15 * 60
_PICTURE_FAILURES_KEPT = 2000


def _internal_key_matches(supplied: str, config: AppConfig) -> bool:
    """Compare the internal key as bytes.

    ``hmac.compare_digest`` refuses two ``str`` values unless both are pure ASCII,
    so a header carrying any other character raised ``TypeError`` and the caller
    got a 500 instead of a plain 403. Header values arrive decoded as Latin-1,
    which makes encoding them back exact.
    """
    return hmac.compare_digest(
        supplied.encode("latin-1", errors="replace"),
        _internal_api_key(config).encode("latin-1", errors="replace"),
    )


def _internal_api_key(config: AppConfig) -> str:
    """Bearer secret for the internal job endpoints.

    Derived from the transfer key rather than being the key itself, so a leak of
    the ``x-media-internal-key`` header (a proxy debug log, a captured request)
    never yields the ability to forge transfer tokens. The PHP bridge derives it
    identically.
    """
    return hashlib.sha256(b"tryhackx-internal-api:" + config.security.transfer_key).hexdigest()


def _open_token(token: str, config: AppConfig, *, resuming: bool = False) -> TransferGrant:
    try:
        return open_grant(
            token,
            key=config.security.transfer_key,
            clock_skew_seconds=config.security.clock_skew_seconds,
            resuming=resuming,
        )
    except TokenError as exc:
        raise HTTPException(status_code=403, detail="Nieprawidłowe lub wygasłe uprawnienie") from exc


def _goes_on(request: Request, etag: str, size: int) -> bool:
    """Whether a browser takes up a download where it broke: nobody else knows the mark of the file it was given."""
    try:
        wanted = parse_single_range(request.headers.get("range"), size)
    except ByteRangeError:
        return False
    return wanted is not None and wanted[0] > 0 and request.headers.get("if-range") == etag


def _require_use(grant: TransferGrant, kind: str, *uses: str, detail: str = "Invalid grant type") -> None:
    """Refuse a grant issued for something other than this route.

    The kind alone said too little: every playback grant is a ``file`` grant, so
    a thumbnail's token or a guest link's opened transcoding and subtitle
    rendering — for an account without compatibility mode, too, and without the
    stream cap that only a compatibility grant carries.
    """
    if grant.kind != kind or not grant.allows(*uses):
        raise HTTPException(status_code=403, detail=detail)


async def _with_stored_manifest(app: FastAPI, grant: TransferGrant) -> TransferGrant:
    """An archive grant with its entries, read from ``archive_manifests`` when the token names a list.

    The bridge keeps a large archive's file list in the database (a token holding
    every path stopped fitting at about 270 files) and seals its key, digest and
    length; ``manifest_items`` serves the stored list only if all three agree.
    """
    if grant.manifest is None:
        return grant
    try:
        data = await run_in_threadpool(app.state.archive_manifest_loader, grant.manifest.id)
    except Exception as exc:
        LOGGER.warning("archive manifest unavailable", extra={"event": "archive_manifest_failed"})
        raise HTTPException(status_code=503, detail="Lista plików archiwum jest chwilowo niedostępna") from exc
    if data is None:
        raise HTTPException(status_code=403, detail="Nieprawidłowe lub wygasłe uprawnienie")
    try:
        items = manifest_items(data, grant.manifest)
    except TokenError as exc:
        raise HTTPException(status_code=403, detail="Nieprawidłowe lub wygasłe uprawnienie") from exc
    return dataclasses.replace(grant, items=items)


async def _resolve(grant: TransferGrant, config: AppConfig, disks: Mapping[str, Executor]) -> ResolvedItem:
    """The file a grant names, checked on its disk — by the disk's own threads (disks.py)."""
    disk = disks.get(grant.items[0].root)
    try:
        item = (await on_disk(disk, resolve_grant, grant, config.roots))[0]
    except PathAccessError as exc:
        raise HTTPException(status_code=404, detail="Plik jest niedostępny") from exc
    return dataclasses.replace(item, disk=disk)


async def _resolve_archive(
    grant: TransferGrant, config: AppConfig, disks: Mapping[str, Executor]
) -> tuple[tuple[ResolvedItem, ...], tuple[str, ...]]:
    """An archive's files that are on the disk, and the names of those that are gone — in a thread, too.

    One catalogued file deleted since the last scan used to refuse the whole
    archive. It is left out now and named; only an archive with nothing left in
    it is still a 404.
    """
    entries: tuple[ResolvedItem, ...] = ()
    missing: tuple[str, ...] = ()
    try:
        for root, items in itertools.groupby(grant.items, key=lambda item: item.root):
            # Thousands of files on a share take as long as they take.
            found, gone = await on_disk(
                disks.get(root), resolve_available, dataclasses.replace(grant, items=tuple(items)), config.roots, limited=False
            )
            entries, missing = entries + found, missing + gone
    except PathAccessError as exc:
        raise HTTPException(status_code=404, detail="Plik jest niedostępny") from exc
    if not entries:
        raise HTTPException(status_code=404, detail="Plik jest niedostępny")
    return entries, missing


# How long /health/ready waits for one root before calling it unavailable. A
# share that has stopped answering blocks the thread that asked; the answer must
# not wait with it.
_READY_TIMEOUT_SECONDS = 5.0


def _root_ready(path) -> bool:
    try:
        return path.resolve(strict=True).is_dir()
    except OSError:
        return False


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    values = {part.strip() for part in header.split(",")}
    return "*" in values or etag in values


async def _leased_file_body(
    item: ResolvedItem,
    start: int,
    end: int,
    chunk_size: int,
    lease: _TransferLease,
    metrics: RuntimeMetrics,
    thumbnail: bool = False,
):
    outcome = "cancelled"
    bytes_streamed = 0
    if thumbnail:
        metrics.thumbnails_sent += 1
    else:
        metrics.start_transfer()
    try:
        async for chunk in file_chunks(item.path, start=start, end=end, chunk_size=chunk_size, disk=item.disk):
            bytes_streamed += len(chunk)
            metrics.add_bytes(len(chunk))
            yield chunk
        outcome = "completed"
    except (asyncio.CancelledError, GeneratorExit):
        raise
    except BaseException:
        outcome = "failed"
        LOGGER.exception(
            "file transfer failed",
            extra={"event": "transfer_failed", "transfer_kind": "file", "bytes_streamed": bytes_streamed},
        )
        raise
    finally:
        if not thumbnail:
            metrics.finish_transfer(outcome)
        LOGGER.info(
            "file transfer finished",
            extra={
                "event": "transfer_finished",
                "transfer_kind": "file",
                "outcome": outcome,
                "bytes_streamed": bytes_streamed,
            },
        )
        await lease.release()


async def _leased_zip_body(
    entries: tuple[ResolvedItem, ...],
    lease: _TransferLease,
    metrics: RuntimeMetrics,
    missing: tuple[str, ...] = (),
):
    outcome = "cancelled"
    bytes_streamed = 0
    metrics.start_transfer()
    try:
        async for chunk in async_zip_chunks(entries, missing):
            bytes_streamed += len(chunk)
            metrics.add_bytes(len(chunk))
            yield chunk
        outcome = "completed"
    except (asyncio.CancelledError, GeneratorExit):
        raise
    except BaseException:
        outcome = "failed"
        LOGGER.exception(
            "archive transfer failed",
            extra={"event": "transfer_failed", "transfer_kind": "archive", "bytes_streamed": bytes_streamed},
        )
        raise
    finally:
        metrics.finish_transfer(outcome)
        LOGGER.info(
            "archive transfer finished",
            extra={
                "event": "transfer_finished",
                "transfer_kind": "archive",
                "outcome": outcome,
                "bytes_streamed": bytes_streamed,
            },
        )
        await lease.release()


async def _watch_compatible_disconnect(
    request: Request,
    process_registry: CompatibleProcessRegistry,
    stream_id: str,
    stream_generation: int,
) -> None:
    """Reap a compatibility stream whose viewer vanished.

    The body generator spends most of its life suspended inside ``yield`` while
    the server drains the socket, so it cannot notice a disconnect by itself. If
    nobody reclaims the slot here, an abandoned tab keeps FFmpeg and its transfer
    lease alive until the multi-hour timeout and later viewers are refused.
    """
    while True:
        message = await request.receive()
        if message["type"] == "http.disconnect":
            if stream_id and await process_registry.is_current(stream_id, stream_generation):
                await process_registry.retire(stream_id)
            return


async def _leased_compatible_body(
    body,
    lease: _TransferLease,
    metrics: RuntimeMetrics,
    request: Request,
    process_registry: CompatibleProcessRegistry,
    stream_id: str,
    stream_generation: int,
    subject_streams: _SubjectStreamRegistry | None = None,
    subject: str = "",
):
    outcome = "cancelled"
    bytes_streamed = 0
    metrics.start_transfer()
    # A single reader owns ``receive`` for the life of the response.
    watchdog = asyncio.create_task(
        _watch_compatible_disconnect(request, process_registry, stream_id, stream_generation)
    )
    try:
        async for chunk in body:
            bytes_streamed += len(chunk)
            metrics.add_bytes(len(chunk))
            yield chunk
        else:
            outcome = "completed"
    except (asyncio.CancelledError, GeneratorExit):
        raise
    except BaseException:
        # Raised on: the connection has to break off, or the player takes a dead FFmpeg for the end of the film.
        outcome = "failed"
        LOGGER.exception(
            "compatible media stream failed",
            extra={"event": "transfer_failed", "transfer_kind": "compatible", "bytes_streamed": bytes_streamed},
        )
        raise
    finally:
        # Plain bookkeeping first: nothing that follows can keep the counter up.
        metrics.finish_transfer(outcome)
        LOGGER.info(
            "compatible media stream finished",
            extra={
                "event": "transfer_finished",
                "transfer_kind": "compatible",
                "outcome": outcome,
                "bytes_streamed": bytes_streamed,
            },
        )
        # Starlette ends this response on disconnect by cancelling it through an
        # anyio cancel scope, and anyio cancels every later ``await`` in that scope
        # too. Unshielded, this cleanup stopped at its first line: FFmpeg ran on,
        # and the transfer slot and the account's stream stayed taken.
        with anyio.CancelScope(shield=True):
            try:
                if not watchdog.done():
                    watchdog.cancel()
                await asyncio.gather(watchdog, return_exceptions=True)
                close = getattr(body, "aclose", None)
                if close is not None:
                    await close()
            finally:
                await _release_compatible_stream(
                    lease, process_registry, stream_id, stream_generation, subject_streams, subject
                )


async def _release_compatible_stream(
    lease: _TransferLease,
    process_registry: CompatibleProcessRegistry,
    stream_id: str,
    stream_generation: int,
    subject_streams: _SubjectStreamRegistry | None,
    subject: str,
) -> None:
    """Give back what one compatibility response held. Calling it twice is harmless."""
    if stream_id:
        await process_registry.discard_lease(stream_id, stream_generation, lease)
    if subject_streams is not None:
        await subject_streams.release(subject, stream_id, stream_generation)
    await lease.release()


def create_app(config: AppConfig) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        # The diary starts with the service and stops with it. Sampling happens
        # off the event loop: one walk of the thumbnail cache takes seconds, and
        # a request being served must not wait behind it.
        async def record_stats() -> None:
            sampler = application.state.stats_sampler
            while True:
                await asyncio.sleep(sampler.interval_seconds)
                try:
                    snapshot = application.state.metrics.snapshot(
                        max_concurrent_transfers=config.transfer.max_concurrent_transfers
                    )
                    row = await asyncio.to_thread(sampler.sample, snapshot)
                    await asyncio.to_thread(sampler.append, row)
                except Exception:  # noqa: BLE001 - a diary must not stop the server
                    LOGGER.warning("stats sample failed", exc_info=True)

        stats_task = asyncio.create_task(record_stats(), name="stats-sampler")
        application.state.stats_task = stats_task
        yield
        stats_task.cancel()
        await asyncio.gather(stats_task, return_exceptions=True)
        subtitle_task = application.state.subtitle_cache_task
        if subtitle_task is not None and not subtitle_task.done():
            subtitle_task.cancel()
            await asyncio.gather(subtitle_task, return_exceptions=True)
        # A render owns an FFmpeg process and a directory of pictures; left to
        # itself on shutdown it would leave both behind.
        reading = [task for task in application.state.picture_jobs.values() if not task.done()]
        for task in reading:
            task.cancel()
        if reading:
            await asyncio.gather(*reading, return_exceptions=True)
        await application.state.compatible_processes.close_all()
        for disk in application.state.disks.values():
            disk.shutdown(wait=False, cancel_futures=True)
        LOGGER.info("service stopped", extra={"event": "service_stopped"})

    app = FastAPI(
        title="TryHackX Media Transfer",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.disks = disk_pools(config.roots)
    app.state.transfer_semaphore = asyncio.Semaphore(config.transfer.max_concurrent_transfers)
    # Files being saved, single or as an archive: whoever watches always has two places left.
    app.state.download_semaphore = asyncio.Semaphore(max(1, config.transfer.max_concurrent_transfers - 2))
    app.state.stereo_semaphore = asyncio.Semaphore(config.stereo.max_concurrent_jobs)
    # Two holds on subtitle work, never shared. Viewers asking for subtitles get
    # their own; the background pass that warms the whole cache — hours of it —
    # has one of its own, so it can never be the reason a viewer waits.
    app.state.subtitle_semaphore = asyncio.Semaphore(2)
    app.state.subtitle_job_semaphore = asyncio.Semaphore(1)
    # A readiness check still waiting on a root that stopped answering. Not asked
    # again while it waits: each new ask would strand one more thread.
    app.state.ready_checks = {}
    app.state.compatible_processes = CompatibleProcessRegistry()
    app.state.subject_streams = _SubjectStreamRegistry()
    app.state.subject_downloads = _SubjectDownloadRegistry()
    # Files being played, per account (_inline_slot).
    app.state.subject_inline = _SubjectDownloadRegistry()
    app.state.thumbnail_transfer_semaphore = asyncio.Semaphore(_THUMBNAIL_TRANSFERS)
    # Large archives keep their file list in the database (migration 042); a
    # test swaps this for a dictionary lookup.
    app.state.archive_manifest_loader = lambda manifest_id: load_archive_manifest(config.database, manifest_id)
    app.state.thumbnail_semaphore = asyncio.Semaphore(2)
    app.state.audio_turn = asyncio.Semaphore(1)
    app.state.metrics = RuntimeMetrics()
    # One line a minute about what the server did, kept beside the caches it
    # measures. The service is the only thing that knows these numbers and the
    # only thing running all the time, so it is the only thing that can.
    app.state.stats_sampler = StatsSampler(
        path=PROJECT_ROOT / "runtime" / "stats" / "history.jsonl",
        caches={
            "thumbnails": config.thumbnails.cache_path,
            "subtitles": config.stereo.subtitle_cache_path,
            "filmweb": PROJECT_ROOT / "runtime" / "filmweb-cache",
        },
    )
    app.state.stats_task = None
    app.state.catalog_scan_tasks = {}
    app.state.metadata_worker_task = None
    app.state.title_worker_task = None
    app.state.subtitle_cache_task = None
    # One render per track at a time, keyed by film and track: a viewer who
    # clicks the same subtitles twice must not start the work twice.
    app.state.picture_jobs = {}
    # Tracks that came out empty or failed, under the same key, with when: the
    # player asks every four seconds, and without a record each ask read the
    # film again to learn the same thing.
    app.state.picture_failures = {}
    app.state.subtitle_cache_status = {
        "state": "idle", "finished": True, "total_files": 0, "processed_files": 0,
        "generated_tracks": 0, "cached_tracks": 0, "skipped_files": 0, "errors": 0, "current_file": "",
        "picture_tracks": 0,
    }

    app.add_middleware(_SecurityAndMetricsMiddleware, metrics=app.state.metrics)

    @app.exception_handler(HTTPException)
    async def refused(request: Request, error: HTTPException) -> Response:
        # A download opens in the browser's own window: whoever is refused one reads a sentence there, not a line of JSON.
        if request.url.path.startswith(("/v1/files/", "/v1/archives")) and "text/html" in request.headers.get("accept", ""):
            page = refusal_page(error.status_code, request.headers.get("accept-language", ""))
            return HTMLResponse(page, status_code=error.status_code, headers=error.headers)
        return await http_exception_handler(request, error)

    @app.exception_handler(DiskSilentError)
    async def disk_silent(request: Request, _error: DiskSilentError) -> Response:
        return await refused(request, HTTPException(503, "Dysk z tym plikiem nie odpowiada", {"Retry-After": "10"}))

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready() -> Response:
        checks: dict[str, asyncio.Future] = app.state.ready_checks

        async def available(root_id: str, path) -> bool:
            pending = checks.get(root_id)
            if pending is not None and not pending.done():
                return False
            check = asyncio.get_running_loop().run_in_executor(app.state.disks[root_id], _root_ready, path)
            checks[root_id] = check
            try:
                return await asyncio.wait_for(asyncio.shield(check), timeout=_READY_TIMEOUT_SECONDS)
            except TimeoutError:
                return False

        roots = list(config.roots.items())
        answers = await asyncio.gather(*(available(root_id, path) for root_id, path in roots))
        failed = [root_id for (root_id, _), ok in zip(roots, answers, strict=True) if not ok]
        status = 200 if not failed else 503
        return JSONResponse({"status": "ready" if not failed else "not_ready", "unavailable_roots": failed}, status)

    @app.get("/health/status")
    async def operational_status() -> Response:
        return JSONResponse(
            app.state.metrics.snapshot(max_concurrent_transfers=config.transfer.max_concurrent_transfers),
            headers={"Cache-Control": "no-store"},
        )
    def finish_catalog_scan(root_slug: str, task: asyncio.Task) -> None:
        active = app.state.catalog_scan_tasks.get(root_slug)
        if active is task:
            app.state.catalog_scan_tasks.pop(root_slug, None)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            LOGGER.error(
                "catalog scan failed",
                extra={"event": "catalog_scan_failed", "root": root_slug, "error": str(error)},
            )

    def finish_metadata_worker(task: asyncio.Task) -> None:
        if app.state.metadata_worker_task is task:
            app.state.metadata_worker_task = None
        if task.cancelled():
            return
        # Asked for, or asyncio complains at some later moment that nobody ever
        # looked — and a run that died said nothing at all in the log.
        error = task.exception()
        if error is not None:
            LOGGER.error(
                "metadata worker failed",
                extra={"event": "metadata_worker_failed", "error": str(error)},
            )

    def finish_title_worker(task: asyncio.Task) -> None:
        if app.state.title_worker_task is task:
            app.state.title_worker_task = None
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            LOGGER.error(
                "title worker failed",
                extra={"event": "title_worker_failed", "error": str(error)},
            )

    @app.post("/v1/catalog-scan")
    async def start_catalog_scan(request: Request) -> Response:
        supplied_key = request.headers.get("x-media-internal-key", "")
        if not _internal_key_matches(supplied_key, config):
            raise HTTPException(status_code=403, detail="Forbidden")
        content_length = request.headers.get("content-length")
        if content_length and (not content_length.isdigit() or int(content_length) > 1024):
            raise HTTPException(status_code=413, detail="Request too large")
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid request") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="Invalid request")
        root_slug = payload.get("root")
        root_kind = payload.get("kind")
        if not isinstance(root_slug, str) or root_slug not in config.roots:
            raise HTTPException(status_code=422, detail="Unknown catalog root")
        if root_kind not in {"music", "movies", "mixed"}:
            raise HTTPException(status_code=422, detail="Invalid catalog kind")
        # Optional tuning mirrors the CLI flags; mass-missing override stays CLI-only
        # on purpose (it needs a human looking at the dry-run report first).
        batch_size = payload.get("batch_size", 500)
        if not isinstance(batch_size, int) or isinstance(batch_size, bool) or not 10 <= batch_size <= 5000:
            raise HTTPException(status_code=422, detail="Invalid batch size")
        # Film roots used to opt out because nothing could read a video; ffprobe
        # now fills duration, resolution and codecs, so both kinds queue by default.
        metadata_enabled = payload.get("metadata", True)
        if not isinstance(metadata_enabled, bool):
            raise HTTPException(status_code=422, detail="Invalid metadata flag")
        current = app.state.catalog_scan_tasks.get(root_slug)
        if current is not None and not current.done():
            return JSONResponse({"status": "already_running", "root": root_slug}, status_code=409)

        async def run() -> None:
            await asyncio.to_thread(
                scan_catalog,
                database=config.database,
                root_slug=root_slug,
                root_path=config.roots[root_slug],
                root_kind=root_kind,
                apply=True,
                metadata_enabled=metadata_enabled,
                batch_size=batch_size,
                allow_mass_missing=False,
            )

        task = asyncio.create_task(run(), name=f"catalog-scan:{root_slug}")
        app.state.catalog_scan_tasks[root_slug] = task
        task.add_done_callback(lambda completed: finish_catalog_scan(root_slug, completed))
        return JSONResponse({"status": "started", "root": root_slug}, status_code=202)

    @app.post("/v1/metadata-worker")
    async def start_metadata_worker(request: Request) -> Response:
        """
        Drain a batch of the metadata queue.

        The worker used to be reachable only from a shell, so files queued by a
        scan sat there until somebody remembered. It runs in a thread and takes
        one batch per call; the panel repeats the call while the queue shrinks.
        """
        supplied_key = request.headers.get("x-media-internal-key", "")
        if not _internal_key_matches(supplied_key, config):
            raise HTTPException(status_code=403, detail="Forbidden")
        content_length = request.headers.get("content-length")
        if content_length and (not content_length.isdigit() or int(content_length) > 1024):
            raise HTTPException(status_code=413, detail="Request too large")
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid request") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="Invalid request")
        limit = payload.get("limit", 200)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100000:
            raise HTTPException(status_code=422, detail="Invalid batch size")
        current = app.state.metadata_worker_task
        if current is not None and not current.done():
            return JSONResponse({"status": "already_running"}, status_code=409)

        async def run() -> None:
            await asyncio.to_thread(
                run_metadata_worker,
                database=config.database,
                roots=config.roots,
                limit=limit,
                timeout_seconds=30.0,
                ffprobe_path=ffprobe_for(config.stereo.ffmpeg_path),
            )

        task = asyncio.create_task(run(), name="metadata-worker")
        app.state.metadata_worker_task = task
        task.add_done_callback(finish_metadata_worker)
        return JSONResponse({"status": "started", "limit": limit}, status_code=202)

    @app.post("/v1/title-worker")
    async def start_title_worker(request: Request) -> Response:
        """
        Look up genre and release year for a batch of films and series.

        A batch at a time, from the panel, for the same reason the metadata
        worker works that way: the queue is a couple of thousand works long, it
        talks to somebody else's server one request at a time, and an operator
        who can see it move can also decide to stop it.
        """
        supplied_key = request.headers.get("x-media-internal-key", "")
        if not _internal_key_matches(supplied_key, config):
            raise HTTPException(status_code=403, detail="Forbidden")
        content_length = request.headers.get("content-length")
        if content_length and (not content_length.isdigit() or int(content_length) > 1024):
            raise HTTPException(status_code=413, detail="Request too large")
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid request") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="Invalid request")
        limit = payload.get("limit", 50)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 5000:
            raise HTTPException(status_code=422, detail="Invalid batch size")
        root_slug = payload.get("root", "movies")
        if not isinstance(root_slug, str) or root_slug not in config.roots:
            raise HTTPException(status_code=422, detail="Unknown root")
        # A database that does not answer is said by the worker, which cannot do without it either.
        with suppress(pymysql.MySQLError):
            if await asyncio.to_thread(lookups_stopped, config):
                return JSONResponse({"status": "switched_off"})
        current = app.state.title_worker_task
        if current is not None and not current.done():
            return JSONResponse({"status": "already_running"}, status_code=409)

        async def run() -> None:
            await asyncio.to_thread(
                run_title_lookups,
                database=config.database,
                root_slug=root_slug,
                cache_path=PROJECT_ROOT / "runtime" / "filmweb-cache",
                limit=limit,
            )

        task = asyncio.create_task(run(), name="title-worker")
        app.state.title_worker_task = task
        task.add_done_callback(finish_title_worker)
        return JSONResponse({"status": "started", "limit": limit}, status_code=202)

    @app.post("/v1/stats")
    async def operational_history(request: Request) -> Response:
        """The diary, for the panel that draws it.

        Behind the internal key like every other job route: the file says when
        the house was busy and how much went out of it, which is nobody's
        business but the operator's. Reading it is I/O over a megabyte, so it
        happens off the event loop.
        """
        supplied_key = request.headers.get("x-media-internal-key", "")
        if not _internal_key_matches(supplied_key, config):
            raise HTTPException(status_code=403, detail="Forbidden")
        try:
            payload = await request.json()
        except ValueError:
            payload = {}
        hours_raw = payload.get("hours", 24) if isinstance(payload, dict) else 24
        hours = hours_raw if isinstance(hours_raw, int) and not isinstance(hours_raw, bool) else 24
        hours = max(1, min(24 * 30, hours))
        sampler = app.state.stats_sampler
        samples = await asyncio.to_thread(sampler.history, hours)
        return JSONResponse(
            {
                "hours": hours,
                "interval_seconds": sampler.interval_seconds,
                "current": app.state.metrics.snapshot(
                    max_concurrent_transfers=config.transfer.max_concurrent_transfers
                ),
                # The newest sample carries the last cache measurement; the panel
                # should not have to dig through the series to find it.
                "cache": samples[-1].get("cache", {}) if samples else {},
                "totals": summarise(samples),
                "samples": thinned(samples),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/v1/subtitle-cache")
    async def subtitle_cache_job(request: Request) -> Response:
        supplied_key = request.headers.get("x-media-internal-key", "")
        if not _internal_key_matches(supplied_key, config):
            raise HTTPException(status_code=403, detail="Forbidden")
        content_length = request.headers.get("content-length")
        if content_length and (not content_length.isdigit() or int(content_length) > 16384):
            raise HTTPException(status_code=413, detail="Request too large")
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid request") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="Invalid request")
        operation = payload.get("operation", "status")
        if operation == "status":
            return JSONResponse(dict(app.state.subtitle_cache_status), headers={"Cache-Control": "no-store"})
        if operation != "start":
            raise HTTPException(status_code=422, detail="Invalid operation")
        root_raw = payload.get("root", "all")
        mode = payload.get("mode", "missing")
        item_ids_raw = payload.get("media_item_ids", [])
        if root_raw != "all" and (not isinstance(root_raw, str) or root_raw not in config.roots):
            raise HTTPException(status_code=422, detail="Unknown catalog root")
        if mode not in {"missing", "refresh"}:
            raise HTTPException(status_code=422, detail="Invalid cache mode")
        if not isinstance(item_ids_raw, list) or len(item_ids_raw) > 500 or any(
            not isinstance(item_id, int) or isinstance(item_id, bool) or item_id < 1 for item_id in item_ids_raw
        ):
            raise HTTPException(status_code=422, detail="Invalid media item identifiers")
        running = app.state.subtitle_cache_task
        if running is not None and not running.done():
            return JSONResponse(dict(app.state.subtitle_cache_status), status_code=409)
        status = {
            "state": "running", "finished": False, "total_files": 0, "processed_files": 0,
            "generated_tracks": 0, "cached_tracks": 0, "skipped_files": 0, "errors": 0, "current_file": "",
            "picture_tracks": 0, "root": root_raw, "mode": mode,
        }
        app.state.subtitle_cache_status = status

        async def run() -> None:
            try:
                await warm_subtitle_cache(
                    config, status, app.state.subtitle_job_semaphore,
                    root_slug=None if root_raw == "all" else root_raw,
                    item_ids=list(dict.fromkeys(item_ids_raw)),
                    refresh=mode == "refresh",
                )
            except asyncio.CancelledError:
                status.update(state="cancelled", finished=True, current_file="")
                raise
            except Exception:
                status.update(state="failed", finished=True, current_file="", errors=int(status["errors"]) + 1)
                LOGGER.exception("subtitle cache job failed", extra={"event": "subtitle_cache_failed"})

        task = asyncio.create_task(run(), name="subtitle-cache")
        app.state.subtitle_cache_task = task
        return JSONResponse(dict(status), status_code=202)



    def download_slot(grant: TransferGrant | None) -> Callable[[], None] | None:
        return None if grant is None else _download_slot(
            app.state.subject_downloads, grant, _inline_ceiling(config.transfer.max_concurrent_transfers))

    def ask_for_download(grant: TransferGrant | None) -> None:
        """Refuse now what would be refused in a moment: a page asks (HEAD) before it hands the address to the browser."""
        if slot := download_slot(grant):
            slot()
        if app.state.download_semaphore.locked():
            raise HTTPException(status_code=503, detail="Serwer transferowy jest zajęty")

    async def download_lease(grant: TransferGrant | None) -> _TransferLease:
        """A place among the downloads, then one among everything that is being sent."""
        timeout = config.transfer.queue_timeout_seconds
        # The account's own limit first: whoever is over it is refused at once instead of queueing.
        place = await _lease(app.state.download_semaphore, timeout, download_slot(grant))
        return await _lease(app.state.transfer_semaphore, timeout, place.give_back)

    async def resolved_file_response(
        item: ResolvedItem,
        request: Request,
        *,
        disposition: str,
        download_name: str,
        cache_control: str = "private, max-age=0, must-revalidate",
        grant: TransferGrant | None = None,
        semaphore: asyncio.Semaphore | None = None,
    ) -> Response:
        etag = await on_disk(item.disk, make_etag, item.path, item.size, item.mtime_ns)
        if grant is not None and grant.expired and not _goes_on(request, etag, item.size):
            raise HTTPException(status_code=403, detail="Nieprawidłowe lub wygasłe uprawnienie")
        headers = {
            "Accept-Ranges": "bytes",
            "Cache-Control": cache_control,
            "Content-Disposition": content_disposition(disposition, download_name),
            "ETag": etag,
            "Last-Modified": last_modified(item.mtime_ns),
        }
        if _etag_matches(request.headers.get("if-none-match"), etag) and not request.headers.get("range"):
            return Response(status_code=304, headers=headers)

        range_header = request.headers.get("range")
        if range_header and not if_range_matches(request.headers.get("if-range"), etag, item.mtime_ns):
            range_header = None
        try:
            selected_range = parse_single_range(range_header, item.size)
        except ByteRangeError as exc:
            return Response(status_code=416, headers={**headers, "Content-Range": exc.content_range})

        start, end = (0, item.size - 1) if selected_range is None else selected_range
        status = 200 if selected_range is None else 206
        headers["Content-Length"] = str(max(0, end - start + 1))
        if selected_range is not None:
            headers["Content-Range"] = f"bytes {start}-{end}/{item.size}"
        # From the server's own table, not the machine's: the registry of one
        # host and /etc/mime.types of another disagreed about the same file.
        media_type = mime_type_for(item.path.suffix) or "application/octet-stream"
        saved = disposition == "attachment"
        if request.method == "HEAD":
            if saved:
                ask_for_download(grant)
            return Response(status_code=status, headers=headers, media_type=media_type)

        if saved:
            lease = await download_lease(grant)
        else:
            release_slot = None if grant is None else _inline_slot(
                app.state.subject_inline, grant, _inline_ceiling(config.transfer.max_concurrent_transfers)
            )
            lease = await _lease(
                semaphore or app.state.transfer_semaphore, config.transfer.queue_timeout_seconds, release_slot
            )
        return StreamingResponse(
            _leased_file_body(
                item, start, end, config.transfer.chunk_size, lease, app.state.metrics,
                thumbnail=semaphore is app.state.thumbnail_transfer_semaphore,
            ),
            status_code=status,
            headers=headers,
            media_type=media_type,
            background=BackgroundTask(lease.release),
        )

    async def file_response(token: str, request: Request) -> Response:
        grant = _open_token(token, config, resuming=True)
        # The disposition already matches the purpose (security._purpose_fits),
        # so a download grant is served as an attachment and a playback grant inline.
        _require_use(grant, "file", "download", "play")
        item = await _resolve(grant, config, app.state.disks)
        return await resolved_file_response(
            item,
            request,
            disposition=grant.disposition,
            download_name=grant.download_name,
            grant=grant,
        )
    @app.api_route("/v1/files/{token}", methods=["GET", "HEAD"])
    async def download_file(token: str, request: Request) -> Response:
        return await file_response(token, request)

    @app.api_route("/v1/audio/{token}", methods=["GET", "HEAD"])
    async def play_converted_audio(token: str, request: Request) -> Response:
        """A track in a form every browser plays. Asked with HEAD it is only made ready."""
        grant = _open_token(token, config)
        _require_use(grant, "file", "play")
        source = await _resolve(grant, config, app.state.disks)
        if source.path.suffix.lower() not in AUDIO_EXTENSIONS:
            raise HTTPException(status_code=415, detail="Not a track")
        try:
            item = await playable_audio(source, config, app.state.audio_turn)
        except AudioError as exc:
            LOGGER.warning("a track was not converted", extra={"event": "audio_not_converted", "path": source.archive_name, "reason": str(exc)})
            raise HTTPException(status_code=415, detail="The track could not be converted") from exc
        return await resolved_file_response(
            item, request, disposition="inline", download_name=f"{Path(grant.download_name).stem}.m4a", grant=grant)

    @app.api_route("/v1/thumbnails/{token}", methods=["GET", "HEAD"])
    async def download_thumbnail(token: str, request: Request) -> Response:
        grant = _open_token(token, config)
        _require_use(grant, "file", "thumb")
        source = await _resolve(grant, config, app.state.disks)
        small = is_image(source) and source.size <= SMALL_IMAGE_BYTES
        target = source if small else await on_disk(source.disk, cached_thumbnail, source, config.thumbnails)
        if target is None and request.method != "HEAD":
            target = await generate_thumbnail(
                source,
                config.thumbnails,
                config.stereo.ffmpeg_path,
                app.state.thumbnail_semaphore,
            )
        if target is None and is_image(source):
            target = source
        if target is None:
            return Response(
                status_code=204,
                headers={"Cache-Control": "private, max-age=86400", "X-Thumbnail-Available": "no"},
            )
        return await resolved_file_response(
            target,
            request,
            disposition="inline",
            download_name=target.path.name,
            cache_control="private, max-age=3600, must-revalidate",
            semaphore=app.state.thumbnail_transfer_semaphore,
        )

    @app.get("/v1/stereo-info/{token}")
    async def compatible_stereo_info(token: str) -> Response:
        grant = _open_token(token, config)
        _require_use(grant, "file", "compat")
        source = await _resolve(grant, config, app.state.disks)
        if config.stereo.ffmpeg_path is None:
            raise HTTPException(status_code=503, detail="Compatibility mode is not configured")
        return JSONResponse(
            await probe_media_info(source, config.stereo),
            headers={"Cache-Control": "private, no-store"},
        )

    @app.get("/v1/stereo-keyframe/{token}")
    async def compatible_keyframe(token: str, request: Request) -> Response:
        """Tell the player where a copied picture can actually start.

        The browser cannot read response headers from a media element, so it asks
        here first and then requests that exact position.
        """
        grant = _open_token(token, config)
        _require_use(grant, "file", "compat")
        source = await _resolve(grant, config, app.state.disks)
        if config.stereo.ffmpeg_path is None:
            raise HTTPException(status_code=503, detail="Compatibility mode is not configured")
        video_profile = request.query_params.get("video_profile", "native_copy")
        if video_profile not in VIDEO_PROFILE_NAMES:
            raise HTTPException(status_code=422, detail="Invalid video profile")
        try:
            start_seconds = float(request.query_params.get("start_seconds", "0"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid start position") from exc
        if not math.isfinite(start_seconds) or not 0 <= start_seconds <= 604800:
            raise HTTPException(status_code=422, detail="Invalid start position")
        media_info = await probe_media_info(source, config.stereo)
        video_codec = media_info.get("video_codec")
        seek_seconds = start_seconds
        resolved = start_seconds
        if start_seconds > 0 and copies_video(video_codec, video_profile, media_info.get("video_pixel_format")):
            seek_seconds, resolved = await resolve_seek_plan(
                source, config.stereo, start_seconds, media_info.get("duration_seconds")
            )
        # ``seek_seconds`` must be replayed verbatim on the stream request. Seeking
        # to ``start_seconds`` instead would step back to the previous index point.
        return JSONResponse(
            {
                "requested_seconds": start_seconds,
                "seek_seconds": seek_seconds,
                "start_seconds": resolved,
            },
            headers={"Cache-Control": "private, max-age=300"},
        )

    def _picture_track(media_info: dict[str, Any], subtitle_track: int) -> dict[str, Any] | None:
        return next(
            (
                track
                for track in media_info.get("subtitle_tracks", [])
                if int(track.get("index", -1)) == subtitle_track and track.get("image")
            ),
            None,
        )

    def _video_size(media_info: dict[str, Any]) -> tuple[int, int] | None:
        width, height = media_info.get("video_width"), media_info.get("video_height")
        return (int(width), int(height)) if width and height else None

    @app.get("/v1/subtitle-pictures/{token}")
    async def compatible_subtitle_pictures(token: str, request: Request) -> Response:
        """When each cue of a picture subtitle appears, and what to fetch for it.

        The pictures are the subtitle — no reading, no guessing, nothing to
        install. Rendering a whole track takes tens of seconds, so the first
        request answers 202 and starts it; the player asks again.
        """
        grant = _open_token(token, config)
        _require_use(grant, "file", "compat")
        source = await _resolve(grant, config, app.state.disks)
        if config.stereo.ffmpeg_path is None:
            raise HTTPException(status_code=503, detail="Compatibility mode is not configured")
        try:
            subtitle_track = int(request.query_params.get("subtitle_track", "-1"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid subtitle track") from exc
        if not 0 <= subtitle_track <= 63:
            raise HTTPException(status_code=422, detail="Invalid subtitle track")
        media_info = await probe_media_info(source, config.stereo)
        track = _picture_track(media_info, subtitle_track)
        if track is None:
            raise HTTPException(status_code=422, detail="Subtitle track is not a picture track")
        # Stored at its authored size if it was (a 4K film's 1080p PGS), else as before.
        _directory, manifest = await on_disk(source.disk, find_picture_track, source, config.stereo, subtitle_track)
        if manifest is not None:
            return JSONResponse(manifest, headers={"Cache-Control": "private, max-age=3600"})
        key = f"pictures\0{source.path}\0{source.mtime_ns}\0{subtitle_track}"
        failures: dict[str, tuple[str, float]] = app.state.picture_failures
        known = failures.get(key)
        if known is not None:
            state, noted = known
            if state == "empty" or time.monotonic() - noted < _PICTURE_RETRY_SECONDS:
                # Said once and remembered: the player stops asking, and the film
                # is not read again to find the same nothing. Not a 202 — that
                # means "ask again".
                return JSONResponse(
                    {
                        "status": state,
                        "subtitle_track": subtitle_track,
                        "detail": "Subtitle track holds no pictures"
                        if state == "empty"
                        else "Subtitle pictures could not be rendered",
                    },
                    status_code=422,
                    headers={"Cache-Control": "no-store"},
                )
            del failures[key]
        running = app.state.picture_jobs.get(key)
        if running is None or running.done():
            size = _video_size(media_info)

            def note(state: str) -> None:
                failures.pop(key, None)
                failures[key] = (state, time.monotonic())
                while len(failures) > _PICTURE_FAILURES_KEPT:
                    failures.pop(next(iter(failures)))

            async def render() -> None:
                try:
                    await render_subtitle_pictures(
                        source, config.stereo, subtitle_track, size, app.state.subtitle_semaphore, track
                    )
                except EmptySubtitleTrack:
                    # An empty slot on the disc: nothing failed, there is nothing to draw.
                    note("empty")
                except (StereoTranscodeError, OSError):
                    note("failed")
                    LOGGER.warning(
                        "subtitle picture render failed",
                        extra={"event": "subtitle_pictures_failed", "track": subtitle_track},
                    )
                finally:
                    app.state.picture_jobs.pop(key, None)

            app.state.picture_jobs[key] = asyncio.create_task(render(), name="subtitle-pictures")
        return JSONResponse(
            {"status": "rendering", "subtitle_track": subtitle_track},
            status_code=202,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/v1/subtitle-picture/{token}")
    async def compatible_subtitle_picture(token: str, request: Request) -> Response:
        """One rendered cue. Named by the manifest, never by the caller's spelling."""
        grant = _open_token(token, config)
        _require_use(grant, "file", "compat")
        source = await _resolve(grant, config, app.state.disks)
        try:
            subtitle_track = int(request.query_params.get("subtitle_track", "-1"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid subtitle track") from exc
        frame = request.query_params.get("frame", "")
        if not 0 <= subtitle_track <= 63 or re.fullmatch(r"\d{6}", frame) is None:
            raise HTTPException(status_code=422, detail="Invalid subtitle picture")
        directory, manifest = await on_disk(source.disk, find_picture_track, source, config.stereo, subtitle_track)
        if manifest is None:
            raise HTTPException(status_code=404, detail="Subtitle pictures are not rendered")
        image = await asyncio.to_thread(picture_frame_file, directory, manifest, frame)
        if image is None:
            raise HTTPException(status_code=404, detail="No such subtitle picture")
        payload = await asyncio.to_thread(image.read_bytes)
        return Response(
            payload,
            media_type="image/png",
            # The picture belongs to one rendered track and never changes; the
            # cache key already carries the film's own timestamp.
            headers={"Cache-Control": "private, max-age=86400, immutable"},
        )

    @app.get("/v1/subtitles/{token}")
    async def compatible_subtitles(token: str, request: Request) -> Response:
        grant = _open_token(token, config)
        _require_use(grant, "file", "compat")
        source = await _resolve(grant, config, app.state.disks)
        if config.stereo.ffmpeg_path is None:
            raise HTTPException(status_code=503, detail="Compatibility mode is not configured")
        track_raw = request.query_params.get("subtitle_track", "-1")
        start_raw = request.query_params.get("start_seconds", "0")
        try:
            subtitle_track = int(track_raw)
            start_seconds = float(start_raw)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid subtitle parameters") from exc
        if not 0 <= subtitle_track <= 63:
            raise HTTPException(status_code=422, detail="Invalid subtitle track")
        if not math.isfinite(start_seconds) or not 0 <= start_seconds <= 604800:
            raise HTTPException(status_code=422, detail="Invalid start position")
        media_info = await probe_media_info(source, config.stereo)
        tracks = media_info.get("subtitle_tracks", [])
        # A picture subtitle is a different question, answered by
        # /v1/subtitle-pictures: there is no text here to hand over.
        if subtitle_track not in {int(track["index"]) for track in tracks if track.get("supported")}:
            raise HTTPException(status_code=422, detail="Subtitle track cannot be converted")
        # A sidecar file is found by the server from the film's own directory; the
        # client only ever names a track by number, so no request can point this
        # at a file of its choosing.
        sidecar = await find_external_subtitle(source, media_info, subtitle_track)
        try:
            payload = await extract_subtitle_webvtt(
                source, config.stereo, subtitle_track, start_seconds, app.state.subtitle_semaphore, sidecar,
                # A MicroDVD sidecar counts in frames of the film it sits beside.
                frame_rate=media_info.get("video_frame_rate"),
            )
        except StereoTranscodeError as exc:
            raise HTTPException(status_code=422, detail="Subtitle conversion failed") from exc
        return Response(
            payload,
            media_type="text/vtt",
            headers={"Cache-Control": "private, max-age=3600, must-revalidate"},
        )

    @app.api_route("/v1/stereo/{token}", methods=["GET", "DELETE"])
    async def compatible_stereo(token: str, request: Request) -> Response:
        grant = _open_token(token, config)
        _require_use(grant, "file", "compat")
        source = await _resolve(grant, config, app.state.disks)
        if config.stereo.ffmpeg_path is None:
            raise HTTPException(status_code=503, detail="Compatibility mode is not configured")
        start_raw = request.query_params.get("start_seconds", "0")
        audio_raw = request.query_params.get("audio_track", "0")
        subtitle_raw = request.query_params.get("subtitle_track", "-1")
        audio_profile = request.query_params.get("audio_profile", "stereo_standard")
        video_profile = request.query_params.get("video_profile", "native_copy")
        stream_id = request.query_params.get("stream_id", "")
        try:
            start_seconds = float(start_raw)
            audio_track = int(audio_raw)
            subtitle_track = int(subtitle_raw)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid compatibility stream parameters") from exc
        if not math.isfinite(start_seconds) or not 0 <= start_seconds <= 604800:
            raise HTTPException(status_code=422, detail="Invalid start position")
        if not 0 <= audio_track <= 31 or not -1 <= subtitle_track <= 63:
            raise HTTPException(status_code=422, detail="Invalid media track")
        if audio_profile not in AUDIO_PROFILE_NAMES:
            raise HTTPException(status_code=422, detail="Invalid audio profile")
        if video_profile not in VIDEO_PROFILE_NAMES:
            raise HTTPException(status_code=422, detail="Invalid video profile")
        if stream_id and re.fullmatch(r"[A-Za-z0-9_-]{8,80}", stream_id) is None:
            raise HTTPException(status_code=422, detail="Invalid stream identifier")
        # A subject-capped grant must carry a stream_id, otherwise the per-account
        # limit below is silently skipped and the cap is trivially bypassed.
        if request.method != "DELETE" and grant.subject and grant.max_streams > 0 and not stream_id:
            raise HTTPException(status_code=422, detail="Stream identifier is required")
        # Namespace the id the process registry keys on by the token subject, so a
        # DELETE (or a superseding seek) can only ever reach the caller's own
        # streams even though the client chooses the raw stream_id. The separator
        # cannot occur in a validated stream_id, so the mapping stays unique.
        if stream_id and grant.subject:
            stream_id = f"{grant.subject}\x1f{stream_id}"
        if request.method == "DELETE":
            if not stream_id:
                raise HTTPException(status_code=422, detail="Stream identifier is required")
            await app.state.compatible_processes.retire(stream_id)
            return Response(status_code=204, headers={"Cache-Control": "no-store"})
        # ``start_seconds`` is the seek request itself and is passed to FFmpeg
        # untouched; the player already asked where it lands. Re-snapping here
        # would move the picture without the player's timeline following it.
        media_info = await probe_media_info(source, config.stereo)
        video_codec = media_info.get("video_codec")
        stream_generation = await app.state.compatible_processes.begin(stream_id) if stream_id else 0
        # The per-group cap sealed into the token counts distinct player
        # sessions per account; a seek re-uses its stream_id and stays free.
        enforce_subject_limit = bool(grant.subject) and grant.max_streams > 0 and bool(stream_id)
        if enforce_subject_limit and not await app.state.subject_streams.try_claim(
            grant.subject or "",
            stream_id,
            stream_generation,
            grant.max_streams,
            app.state.compatible_processes,
        ):
            raise HTTPException(
                status_code=429,
                detail="Przekroczono limit równoczesnych strumieni dla konta",
            )
        try:
            lease = await _lease(app.state.stereo_semaphore, config.transfer.queue_timeout_seconds)
        except HTTPException:
            if enforce_subject_limit:
                await app.state.subject_streams.release(grant.subject or "", stream_id, stream_generation)
            raise
        subject_streams = app.state.subject_streams if enforce_subject_limit else None

        async def release() -> None:
            await _release_compatible_stream(
                lease, app.state.compatible_processes, stream_id, stream_generation, subject_streams, grant.subject or "",
            )

        raw_body = compatible_media_chunks(
            source,
            config.stereo,
            config.transfer.chunk_size,
            start_seconds,
            audio_track,
            subtitle_track,
            video_codec if isinstance(video_codec, str) else None,
            audio_profile,
            video_profile,
            stream_id,
            stream_generation,
            app.state.compatible_processes,
            media_info.get("video_pixel_format"),
        )
        try:
            if stream_id and not await app.state.compatible_processes.bind_lease(stream_id, stream_generation, lease):
                raise HTTPException(status_code=409, detail="Compatibility stream was superseded")
            first_chunk = await anext(raw_body)
        except BaseException as exc:
            with anyio.CancelScope(shield=True):
                with suppress(Exception):
                    await raw_body.aclose()
                await release()
            if isinstance(exc, HTTPException) or not isinstance(exc, Exception):
                raise
            LOGGER.exception(
                "compatible media stream failed before response start",
                extra={"event": "transfer_failed", "transfer_kind": "compatible", "bytes_streamed": 0},
            )
            raise HTTPException(status_code=503, detail="Compatibility stream could not start") from exc

        async def prepared_body():
            try:
                yield first_chunk
                async for chunk in raw_body:
                    yield chunk
            finally:
                await raw_body.aclose()

        async def release_after_response() -> None:
            # The same net file transfers have. A viewer gone before the body was
            # ever iterated leaves a generator that never starts, so its cleanup
            # never runs: FFmpeg is already going and the slot is already held.
            # After a completed or cancelled body this finds nothing left to do.
            with suppress(RuntimeError):
                await raw_body.aclose()
            await release()

        return StreamingResponse(
            _leased_compatible_body(
                prepared_body(),
                lease,
                app.state.metrics,
                request,
                app.state.compatible_processes,
                stream_id,
                stream_generation,
                subject_streams,
                grant.subject or "",
            ),
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": content_disposition("inline", f"{source.path.stem}.compatible.mp4"),
            },
            media_type="video/mp4",
            background=BackgroundTask(release_after_response),
        )
    async def archive_response(token: str, request: Request) -> Response:
        grant = _open_token(token, config)
        _require_use(grant, "archive", "download", detail="Nieprawidłowy rodzaj uprawnienia")
        grant = await _with_stored_manifest(app, grant)
        entries, missing = await _resolve_archive(grant, config, app.state.disks)
        headers = {
            "Accept-Ranges": "none",
            "Cache-Control": "private, no-store",
            "Content-Disposition": content_disposition("attachment", grant.download_name),
            "X-Archive-Entries": str(len(entries)),
        }
        if missing:
            # Files the catalogue lists and the disk no longer has: left out,
            # counted here for programs and named in a note inside the archive
            # for the person who opens it.
            headers["X-Archive-Missing"] = str(len(missing))
        if request.method == "HEAD":
            ask_for_download(grant)
            return Response(status_code=200, headers=headers, media_type="application/zip")
        lease = await download_lease(grant)
        return StreamingResponse(
            _leased_zip_body(entries, lease, app.state.metrics, missing),
            headers=headers,
            media_type="application/zip",
            background=BackgroundTask(lease.release),
        )

    @app.api_route("/v1/archives/{token}", methods=["GET", "HEAD"])
    async def download_archive(token: str, request: Request) -> Response:
        return await archive_response(token, request)

    @app.post("/v1/archives")
    async def download_archive_form(request: Request) -> Response:
        limit = MAX_TOKEN_BYTES + 1024
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > limit:
                    raise HTTPException(status_code=413, detail="Żądanie jest zbyt duże")
            except ValueError as exc:
                raise HTTPException(status_code=413, detail="Żądanie jest zbyt duże") from exc
        # Read the body incrementally and abort as soon as the cap is exceeded,
        # so a chunked request with no Content-Length (which the header check
        # cannot bound) cannot buffer unbounded bytes into memory before the check.
        chunks: list[bytes] = []
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > limit:
                raise HTTPException(status_code=413, detail="Żądanie jest zbyt duże")
            chunks.append(chunk)
        body = b"".join(chunks)
        try:
            values = parse_qs(body.decode("ascii"), keep_blank_values=True, strict_parsing=True)
            token = values["token"][0]
        except (UnicodeDecodeError, ValueError, KeyError, IndexError) as exc:
            raise HTTPException(status_code=400, detail="Brak uprawnienia transferowego") from exc
        return await archive_response(token, request)

    return app
