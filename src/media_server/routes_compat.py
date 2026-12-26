"""Films and subtitles a browser cannot play by itself, made playable on the way."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import anyio
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from .compatible_stream import (
    AUDIO_PROFILE_NAMES,
    VIDEO_PROFILE_NAMES,
    CompatibleProcessRegistry,
    compatible_media_chunks,
    resolve_seek_plan,
)
from .config import AppConfig
from .disks import on_disk
from .ffmpeg_process import StereoTranscodeError
from .grants import granted_file, open_token, require_use
from .media_info import copies_video, probe_media_info
from .observability import RuntimeMetrics, accounted
from .paths import ResolvedItem
from .security import TransferGrant
from .sidecars import find_external_subtitle
from .slots import SubjectStreams, TransferLease, take_lease
from .streaming import content_disposition
from .subtitle_pictures import (
    EmptySubtitleTrack,
    find_picture_track,
    picture_frame_file,
    render_subtitle_pictures,
)
from .webvtt import extract_subtitle_webvtt

LOGGER = logging.getLogger("media_server.transfer")

# How long a picture-subtitle track that could not be drawn is answered "failed" before a request may start the work
# again. One that turned out empty stays empty for as long as the film is what it was, which its key says.
_PICTURE_RETRY_SECONDS = 15 * 60
_PICTURE_FAILURES_KEPT = 2000
_WEEK = 604800


def _number(request: Request, name: str, default: str, kind: Callable[[str], Any], low: float, high: float) -> Any:
    """A number out of the address, within its limits: "nan" and "inf" are within none."""
    try:
        value = kind(request.query_params.get(name, default))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid {name}") from exc
    if not low <= value <= high:
        raise HTTPException(status_code=422, detail=f"Invalid {name}")
    return value


def _choice(request: Request, name: str, default: str, known: Any) -> str:
    value = request.query_params.get(name, default)
    if value not in known:
        raise HTTPException(status_code=422, detail=f"Invalid {name}")
    return value


def _picture_track(media_info: dict[str, Any], subtitle_track: int) -> dict[str, Any] | None:
    tracks = media_info.get("subtitle_tracks", [])
    return next((track for track in tracks if int(track.get("index", -1)) == subtitle_track and track.get("image")), None)


async def _watch_disconnect(request: Request, processes: CompatibleProcessRegistry, stream_id: str, generation: int) -> None:
    """Stop a stream whose viewer is gone: the body sleeps inside ``yield`` and would hold FFmpeg and its place for hours."""
    while True:
        message = await request.receive()
        if message["type"] == "http.disconnect":
            if stream_id and await processes.is_current(stream_id, generation):
                await processes.retire(stream_id)
            return


async def _leased_body(
    body,
    lease: TransferLease,
    metrics: RuntimeMetrics,
    request: Request,
    processes: CompatibleProcessRegistry,
    stream_id: str,
    generation: int,
    streams: SubjectStreams | None = None,
    subject: str = "",
):
    # A single reader owns ``receive`` for the life of the response.
    watchdog = asyncio.create_task(_watch_disconnect(request, processes, stream_id, generation))
    try:
        with accounted("compatible", metrics) as add:
            async for chunk in body:
                add(len(chunk))
                yield chunk
    finally:
        # Starlette cancels this response through an anyio scope, and anyio then cancels every later ``await`` in it too:
        # unshielded, the cleanup would stop at its first line, with FFmpeg running and the place taken.
        with anyio.CancelScope(shield=True):
            try:
                if not watchdog.done():
                    watchdog.cancel()
                await asyncio.gather(watchdog, return_exceptions=True)
                close = getattr(body, "aclose", None)
                if close is not None:
                    await close()
            finally:
                await _release_stream(lease, processes, stream_id, generation, streams, subject)


async def _release_stream(
    lease: TransferLease, processes: CompatibleProcessRegistry, stream_id: str, generation: int, streams: SubjectStreams | None, subject: str,
) -> None:
    """Give back what one response held. Calling it twice is harmless."""
    if stream_id:
        await processes.discard_lease(stream_id, generation, lease)
    if streams is not None:
        await streams.release(subject, stream_id, generation)
    await lease.release()


def beside(track: dict[str, Any]) -> bool:
    """Text of a file that lies beside the film."""
    return track.get("source") == "external" and bool(track.get("supported")) and not track.get("image")


def compat_routes(app: FastAPI, config: AppConfig) -> APIRouter:
    router = APIRouter()

    async def opened(token: str, *also: str) -> tuple[TransferGrant, ResolvedItem]:
        """The film every route here is about."""
        grant = open_token(token, config)
        require_use(grant, "file", "compat", *also)
        source = await granted_file(grant, config, app.state.disks)
        if config.stereo.ffmpeg_path is None:
            raise HTTPException(status_code=503, detail="Compatibility mode is not configured")
        return grant, source

    @router.get("/v1/stereo-info/{token}")
    async def compatible_stereo_info(token: str) -> Response:
        grant, source = await opened(token, "subs")
        info = await probe_media_info(source, config.stereo)
        if grant.uses == {"subs"}:
            # For a film played as it is: the text files beside it, which cost nothing. What is inside the film would have to be read out of all of it.
            info = {"audio_tracks": [], "subtitle_tracks": [track for track in info.get("subtitle_tracks", []) if beside(track)]}
        return JSONResponse(info, headers={"Cache-Control": "private, no-store"})

    @router.get("/v1/stereo-keyframe/{token}")
    async def compatible_keyframe(token: str, request: Request) -> Response:
        """Where a copied picture can really start: the player asks here first, and then for that very place."""
        _grant, source = await opened(token)
        video_profile = _choice(request, "video_profile", "native_copy", VIDEO_PROFILE_NAMES)
        start_seconds = _number(request, "start_seconds", "0", float, 0, _WEEK)
        media_info = await probe_media_info(source, config.stereo)
        seek_seconds = resolved = start_seconds
        if start_seconds > 0 and copies_video(media_info.get("video_codec"), video_profile, media_info.get("video_pixel_format")):
            seek_seconds, resolved = await resolve_seek_plan(source, config.stereo, start_seconds, media_info.get("duration_seconds"))
        # ``seek_seconds`` comes back word for word in the request for the stream: ``start_seconds`` there would step back a keyframe.
        return JSONResponse(
            {"requested_seconds": start_seconds, "seek_seconds": seek_seconds, "start_seconds": resolved},
            headers={"Cache-Control": "private, max-age=300"},
        )

    @router.get("/v1/subtitle-pictures/{token}")
    async def compatible_subtitle_pictures(token: str, request: Request) -> Response:
        """When each picture of a subtitle track appears. Drawing a whole track takes a while: until it is done the answer is 202."""
        _grant, source = await opened(token)
        subtitle_track = _number(request, "subtitle_track", "-1", int, 0, 63)
        media_info = await probe_media_info(source, config.stereo)
        track = _picture_track(media_info, subtitle_track)
        if track is None:
            raise HTTPException(status_code=422, detail="Subtitle track is not a picture track")
        _directory, manifest = await on_disk(source.disk, find_picture_track, source, config.stereo, subtitle_track)
        if manifest is not None:
            return JSONResponse(manifest, headers={"Cache-Control": "private, max-age=3600"})
        key = f"pictures\0{source.path}\0{source.mtime_ns}\0{subtitle_track}"
        failures: dict[str, tuple[str, float]] = app.state.picture_failures
        if key in failures:
            state, noted = failures[key]
            if state == "empty" or time.monotonic() - noted < _PICTURE_RETRY_SECONDS:
                # Not a 202, which means "ask again": the player stops asking.
                return JSONResponse(
                    {
                        "status": state,
                        "subtitle_track": subtitle_track,
                        "detail": "Subtitle track holds no pictures" if state == "empty" else "Subtitle pictures could not be rendered",
                    },
                    status_code=422,
                    headers={"Cache-Control": "no-store"},
                )
            del failures[key]
        running = app.state.picture_jobs.get(key)
        if running is None or running.done():
            width, height = media_info.get("video_width"), media_info.get("video_height")
            size = (int(width), int(height)) if width and height else None

            def note(state: str) -> None:
                failures.pop(key, None)
                failures[key] = (state, time.monotonic())
                while len(failures) > _PICTURE_FAILURES_KEPT:
                    failures.pop(next(iter(failures)))

            async def render() -> None:
                try:
                    await render_subtitle_pictures(source, config.stereo, subtitle_track, size, app.state.subtitle_semaphore, track)
                except EmptySubtitleTrack:
                    note("empty")
                except (StereoTranscodeError, OSError):
                    note("failed")
                    LOGGER.warning("subtitle picture render failed", extra={"event": "subtitle_pictures_failed", "track": subtitle_track})
                finally:
                    app.state.picture_jobs.pop(key, None)

            app.state.picture_jobs[key] = asyncio.create_task(render(), name="subtitle-pictures")
        return JSONResponse(
            {"status": "rendering", "subtitle_track": subtitle_track}, status_code=202, headers={"Cache-Control": "no-store"},
        )

    @router.get("/v1/subtitle-picture/{token}")
    async def compatible_subtitle_picture(token: str, request: Request) -> Response:
        """One picture, by the name the list above gave it."""
        _grant, source = await opened(token)
        subtitle_track = _number(request, "subtitle_track", "-1", int, 0, 63)
        frame = request.query_params.get("frame", "")
        if re.fullmatch(r"\d{6}", frame) is None:
            raise HTTPException(status_code=422, detail="Invalid subtitle picture")
        directory, manifest = await on_disk(source.disk, find_picture_track, source, config.stereo, subtitle_track)
        if manifest is None:
            raise HTTPException(status_code=404, detail="Subtitle pictures are not rendered")
        image = await asyncio.to_thread(picture_frame_file, directory, manifest, frame)
        if image is None:
            raise HTTPException(status_code=404, detail="No such subtitle picture")
        return Response(
            await asyncio.to_thread(image.read_bytes),
            media_type="image/png",
            headers={"Cache-Control": "private, max-age=86400, immutable"},
        )

    @router.get("/v1/subtitles/{token}")
    async def compatible_subtitles(token: str, request: Request) -> Response:
        grant, source = await opened(token, "subs")
        subtitle_track = _number(request, "subtitle_track", "-1", int, 0, 63)
        start_seconds = _number(request, "start_seconds", "0", float, 0, _WEEK)
        media_info = await probe_media_info(source, config.stereo)
        offered = beside if grant.uses == {"subs"} else lambda track: bool(track.get("supported"))
        if subtitle_track not in {int(track["index"]) for track in media_info.get("subtitle_tracks", []) if offered(track)}:
            raise HTTPException(status_code=422, detail="Subtitle track cannot be converted")
        # A file beside the film is found by the server: a request names a track by its number, and never a file.
        sidecar = await find_external_subtitle(source, media_info, subtitle_track)
        try:
            payload = await extract_subtitle_webvtt(
                source, config.stereo, subtitle_track, start_seconds, app.state.subtitle_semaphore, sidecar,
                frame_rate=media_info.get("video_frame_rate"),
            )
        except StereoTranscodeError as exc:
            raise HTTPException(status_code=422, detail="Subtitle conversion failed") from exc
        return Response(payload, media_type="text/vtt", headers={"Cache-Control": "private, max-age=3600, must-revalidate"})

    @router.api_route("/v1/stereo/{token}", methods=["GET", "DELETE"])
    async def compatible_stereo(token: str, request: Request) -> Response:
        grant, source = await opened(token)
        processes: CompatibleProcessRegistry = app.state.compatible_processes
        subject = grant.subject or ""
        stream_id = request.query_params.get("stream_id", "")
        if stream_id and re.fullmatch(r"[A-Za-z0-9_-]{8,80}", stream_id) is None:
            raise HTTPException(status_code=422, detail="Invalid stream identifier")
        # Without its name a stream could not be counted towards the limit of the account, nor stopped.
        if not stream_id and (request.method == "DELETE" or (subject and grant.max_streams > 0)):
            raise HTTPException(status_code=422, detail="Stream identifier is required")
        # The player chooses the name, so it is kept apart from the names of other accounts.
        if stream_id and subject:
            stream_id = f"{subject}\x1f{stream_id}"
        if request.method == "DELETE":
            await processes.retire(stream_id)
            return Response(status_code=204, headers={"Cache-Control": "no-store"})

        start_seconds = _number(request, "start_seconds", "0", float, 0, _WEEK)
        audio_track = _number(request, "audio_track", "0", int, 0, 31)
        audio_profile = _choice(request, "audio_profile", "stereo_standard", AUDIO_PROFILE_NAMES)
        video_profile = _choice(request, "video_profile", "native_copy", VIDEO_PROFILE_NAMES)
        media_info = await probe_media_info(source, config.stereo)
        video_codec = media_info.get("video_codec")
        generation = await processes.begin(stream_id) if stream_id else 0
        streams: SubjectStreams | None = app.state.subject_streams if subject and grant.max_streams > 0 else None
        if streams and not await streams.try_claim(subject, stream_id, generation, grant.max_streams, processes):
            raise HTTPException(status_code=429, detail="Przekroczono limit równoczesnych strumieni dla konta")
        try:
            lease = await take_lease(app.state.stereo_semaphore, config.transfer.queue_timeout_seconds)
        except HTTPException:
            if streams:
                await streams.release(subject, stream_id, generation)
            raise

        raw_body = compatible_media_chunks(
            source,
            config.stereo,
            config.transfer.chunk_size,
            start_seconds,
            audio_track,
            video_codec if isinstance(video_codec, str) else None,
            audio_profile,
            video_profile,
            stream_id,
            generation,
            processes,
            media_info.get("video_pixel_format"),
        )
        try:
            if stream_id and not await processes.bind_lease(stream_id, generation, lease):
                raise HTTPException(status_code=409, detail="Compatibility stream was superseded")
            first_chunk = await anext(raw_body)
        except BaseException as exc:
            with anyio.CancelScope(shield=True):
                with suppress(Exception):
                    await raw_body.aclose()
                await _release_stream(lease, processes, stream_id, generation, streams, subject)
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
            # For a viewer gone before the body was ever asked for: a generator that never started never cleans up.
            with suppress(RuntimeError):
                await raw_body.aclose()
            await _release_stream(lease, processes, stream_id, generation, streams, subject)

        return StreamingResponse(
            _leased_body(prepared_body(), lease, app.state.metrics, request, processes, stream_id, generation, streams, subject),
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": content_disposition("inline", f"{source.path.stem}.compatible.mp4"),
            },
            media_type="video/mp4",
            background=BackgroundTask(release_after_response),
        )

    return router
