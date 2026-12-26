"""A film made playable while it is being watched, and the streams that are running."""
from __future__ import annotations

import asyncio
import itertools
import subprocess
import time
from collections.abc import AsyncIterator
from typing import Any

import anyio

from .config import StereoConfig
from .disks import on_disk
from .ffmpeg_process import OutputTooLarge, StereoTranscodeError, run_ffmpeg, stop_process
from .media_info import ProbeBusy, copies_video, probe_slot
from .paths import ResolvedItem

_MP4_VIDEO_TAGS = {"hevc": "hvc1", "h265": "hvc1", "av1": "av01", "av01": "av01", "vp9": "vp09", "vp09": "vp09"}
_SEEK_PLAN_CACHE: dict[tuple[str, int, int, float], tuple[float, float]] = {}
AUDIO_PROFILE_NAMES = frozenset({"stereo_low", "stereo_standard", "stereo_high", "surround_aac"})
VIDEO_PROFILE_NAMES = frozenset({"native_copy", "h264_fallback"})
# FFmpeg is throttled by whatever the browser consumes, and the operating system pipe between them only holds tens of
# kilobytes.
_MAX_SEEK_OVERSHOOT_SECONDS = 4.0
_PIPE_LIMIT_BYTES = 4 * 1024 * 1024
_READAHEAD_BYTES = 48 * 1024 * 1024


