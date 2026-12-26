"""Files as they are, tracks and pictures made ready for a browser, and archives of many."""
from __future__ import annotations

import asyncio
import dataclasses
import itertools
import logging
from collections.abc import Awaitable, Callable, Mapping
from concurrent.futures import Executor
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from .audio import AudioError, playable_audio
from .config import AppConfig
from .disks import on_disk
from .grants import WEEK_SECONDS, granted_file, number, open_token, require_use
from .mediatypes import AUDIO_EXTENSIONS, mime_type_for
from .observability import RuntimeMetrics, accounted
from .paths import PathAccessError, ResolvedItem, resolve_available
from .ranges import ByteRangeError, if_range_matches, make_etag, parse_single_range
from .reserve import SMALL_BYTES, Hearing, Listener, sound_starts
from .security import MAX_TOKEN_BYTES, TokenError, TransferGrant, manifest_items
from .slots import TransferLease, download_slot, inline_slot, subject_ceiling, take_lease
from .streaming import content_disposition, file_chunks, last_modified
from .thumbnails import SMALL_IMAGE_BYTES, cached_thumbnail, generate_thumbnail, is_image, small_thumbnail
from .zipstream import async_zip_chunks

LOGGER = logging.getLogger("media_server.transfer")


async def leased_file_body(
    item: ResolvedItem, start: int, end: int, chunk_size: int, lease: TransferLease, metrics: RuntimeMetrics, thumbnail: bool = False,
    pace: Callable[[int], Awaitable[None]] | None = None,
):
    try:
        with accounted("file", metrics, thumbnail=thumbnail) as add:
            async for chunk in file_chunks(item.path, start=start, end=end, chunk_size=chunk_size, disk=item.disk):
                add(len(chunk))
                yield chunk
                if pace is not None:
                    await pace(len(chunk))
    finally:
        await lease.release()


async def _leased_zip_body(entries: tuple[ResolvedItem, ...], lease: TransferLease, metrics: RuntimeMetrics, missing: tuple[str, ...],
                           pace: Callable[[int], Awaitable[None]] | None):
    try:
        with accounted("archive", metrics) as add:
            async for chunk in async_zip_chunks(entries, missing):
                add(len(chunk))
                yield chunk
                if pace is not None:
                    await pace(len(chunk))
    finally:
        await lease.release()


def _goes_on(request: Request, etag: str, size: int) -> bool:
    """Whether a browser takes up a download where it broke: nobody else knows the mark of the file it was given."""
    try:
        wanted = parse_single_range(request.headers.get("range"), size)
    except ByteRangeError:
        return False
    return wanted is not None and wanted[0] > 0 and request.headers.get("if-range") == etag


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    values = {part.strip() for part in header.split(",")}
    return "*" in values or etag in values


async def _with_stored_manifest(app: FastAPI, grant: TransferGrant) -> TransferGrant:
    """An archive grant with its entries: the bridge keeps a long list in the database, and the token only names it."""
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


async def _archive_files(
    grant: TransferGrant, config: AppConfig, disks: Mapping[str, Executor]
) -> tuple[tuple[ResolvedItem, ...], tuple[str, ...]]:
    """An archive's files that are on the disk, and the names of those that are gone. With none left it is a 404."""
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


