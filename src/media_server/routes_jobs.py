"""What the panel asks of the service: scans, readings, titles, statistics, subtitles made ahead.

Closed to the internet by the web server (deploy/apache), and by a key of their own besides.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import pymysql
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from .catalog import scan_catalog
from .config import PROJECT_ROOT, AppConfig
from .metadata_worker import run_metadata_worker
from .probe import ffprobe_for
from .stats import summarise, thinned
from .subtitle_jobs import warm_subtitle_cache
from .title_worker import lookups_stopped, run_title_lookups

LOGGER = logging.getLogger("media_server.transfer")

NO_SUBTITLE_JOB = {
    "state": "idle", "finished": True, "total_files": 0, "processed_files": 0, "generated_tracks": 0, "cached_tracks": 0,
    "skipped_files": 0, "errors": 0, "current_file": "", "picture_tracks": 0,
}


def internal_api_key(config: AppConfig) -> str:
    """The key of these routes. The bridge works it out the same way (``MediaService`` in PHP); no transfer can be sealed with it."""
    return hashlib.sha256(b"tryhackx-internal-api:" + config.security.transfer_key).hexdigest()


async def job_payload(request: Request, config: AppConfig, limit: int = 1024) -> dict[str, Any]:
    """What a job is asked for with. The key first: whoever has none learns nothing about the rest."""
    # As bytes: compare_digest refuses a text with anything but ASCII in it.
    supplied = request.headers.get("x-media-internal-key", "").encode("latin-1", errors="replace")
    if not hmac.compare_digest(supplied, internal_api_key(config).encode("latin-1")):
        raise HTTPException(status_code=403, detail="Forbidden")
    length = request.headers.get("content-length")
    if length and (not length.isdigit() or int(length) > limit):
        raise HTTPException(status_code=413, detail="Request too large")
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid request") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Invalid request")
    return payload


def _number(payload: dict[str, Any], name: str, default: int, low: int, high: int) -> int:
    value = payload.get(name, default)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise HTTPException(status_code=422, detail=f"Invalid {name}")
    return value


def job_routes(app: FastAPI, config: AppConfig) -> APIRouter:
    router = APIRouter()

    def start(name: str, work: Callable[[], Any], **told: Any) -> Response:
        """Run a job in a thread of its own, unless one of that name is at it."""
        jobs: dict[str, asyncio.Task] = app.state.jobs
        if name in jobs and not jobs[name].done():
            return JSONResponse({"status": "already_running", **told}, status_code=409)

        def finished(task: asyncio.Task) -> None:
            if jobs.get(name) is task:
                del jobs[name]
            if not task.cancelled() and (error := task.exception()) is not None:
                event = name.partition(":")[0].replace("-", "_")
                LOGGER.error(f"{event.replace('_', ' ')} failed", extra={"event": f"{event}_failed", "error": str(error), **told})

        jobs[name] = asyncio.create_task(asyncio.to_thread(work), name=name)
        jobs[name].add_done_callback(finished)
        return JSONResponse({"status": "started", **told}, status_code=202)

    @router.post("/v1/catalog-scan")
    async def start_catalog_scan(request: Request) -> Response:
        payload = await job_payload(request, config)
        root_slug = payload.get("root")
        root_kind = payload.get("kind")
        if not isinstance(root_slug, str) or root_slug not in config.roots:
            raise HTTPException(status_code=422, detail="Unknown catalog root")
        if root_kind not in {"music", "movies", "mixed"}:
            raise HTTPException(status_code=422, detail="Invalid catalog kind")
        batch_size = _number(payload, "batch_size", 500, 10, 5000)
        metadata_enabled = payload.get("metadata", True)
        if not isinstance(metadata_enabled, bool):
            raise HTTPException(status_code=422, detail="Invalid metadata flag")
        # A scan that would hide most of a library is only ever allowed from the command line, by somebody who has read its report.
        return start(f"catalog-scan:{root_slug}", lambda: scan_catalog(
            database=config.database,
            root_slug=root_slug,
            root_path=config.roots[root_slug],
            root_kind=root_kind,
            apply=True,
            metadata_enabled=metadata_enabled,
            batch_size=batch_size,
            allow_mass_missing=False,
        ), root=root_slug)

    @router.post("/v1/metadata-worker")
    async def start_metadata_worker(request: Request) -> Response:
        """Read one batch of the queue; the panel asks again while it shrinks."""
        limit = _number(await job_payload(request, config), "limit", 200, 1, 100000)
        return start("metadata-worker", lambda: run_metadata_worker(
            database=config.database,
            roots=config.roots,
            limit=limit,
            timeout_seconds=30.0,
            ffprobe_path=ffprobe_for(config.stereo.ffmpeg_path),
        ), limit=limit)

    @router.post("/v1/title-worker")
    async def start_title_worker(request: Request) -> Response:
        """Look up the genre and the year of one batch of films and series."""
        payload = await job_payload(request, config)
        limit = _number(payload, "limit", 50, 1, 5000)
        root_slug = payload.get("root", "movies")
        if not isinstance(root_slug, str) or root_slug not in config.roots:
            raise HTTPException(status_code=422, detail="Unknown root")
        # A database that does not answer is said by the worker, which cannot do without it either.
        with suppress(pymysql.MySQLError):
            if await asyncio.to_thread(lookups_stopped, config):
                return JSONResponse({"status": "switched_off"})
        return start("title-worker", lambda: run_title_lookups(
            database=config.database,
            root_slug=root_slug,
            cache_path=PROJECT_ROOT / "runtime" / "filmweb-cache",
            limit=limit,
        ), limit=limit)

    @router.post("/v1/stats")
    async def operational_history(request: Request) -> Response:
        """The diary of the service, for the panel that draws it."""
        hours = _number(await job_payload(request, config), "hours", 24, 1, 24 * 30)
        sampler = app.state.stats_sampler
        samples = await asyncio.to_thread(sampler.history, hours)
        return JSONResponse(
            {
                "hours": hours,
                "interval_seconds": sampler.interval_seconds,
                "current": app.state.metrics.snapshot(max_concurrent_transfers=config.transfer.max_concurrent_transfers),
                "cache": samples[-1].get("cache", {}) if samples else {},
                "totals": summarise(samples),
                "samples": thinned(samples),
            },
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/v1/subtitle-cache")
    async def subtitle_cache_job(request: Request) -> Response:
        payload = await job_payload(request, config, 16384)
        operation = payload.get("operation", "status")
        if operation == "status":
            return JSONResponse(dict(app.state.subtitle_cache_status), headers={"Cache-Control": "no-store"})
        if operation != "start":
            raise HTTPException(status_code=422, detail="Invalid operation")
        root = payload.get("root", "all")
        mode = payload.get("mode", "missing")
        item_ids = payload.get("media_item_ids", [])
        if root != "all" and (not isinstance(root, str) or root not in config.roots):
            raise HTTPException(status_code=422, detail="Unknown catalog root")
        if mode not in {"missing", "refresh"}:
            raise HTTPException(status_code=422, detail="Invalid cache mode")
        if not isinstance(item_ids, list) or len(item_ids) > 500 or any(
            not isinstance(item_id, int) or isinstance(item_id, bool) or item_id < 1 for item_id in item_ids
        ):
            raise HTTPException(status_code=422, detail="Invalid media item identifiers")
        running = app.state.subtitle_cache_task
        if running is not None and not running.done():
            return JSONResponse(dict(app.state.subtitle_cache_status), status_code=409)
        status = {**NO_SUBTITLE_JOB, "state": "running", "finished": False, "root": root, "mode": mode}
        app.state.subtitle_cache_status = status

        async def run() -> None:
            try:
                await warm_subtitle_cache(
                    config, status, app.state.subtitle_job_semaphore,
                    root_slug=None if root == "all" else root,
                    item_ids=list(dict.fromkeys(item_ids)),
                    refresh=mode == "refresh",
                )
            except asyncio.CancelledError:
                status.update(state="cancelled", finished=True, current_file="")
                raise
            except Exception:
                status.update(state="failed", finished=True, current_file="", errors=int(status["errors"]) + 1)
                LOGGER.exception("subtitle cache job failed", extra={"event": "subtitle_cache_failed"})

        app.state.subtitle_cache_task = asyncio.create_task(run(), name="subtitle-cache")
        return JSONResponse(dict(status), status_code=202)

    return router
