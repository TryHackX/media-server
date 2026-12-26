"""The transfer service: how it is put together, what it does all the time, and whether it is well.

The routes are in routes_files.py, routes_compat.py and routes_jobs.py.
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__
from .compatible_stream import CompatibleProcessRegistry
from .config import PROJECT_ROOT, AppConfig
from .database import load_archive_manifest
from .disks import DiskSilentError, disk_pools
from .jobs import Jobs
from .library_watch import LibraryWatch
from .observability import RuntimeMetrics, sanitize_route
from .pace import Line
from .refusals import refusal_page
from .reserve import Listeners
from .routes_compat import compat_routes
from .routes_files import file_routes
from .routes_jobs import NO_SUBTITLE_JOB, job_routes
from .slots import SubjectStreams, SubjectTransfers
from .stats import StatsSampler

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


# How long /health/ready waits for one root: a share that stopped answering holds the thread that asked, and not the answer.
_READY_TIMEOUT_SECONDS = 5.0


def _root_ready(path) -> bool:
    try:
        return path.resolve(strict=True).is_dir()
    except OSError:
        return False


def create_app(config: AppConfig) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        async def record_stats() -> None:
            sampler = application.state.stats_sampler
            while True:
                await asyncio.sleep(sampler.interval_seconds)
                try:
                    snapshot = application.state.metrics.snapshot(max_concurrent_transfers=config.transfer.max_concurrent_transfers)
                    row = await asyncio.to_thread(sampler.sample, snapshot)
                    await asyncio.to_thread(sampler.append, row)
                except Exception:  # noqa: BLE001 - a diary must not stop the server
                    LOGGER.warning("stats sample failed", exc_info=True)

        background = [asyncio.create_task(record_stats(), name="stats-sampler"), asyncio.create_task(application.state.library_watch.run(), name="library-watch")]
        yield
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        subtitle_task = application.state.subtitle_cache_task
        if subtitle_task is not None and not subtitle_task.done():
            subtitle_task.cancel()
            await asyncio.gather(subtitle_task, return_exceptions=True)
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
    limits = config.transfer
    app.state.disks = disk_pools(config.roots)
    app.state.transfer_semaphore = asyncio.Semaphore(limits.max_concurrent_transfers)
    # Files being saved, single or as an archive: whoever watches always has two places left.
    app.state.download_semaphore = asyncio.Semaphore(max(1, limits.max_concurrent_transfers - 2))
    # A page asks for dozens of covers together: behind the films they would wait until they were refused as "busy".
    app.state.thumbnail_transfer_semaphore = asyncio.Semaphore(16)
    app.state.thumbnail_semaphore = asyncio.Semaphore(2)
    app.state.audio_turn = asyncio.Semaphore(1)
    app.state.stereo_semaphore = asyncio.Semaphore(config.stereo.max_concurrent_jobs)
    # The hours of making subtitles ahead have a place of their own, so that a viewer never waits for it.
    app.state.subtitle_semaphore = asyncio.Semaphore(2)
    app.state.subtitle_job_semaphore = asyncio.Semaphore(1)
    app.state.compatible_processes = CompatibleProcessRegistry()
    app.state.subject_streams = SubjectStreams()
    app.state.subject_downloads = SubjectTransfers()
    app.state.subject_inline = SubjectTransfers()
    app.state.listeners = Listeners()
    app.state.line = Line(watched=lambda: bool(app.state.subject_inline) or bool(app.state.compatible_processes))
    app.state.archive_manifest_loader = lambda manifest_id: load_archive_manifest(config.database, manifest_id)
    app.state.metrics = RuntimeMetrics()
    app.state.stats_sampler = StatsSampler(
        path=PROJECT_ROOT / "runtime" / "stats" / "history.jsonl",
        caches={
            "thumbnails": config.thumbnails.cache_path,
            "subtitles": config.stereo.subtitle_cache_path,
            "filmweb": PROJECT_ROOT / "runtime" / "filmweb-cache",
        },
    )
    # The panel's jobs that are running, by name.
    app.state.jobs = Jobs()
    app.state.library_watch = LibraryWatch(config, app.state.jobs)
    app.state.backup_status = {"state": "idle", "reason": None}
    app.state.subtitle_cache_task = None
    app.state.subtitle_cache_status = dict(NO_SUBTITLE_JOB)
    # Tracks of picture subtitles being drawn, and those that came to nothing with when, by film and track.
    app.state.picture_jobs = {}
    app.state.picture_failures = {}
    # Checks of a root that has not answered yet: asking again would take one more thread.
    app.state.ready_checks = {}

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
            {**app.state.metrics.snapshot(max_concurrent_transfers=config.transfer.max_concurrent_transfers), "library_watch": app.state.library_watch.states},
            headers={"Cache-Control": "no-store"},
        )

    for routes in (file_routes, compat_routes, job_routes):
        app.include_router(routes(app, config))
    return app