class CompatibleProcessRegistry:
    """Own every cancellable resource used by one browser viewer generation."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        # One sequence for all streams: a name used again never meets the number of its former self.
        self._numbers = itertools.count(1)
        self._generations: dict[str, int] = {}
        self._processes: dict[str, tuple[int, asyncio.subprocess.Process]] = {}
        self._leases: dict[str, tuple[int, Any]] = {}

    def __bool__(self) -> bool:
        """Whether a film is being converted for somebody right now."""
        return bool(self._processes)

    async def begin(self, stream_id: str) -> int:
        previous: asyncio.subprocess.Process | None = None
        previous_lease: Any | None = None
        async with self._lock:
            generation = next(self._numbers)
            self._generations[stream_id] = generation
            registered = self._processes.pop(stream_id, None)
            if registered is not None:
                previous = registered[1]
            registered_lease = self._leases.pop(stream_id, None)
            if registered_lease is not None:
                previous_lease = registered_lease[1]
        operations = []
        if previous is not None:
            operations.append(stop_process(previous))
        if previous_lease is not None:
            operations.append(previous_lease.release())
        if operations:
            # Both entries are already out of the registry, so nobody else will stop that FFmpeg or return that slot.
            with anyio.CancelScope(shield=True):
                await asyncio.gather(*operations, return_exceptions=True)
        return generation

    async def retire(self, stream_id: str) -> None:
        """Stop what the stream holds for good: nothing follows it, so its counter goes as well."""
        generation = await self.begin(stream_id)
        async with self._lock:
            self._prune(stream_id, generation)

    async def bind_lease(self, stream_id: str, generation: int, lease: Any) -> bool:
        async with self._lock:
            if self._generations.get(stream_id) != generation:
                return False
            self._leases[stream_id] = (generation, lease)
            return True

    async def discard_lease(self, stream_id: str, generation: int, lease: Any) -> None:
        async with self._lock:
            registered = self._leases.get(stream_id)
            if registered == (generation, lease):
                self._leases.pop(stream_id, None)
            self._prune(stream_id, generation)

    async def attach(self, stream_id: str, generation: int, process: asyncio.subprocess.Process) -> bool:
        async with self._lock:
            if self._generations.get(stream_id) != generation:
                return False
            self._processes[stream_id] = (generation, process)
            return True

    async def discard(self, stream_id: str, generation: int, process: asyncio.subprocess.Process) -> None:
        async with self._lock:
            registered = self._processes.get(stream_id)
            if registered == (generation, process):
                self._processes.pop(stream_id, None)
            self._prune(stream_id, generation)

    def _prune(self, stream_id: str, generation: int) -> None:
        """Drop the generation counter once no process or lease references it."""
        if (
            self._generations.get(stream_id) == generation
            and stream_id not in self._processes
            and stream_id not in self._leases
        ):
            self._generations.pop(stream_id, None)

    async def is_current(self, stream_id: str, generation: int) -> bool:
        async with self._lock:
            return self._generations.get(stream_id) == generation

    async def close_all(self) -> None:
        async with self._lock:
            processes = [entry[1] for entry in self._processes.values()]
            leases = [entry[1] for entry in self._leases.values()]
            self._processes.clear()
            self._leases.clear()
            self._generations.clear()
        await asyncio.gather(
            *(stop_process(process) for process in processes),
            *(lease.release() for lease in leases),
            return_exceptions=True,
        )


def _audio_profile(profile: str, config: StereoConfig) -> tuple[int | None, int]:
    profiles = {"stereo_low": (2, 128), "stereo_standard": (2, config.bitrate_kbps), "stereo_high": (2, 320), "surround_aac": (None, 512)}
    return profiles.get(profile, profiles["stereo_standard"])


async def _seek_landing(item: ResolvedItem, config: StereoConfig, seek_seconds: float) -> float | None:
    """Report the exact instant a copied stream begins for a given seek request."""
    if config.ffmpeg_path is None:
        return None
    command = [
        config.ffmpeg_path, "-nostdin", "-hide_banner", "-loglevel", "error",
        "-noaccurate_seek", "-ss", f"{seek_seconds:.3f}", "-copyts",
        "-i", str(item.path),
        "-map", "0:V:0", "-c", "copy", "-frames:v", "1", "-f", "framemd5", "-",
    ]
    try:
        async with probe_slot():
            returncode, stdout, _ = await run_ffmpeg(command, 20, output=1024 * 1024, urgent=True)
    except (OSError, OutputTooLarge, TimeoutError, ProbeBusy):
        return None
    if returncode != 0:
        return None
    scale = 1.0
    for line in stdout.decode("ascii", errors="ignore").splitlines():
        stripped = line.strip()
        if stripped.startswith("#tb"):
            numerator, _, denominator = stripped.split()[-1].partition("/")
            try:
                scale = int(numerator) / int(denominator)
            except (ValueError, ZeroDivisionError):
                return None
            continue
        if stripped.startswith("#") or not stripped:
            continue
        fields = [field.strip() for field in stripped.split(",")]
        if len(fields) < 3:
            continue
        try:
            return int(fields[2]) * scale
        except ValueError:
            return None
    return None


async def resolve_seek_plan(
    item: ResolvedItem,
    config: StereoConfig,
    target_seconds: float,
    duration_seconds: float | None = None,
) -> tuple[float, float]:
    """Choose the seek request that starts a copied stream closest to the click."""
    if target_seconds <= 0:
        return 0.0, 0.0
    try:
        # Off the event loop: on a network share one stat is a round trip.
        info = await on_disk(item.disk, item.path.stat)
        cache_key = (str(item.path), info.st_mtime_ns, info.st_size, round(target_seconds, 3))
    except OSError:
        cache_key = (str(item.path), 0, 0, round(target_seconds, 3))
    if (memoized := _SEEK_PLAN_CACHE.get(cache_key)) is not None:
        return memoized

    landing = await _seek_landing(item, config, target_seconds)
    if landing is None:
        return target_seconds, target_seconds
    plan = (target_seconds, landing)

    # Landing far behind the click means the index is sparse here.
    shortfall = target_seconds - landing
    if shortfall > 2.0:
        ceiling = None if duration_seconds is None else duration_seconds - 2.0
        probe = target_seconds + shortfall + 0.25
        if ceiling is None or probe <= ceiling:
            forward = await _seek_landing(item, config, probe)
            # Overshooting skips material the viewer asked to see, so a later
            # landing only wins when it is both closer and barely past the click.
            overshoot = 0.0 if forward is None else forward - target_seconds
            if (
                forward is not None
                and abs(forward - target_seconds) < shortfall
                and overshoot <= _MAX_SEEK_OVERSHOOT_SECONDS
            ):
                plan = (probe, forward)

    if len(_SEEK_PLAN_CACHE) >= 4096:
        _SEEK_PLAN_CACHE.pop(next(iter(_SEEK_PLAN_CACHE)))
    _SEEK_PLAN_CACHE[cache_key] = plan
    return plan


def compatible_stream_command(
    item: ResolvedItem,
    config: StereoConfig,
    start_seconds: float = 0.0,
    audio_track: int = 0,
    video_codec: str | None = None,
    audio_profile: str = "stereo_standard",
    video_profile: str = "native_copy",
    pixel_format: str | None = None,
) -> list[str]:
    """Build a shell-free FFmpeg command for an immediately playable fragmented MP4."""
    if config.ffmpeg_path is None:
        raise StereoTranscodeError("FFmpeg compatibility mode is not configured")
    command = [
        config.ffmpeg_path,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
    ]
    normalized_codec = (video_codec or "").lower()
    copy_video = copies_video(video_codec, video_profile, pixel_format)
    transcode_video = not copy_video
    # Seek on the input only. Trimming a copied stream on the output side keeps the preceding keyframe but drops every
    # inter frame up to the cut, stranding the browser on one still picture for a whole group of pictures.
    if start_seconds > 0:
        command.extend(["-ss", f"{start_seconds:.3f}", *(["-noaccurate_seek"] if copy_video else [])])
    cuda_decode = transcode_video and config.video_encoder == "h264_nvenc" and normalized_codec in {"hevc", "h265"}
    if cuda_decode:
        command.extend(["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"])
    command.extend(["-i", str(item.path)])
    command.extend(
        [
            "-map",
            # The capital letter leaves out a cover, which is a picture stream too.
            "0:V:0",
            "-map",
            f"0:a:{audio_track}?",
            "-map_metadata",
            "-1",
        ]
    )
    if copy_video:
        command.extend(["-c:v", "copy"])
        if tag := _MP4_VIDEO_TAGS.get(normalized_codec):
            command.extend(["-tag:v", tag])
    else:
        if config.video_encoder == "h264_nvenc":
            # The card encodes H.264 from 8 bits only.
            command.extend(["-vf", "scale_cuda=format=nv12"] if cuda_decode else ["-pix_fmt", "yuv420p"])
            command.extend(["-c:v", "h264_nvenc", "-preset", "p1", "-tune", "ll", "-rc", "constqp",
                            "-qp", "26", "-g", "48"])
        else:
            command.extend(
                ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-crf", "23", "-pix_fmt", "yuv420p", "-g", "48"]
            )
    channels, audio_bitrate = _audio_profile(audio_profile, config)
    # No ``first_pts=0``: it pins the transcoded audio to timestamp zero.
    layouts = "" if channels is not None else ",aformat=channel_layouts=mono|stereo|3.0|4.0|5.0|5.1|7.1"
    audio_options = ["-c:a", "aac", *(["-ac", str(channels)] if channels is not None else []), "-af", f"aresample=48000:async=1000{layouts}", "-b:a", f"{audio_bitrate}k"]
    command.extend(
        [
            *audio_options,
            "-avoid_negative_ts",
            "make_zero",
            "-fps_mode:v",
            "passthrough",
            "-movflags",
            "+frag_keyframe+empty_moov+default_base_moof",
            "-frag_duration",
            "2000000",
            "-f",
            "mp4",
            "pipe:1",
        ]
    )
    return command


async def compatible_media_chunks(
    item: ResolvedItem,
    config: StereoConfig,
    chunk_size: int,
    start_seconds: float = 0.0,
    audio_track: int = 0,
    video_codec: str | None = None,
    audio_profile: str = "stereo_standard",
    video_profile: str = "native_copy",
    stream_id: str = "",
    stream_generation: int = 0,
    process_registry: CompatibleProcessRegistry | None = None,
    pixel_format: str | None = None,
) -> AsyncIterator[bytes]:
    """Remux or transcode video and downmix selected audio while the response is consumed."""
    command = compatible_stream_command(
        item, config, start_seconds, audio_track, video_codec, audio_profile, video_profile, pixel_format
    )
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=_PIPE_LIMIT_BYTES,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        raise StereoTranscodeError("FFmpeg compatibility stream could not start") from exc
    if stream_id and process_registry is not None:
        attached = await process_registry.attach(stream_id, stream_generation, process)
        if not attached:
            await stop_process(process)
            raise StereoTranscodeError("Compatibility stream was superseded by a newer seek")

    if process.stdout is None:
        await stop_process(process)
        raise StereoTranscodeError("FFmpeg did not expose its output stream")

    deadline = time.monotonic() + config.timeout_seconds
    stderr_task = asyncio.create_task(process.stderr.read()) if process.stderr is not None else None
    stderr = b""
    # Let FFmpeg run ahead of the browser instead of being throttled by the small operating system pipe.
    stdout = process.stdout
    buffer: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=max(4, _READAHEAD_BYTES // max(1, chunk_size)))

    async def fill() -> None:
        # The end marker waits for room like everything else: one that did not fit was lost, and the
        # viewer waited for the end of the film for ever. A cancelled pump has nobody left to tell.
        try:
            while block := await stdout.read(chunk_size):
                await buffer.put(block)
        except Exception:
            await buffer.put(None)
            raise
        await buffer.put(None)

    fill_task = asyncio.create_task(fill())
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StereoTranscodeError("FFmpeg compatibility stream timed out")
            try:
                chunk = await asyncio.wait_for(buffer.get(), timeout=remaining)
            except TimeoutError as exc:
                raise StereoTranscodeError("FFmpeg compatibility stream timed out") from exc
            if chunk is None:
                break
            yield chunk
        await fill_task
        return_code = await process.wait()
        if stderr_task is not None:
            stderr = await stderr_task
        if return_code != 0:
            if stream_id and process_registry is not None and not await process_registry.is_current(stream_id, stream_generation):
                return
            detail = stderr.decode("utf-8", errors="replace").replace(str(item.path), "<media>").strip()
            if len(detail) > 1200:
                detail = detail[-1200:]
            suffix = f": {detail}" if detail else ""
            raise StereoTranscodeError(f"FFmpeg compatibility stream failed (exit {return_code}){suffix}")
    finally:
        # A viewer who leaves mid-stream gets this body cancelled through an anyio cancel scope, and anyio cancels
        # every later ``await`` in that scope too — this one included.
        with anyio.CancelScope(shield=True):
            if not fill_task.done():
                fill_task.cancel()
            await asyncio.gather(fill_task, return_exceptions=True)
            await stop_process(process)
            if stream_id and process_registry is not None:
                await process_registry.discard(stream_id, stream_generation, process)
            if stderr_task is not None and not stderr_task.done():
                stderr_task.cancel()