def file_routes(app: FastAPI, config: AppConfig) -> APIRouter:
    router = APIRouter()
    ceiling = subject_ceiling(config.transfer.max_concurrent_transfers)
    timeout = config.transfer.queue_timeout_seconds

    def claimed(grant: TransferGrant | None) -> Callable[[], None] | None:
        return None if grant is None else download_slot(app.state.subject_downloads, grant, ceiling)

    def ask_for_download(grant: TransferGrant | None) -> None:
        """Refuse now what would be refused in a moment: a page asks (HEAD) before it hands the address to the browser."""
        if slot := claimed(grant):
            slot()
        if app.state.download_semaphore.locked():
            raise HTTPException(status_code=503, detail="Serwer transferowy jest zajęty")

    async def download_lease(grant: TransferGrant | None) -> TransferLease:
        """A place among the downloads, then one among everything that is being sent."""
        # The account's own limit first: whoever is over it is refused at once instead of queueing.
        place = await take_lease(app.state.download_semaphore, timeout, claimed(grant))
        return await take_lease(app.state.transfer_semaphore, timeout, place.give_back)

    async def listener_of(token: str, request: Request, item: ResolvedItem) -> Listener | None:
        if "reserve" not in request.query_params or item.size == 0:
            return None
        reserve = number(request, "reserve", "", float, 1, WEEK_SECONDS)
        length = number(request, "length", "", float, 0.1, WEEK_SECONDS)
        playing = number(request, "playing", "1", int, 0, 1) == 1
        head = 0 if app.state.listeners.known(token) else await on_disk(item.disk, sound_starts, item.path, item.size)
        return app.state.listeners.listener(token, item.size, length, head, reserve, playing)

    async def file_response(
        item: ResolvedItem,
        request: Request,
        *,
        disposition: str,
        download_name: str,
        cache_control: str = "private, max-age=0, must-revalidate",
        grant: TransferGrant | None = None,
        semaphore: asyncio.Semaphore | None = None,
        listener: Listener | None = None,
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
        media_type = mime_type_for(item.path.suffix) or "application/octet-stream"
        saved = disposition == "attachment"
        if request.method == "HEAD":
            if saved:
                ask_for_download(grant)
            return Response(status_code=status, headers=headers, media_type=media_type)

        if saved:
            lease = await download_lease(grant)
        else:
            slot = None if grant is None else inline_slot(app.state.subject_inline, grant, ceiling)
            lease = await take_lease(semaphore or app.state.transfer_semaphore, timeout, slot)
        if listener is not None and end - start >= SMALL_BYTES:
            hearing = Hearing(listener, item, start, end, config.transfer.chunk_size, lease,
                              lambda: take_lease(app.state.transfer_semaphore, None), app.state.metrics)
            return StreamingResponse(hearing.body(), status_code=status, headers=headers, media_type=media_type, background=BackgroundTask(hearing.release))
        return StreamingResponse(
            leased_file_body(
                item, start, end, config.transfer.chunk_size, lease, app.state.metrics,
                thumbnail=semaphore is app.state.thumbnail_transfer_semaphore,
                pace=app.state.line.pace(grant.rate) if saved and grant is not None else None,
            ),
            status_code=status,
            headers=headers,
            media_type=media_type,
            background=BackgroundTask(lease.release),
        )

    @router.api_route("/v1/files/{token}", methods=["GET", "HEAD"])
    async def download_file(token: str, request: Request) -> Response:
        grant = open_token(token, config, resuming=True)
        require_use(grant, "file", "download", "play")
        item = await granted_file(grant, config, app.state.disks)
        listener = await listener_of(token, request, item) if grant.allows("play") else None
        return await file_response(item, request, disposition=grant.disposition, download_name=grant.download_name, grant=grant, listener=listener)

    @router.api_route("/v1/audio/{token}", methods=["GET", "HEAD"])
    async def play_converted_audio(token: str, request: Request) -> Response:
        """A track in a form every browser plays. Asked with HEAD it is only made ready."""
        grant = open_token(token, config)
        require_use(grant, "file", "play")
        source = await granted_file(grant, config, app.state.disks)
        if source.path.suffix.lower() not in AUDIO_EXTENSIONS:
            raise HTTPException(status_code=415, detail="Not a track")
        try:
            item = await playable_audio(source, config, app.state.audio_turn)
        except AudioError as exc:
            LOGGER.warning("a track was not converted", extra={"event": "audio_not_converted", "path": source.archive_name, "reason": str(exc)})
            raise HTTPException(status_code=415, detail="The track could not be converted") from exc
        listener = await listener_of(token, request, item)
        return await file_response(item, request, disposition="inline", download_name=f"{Path(grant.download_name).stem}.m4a", grant=grant, listener=listener)

    @router.post("/v1/reserve/{token}")
    async def hear_the_listener(token: str, request: Request) -> Response:
        listener = app.state.listeners.known(token)
        if listener is None:
            raise HTTPException(status_code=404, detail="Nobody listens with this ticket")
        ahead = number(request, "ahead", "", float, 0, WEEK_SECONDS) if "ahead" in request.query_params else None
        moved = number(request, "moved", "0", float, -WEEK_SECONDS, WEEK_SECONDS)
        playing, dry = number(request, "playing", "", int, 0, 1) == 1, number(request, "dry", "0", int, 0, 1) == 1
        listener.tell(number(request, "reserve", "", float, 1, WEEK_SECONDS), playing, ahead, moved, dry)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @router.api_route("/v1/thumbnails/{token}", methods=["GET", "HEAD"])
    async def download_thumbnail(token: str, request: Request, size: str = "") -> Response:
        grant = open_token(token, config)
        require_use(grant, "file", "thumb")
        source = await granted_file(grant, config, app.state.disks)
        make = small_thumbnail if size == "small" else generate_thumbnail
        target = None
        if make is generate_thumbnail or request.method == "HEAD":
            itself = is_image(source) and source.size <= SMALL_IMAGE_BYTES
            target = source if itself else await on_disk(source.disk, cached_thumbnail, source, config.thumbnails)
        if target is None and request.method != "HEAD":
            target = await make(source, config.thumbnails, config.stereo.ffmpeg_path, app.state.thumbnail_semaphore)
        if target is None and is_image(source):
            target = source
        if target is None:
            return Response(status_code=204, headers={"Cache-Control": "private, max-age=86400"})
        return await file_response(
            target,
            request,
            disposition="inline",
            download_name=target.path.name,
            # The bridge gives a picture the same address all day (TransferToken::file).
            cache_control="private, max-age=86400",
            semaphore=app.state.thumbnail_transfer_semaphore,
        )

    @router.api_route("/v1/archives/{token}", methods=["GET", "HEAD"])
    async def download_archive(token: str, request: Request) -> Response:
        grant = open_token(token, config)
        require_use(grant, "archive", "download")
        entries, missing = await _archive_files(await _with_stored_manifest(app, grant), config, app.state.disks)
        headers = {
            "Accept-Ranges": "none",
            "Cache-Control": "private, no-store",
            "Content-Disposition": content_disposition("attachment", grant.download_name),
        }
        if request.method == "HEAD":
            ask_for_download(grant)
            return Response(status_code=200, headers=headers, media_type="application/zip")
        lease = await download_lease(grant)
        return StreamingResponse(
            _leased_zip_body(entries, lease, app.state.metrics, missing, app.state.line.pace(grant.rate)),
            headers=headers,
            media_type="application/zip",
            background=BackgroundTask(lease.release),
        )

    @router.post("/v1/archives")
    async def download_archive_form(request: Request) -> Response:
        """The same with the token in a form: a long list of files does not fit in an address."""
        limit = MAX_TOKEN_BYTES + 1024
        too_large = HTTPException(status_code=413, detail="Żądanie jest zbyt duże")
        length = request.headers.get("content-length")
        if length and (not length.isdigit() or int(length) > limit):
            raise too_large
        # Part by part, so that a request which does not say its length is let go as soon as it is too long.
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                raise too_large
        try:
            token = parse_qs(body.decode("ascii"), keep_blank_values=True, strict_parsing=True)["token"][0]
        except (UnicodeDecodeError, ValueError, KeyError, IndexError) as exc:
            raise HTTPException(status_code=400, detail="Brak uprawnienia transferowego") from exc
        return await download_archive(token, request)

    return router
