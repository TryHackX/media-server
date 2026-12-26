"""What a film is made of, read out of its container by FFmpeg."""
from __future__ import annotations

import asyncio
import math
import re
import weakref
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from .config import StereoConfig
from .disks import on_disk
from .ffmpeg_process import ffmpeg_reason, run_ffmpeg
from .paths import ResolvedItem
from .sidecars import external_subtitle_files, sidecar_track

_DURATION_PATTERN = re.compile(rb"Duration:\s*(\d{1,3}):(\d{2}):(\d{2}(?:\.\d+)?)")
# FFmpeg puts the container's own stream id in brackets, and where it puts it depends on the container: Matroska
# writes `#0:1(pol):`, while MP4 and the transport streams write `#0:1[0x2](und):` — the id *before* the language.
_STREAM_PATTERN = re.compile(
    rb"Stream #\d+:(?P<stream>\d+)(?:\[[^]]+\])?(?:\((?P<language>[^)]+)\))?(?:\[[^]]+\])?: "
    rb"(?P<kind>Video|Audio|Subtitle): (?P<codec>[^,\s]+)(?P<details>[^\r\n]*)"
)
# "Lektor", "Dubbing", "Forced": what the file calls the track, on a line of its own under the stream's.
_TRACK_TITLE = re.compile(rb"^ +title +: (?P<title>[^\r\n]+)", re.MULTILINE)
_TEXT_SUBTITLE_CODECS = {"ass", "mov_text", "ssa", "subrip", "text", "webvtt"}
# Subtitles that are pictures of text rather than text.
IMAGE_SUBTITLE_CODECS = frozenset(
    {"hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub", "xsub", "dvb_subtitle"}
)
# Frame rates FFmpeg prints rounded ("23.98 fps") that are really NTSC fractions.
_NTSC_RATES = (24, 30, 48, 60, 120)
_NATIVE_COPY_VIDEO_CODECS = {"h264", "avc1", "hevc", "h265", "av1", "av01", "vp9", "vp09"}
_PROBE_CACHE: dict[tuple[str, int, int, int], dict[str, Any]] = {}
# The short FFmpeg runs that answer a question about a film — where a seek lands, what streams it has.
_PROBE_SLOTS = 4
_PROBE_QUEUE_SECONDS = 15.0
# How long FFmpeg gets to describe a film.
_PROBE_SECONDS = 12.0
_BACKGROUND_PROBE_SECONDS = 60.0
# One gate per event loop: an asyncio primitive belongs to the loop it first
# waited on, and the tests run many loops in one process.
_PROBE_GATES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()
# Transport and program streams: where their clock starts depends on the tracks FFmpeg reads together.
RESTAMPED_SUFFIXES = frozenset({".ts", ".m2ts", ".mts", ".vob", ".mpg", ".mpeg"})


class ProbeBusy(Exception):
    """Every probe slot stayed taken for longer than a probe is worth waiting."""


def _probe_gate() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    gate = _PROBE_GATES.get(loop)
    if gate is None:
        gate = _PROBE_GATES[loop] = asyncio.Semaphore(_PROBE_SLOTS)
    return gate


@asynccontextmanager
async def probe_slot():
    gate = _probe_gate()
    try:
        await asyncio.wait_for(gate.acquire(), timeout=_PROBE_QUEUE_SECONDS)
    except TimeoutError as exc:
        raise ProbeBusy from exc
    try:
        yield
    finally:
        gate.release()


# What a browser decodes of H.264; High 10 and 4:2:2 play nowhere.
_BROWSER_H264_PIXELS = frozenset({"yuv420p", "yuvj420p"})


def copies_video(video_codec: str | None, video_profile: str = "native_copy", pixel_format: str | None = None) -> bool:
    """Report whether the picture is passed through untouched rather than re-encoded. An unknown pixel format is copied."""
    normalized_codec = (video_codec or "").lower()
    if normalized_codec in {"h264", "avc1"}:
        return pixel_format is None or pixel_format in _BROWSER_H264_PIXELS
    return video_codec is None or (normalized_codec in _NATIVE_COPY_VIDEO_CODECS and video_profile != "h264_fallback")


class ProbeFailed(Exception):
    """FFmpeg gave no description of a film; the message says why."""


async def _probe_header(item: ResolvedItem, config: StereoConfig, deadline: float) -> bytes:
    """What FFmpeg says about the film's container (its stderr for ``-i``), or ``ProbeFailed``."""
    if config.ffmpeg_path is None:
        raise ProbeFailed("FFmpeg is not configured")
    try:
        async with probe_slot():
            _, _, stderr = await run_ffmpeg([config.ffmpeg_path, "-nostdin", "-hide_banner", "-i", str(item.path)], deadline, urgent=True)
    except ProbeBusy as exc:
        raise ProbeFailed(f"no probe slot came free within {_PROBE_QUEUE_SECONDS:g} s") from exc
    except TimeoutError as exc:
        raise ProbeFailed(f"FFmpeg did not describe the file within {deadline:g} s") from exc
    except OSError as exc:
        raise ProbeFailed(f"FFmpeg could not be started: {exc}") from exc
    return stderr


async def _probe_stderr(item: ResolvedItem, config: StereoConfig) -> bytes | None:
    try:
        return await _probe_header(item, config, _PROBE_SECONDS)
    except ProbeFailed:
        return None


# The line FFmpeg starts a description of a container it could open with.
_FFMPEG_INPUT = re.compile(rb"^Input #\d+, ", re.MULTILINE)


def _duration(stderr: bytes) -> float | None:
    match = _DURATION_PATTERN.search(stderr)
    if match is None:
        return None
    hours, minutes, seconds = match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    return duration if math.isfinite(duration) and 0 < duration <= 604800 else None


def _stream_facts(codec: str, details: str) -> dict[str, Any]:
    """What ffmpeg reported about one stream, as data rather than as a sentence."""
    facts: dict[str, Any] = {"codec": codec.lower()}
    channel = re.search(r",\s*(mono|stereo|\d+\.\d+(?:\(side\))?)\b", details, re.IGNORECASE)
    if channel is not None:
        facts["channel_layout"] = channel.group(1).replace("(side)", "").lower()
    bitrate = re.search(r",\s*(\d+)\s*kb/s", details)
    if bitrate is not None:
        facts["bitrate_kbps"] = int(bitrate.group(1))
    if re.search(r"\(default\)", details):
        facts["default"] = True
    if re.search(r"\(forced\)", details):
        facts["forced"] = True
    return facts


def stream_frame_rate(details: str) -> str | None:
    """The frame rate in FFmpeg's description of a video stream, as FFmpeg will read it back."""
    match = re.search(r"(\d+(?:\.\d+)?)\s+fps\b", details) or re.search(r"(\d+(?:\.\d+)?)\s+tbr\b", details)
    if match is None:
        return None
    value = float(match.group(1))
    if not 1.0 <= value <= 1000.0:
        return None
    for nominal in _NTSC_RATES:
        if abs(value - nominal * 1000 / 1001) < 0.006:
            return f"{nominal * 1000}/1001"
    if abs(value - round(value)) < 0.006:
        return str(round(value))
    return f"{value:g}"


def _probe_cache_key(item: ResolvedItem) -> tuple[str, int, int, int]:
    try:
        facts = item.path.stat()
        # The directory's own timestamp is part of the key because the answer now includes what lies beside the film:
        # a subtitle file dropped in next to it changes nothing about the film, and without this the new track would
        # not appear until the service restarted.
        return (str(item.path), facts.st_mtime_ns, facts.st_size, item.path.parent.stat().st_mtime_ns)
    except OSError:
        return (str(item.path), 0, 0, 0)


async def probe_media_info(item: ResolvedItem, config: StereoConfig) -> dict[str, Any]:
    """Read duration and stream choices from the container header without decoding the movie."""
    # Two stats on what may be a network share: a thread, not the event loop.
    cache_key = await on_disk(item.disk, _probe_cache_key, item)
    cached = _PROBE_CACHE.get(cache_key)
    if cached is not None:
        return cached
    external = await on_disk(item.disk, external_subtitle_files, item)
    stderr = await _probe_stderr(item, config)
    if stderr is None:
        return _unprobed_media_info(item, external)
    media_info = _parsed_media_info(item, external, stderr)
    # A file another program held for a moment is asked about again, not remembered as one with nothing in it.
    return media_info if _FFMPEG_INPUT.search(stderr) is None else _remember_probe(cache_key, media_info)


def described(media_info: dict[str, Any]) -> bool:
    """Whether a probe learned anything about the container itself."""
    return media_info.get("duration_seconds") is not None or media_info.get("video_codec") is not None


async def probe_media_info_patiently(
    item: ResolvedItem,
    config: StereoConfig,
    *,
    attempts: int = 2,
    pause_seconds: float = 10.0,
) -> tuple[dict[str, Any], str | None]:
    """``probe_media_info`` for the background pass: the same answer, or why there is none."""
    cache_key = await on_disk(item.disk, _probe_cache_key, item)
    cached = _PROBE_CACHE.get(cache_key)
    if cached is not None and described(cached):
        return cached, None
    external = await on_disk(item.disk, external_subtitle_files, item)
    reason = "FFmpeg was not asked"
    for attempt in range(max(1, attempts)):
        if attempt:
            await asyncio.sleep(pause_seconds)
        try:
            stderr = await _probe_header(item, config, _BACKGROUND_PROBE_SECONDS)
        except ProbeFailed as exc:
            reason = str(exc)
            continue
        media_info = _parsed_media_info(item, external, stderr)
        if not described(media_info) and _FFMPEG_INPUT.search(stderr) is None:
            # FFmpeg answered, and the answer was that it cannot read the file:
            # asking again gets the same answer.
            return media_info, ffmpeg_reason(stderr, item.path)
        # Opened and listed — even with no picture and no duration.
        return _remember_probe(cache_key, media_info), None
    return _unprobed_media_info(item, external), reason


def _remember_probe(cache_key: tuple[str, int, int, int], media_info: dict[str, Any]) -> dict[str, Any]:
    if len(_PROBE_CACHE) >= 256:
        _PROBE_CACHE.pop(next(iter(_PROBE_CACHE)))
    _PROBE_CACHE[cache_key] = media_info
    return media_info


def _unprobed_media_info(item: ResolvedItem, external: list[Path]) -> dict[str, Any]:
    # No FFmpeg answer means nothing is known about the container — but a subtitle lying next to the film is known
    # regardless, so it is still offered rather than withheld because a different question failed.
    return {
        "duration_seconds": None,
        "video_codec": None,
        "video_pixel_format": None,
        "video_width": None,
        "video_height": None,
        "video_frame_rate": None,
        "video_transcoded": False,
        "audio_tracks": [],
        "subtitle_tracks": [
            sidecar_track(item, path, index) for index, path in enumerate(external)
        ],
    }


def _parsed_media_info(item: ResolvedItem, external: list[Path], stderr: bytes) -> dict[str, Any]:
    video_codec: str | None = None
    video_pixel_format: str | None = None
    video_width: int | None = None
    video_height: int | None = None
    video_frame_rate: str | None = None
    audio_tracks: list[dict[str, Any]] = []
    subtitle_tracks: list[dict[str, Any]] = []
    streams = list(_STREAM_PATTERN.finditer(stderr))
    ends = [match.start() for match in streams[1:]] + [len(stderr)]
    for match, end in zip(streams, ends):
        kind = match.group("kind").decode("ascii", errors="ignore")
        codec = match.group("codec").decode("ascii", errors="ignore").lower()
        language = (match.group("language") or b"und").decode("ascii", errors="ignore").lower()
        details = match.group("details").decode("utf-8", errors="replace")
        if kind == "Video":
            if "(attached pic)" in details:
                continue
            if video_codec is None:
                video_codec = codec
                pixels = re.search(r"\b(yuvj?4\d\dp\d*(?:le|be)?|nv12|p010(?:le|be)?|gbrp\d*(?:le|be)?|gray\d*(?:le|be)?)\b", details)
                video_pixel_format = pixels.group(1) if pixels is not None else None
            # The picture's size, which a subtitle drawn on its own canvas has to be mapped onto.
            size = re.search(r"\b(\d{2,5})x(\d{2,5})\b", details)
            if size is not None and video_width is None:
                video_width, video_height = int(size.group(1)), int(size.group(2))
            # What a MicroDVD sidecar's frame numbers are counted in, unless the
            # file says so itself on its first line.
            if video_frame_rate is None:
                video_frame_rate = stream_frame_rate(details)
            continue
        target = audio_tracks if kind == "Audio" else subtitle_tracks
        ordinal = len(target)
        entry = {
            "index": ordinal,
            "stream_index": int(match.group("stream")),
            "language": language,
            "codec": codec,
            **_stream_facts(codec, details),
        }
        title = _TRACK_TITLE.search(stderr, match.end(), end)
        if title is not None:
            entry["title"] = title.group("title").decode("utf-8", errors="replace").strip()[:96]
        if kind == "Subtitle":
            entry["supported"] = codec in _TEXT_SUBTITLE_CODECS
            entry["source"] = "embedded"
            # The frame a picture subtitle was drawn for, when the container says so.
            canvas = re.search(r"\b(\d{2,5})x(\d{2,5})\b", details)
            if canvas is not None:
                entry["canvas_width"] = int(canvas.group(1))
                entry["canvas_height"] = int(canvas.group(2))
            # A picture of text is flagged rather than called "supported": the answer to a request for it is "not
            # yet", not "here it is".
            if codec in IMAGE_SUBTITLE_CODECS:
                entry["image"] = True
        target.append(entry)
    # Sidecars continue the same numbering, so a track is still named by one
    # integer everywhere: in the selector, in the request, and in the cache key.
    for path in external:
        subtitle_tracks.append(sidecar_track(item, path, len(subtitle_tracks)))
    return {
        "duration_seconds": _duration(stderr),
        "video_codec": video_codec,
        "video_pixel_format": video_pixel_format,
        "video_width": video_width,
        "video_height": video_height,
        "video_frame_rate": video_frame_rate,
        "video_transcoded": not copies_video(video_codec, pixel_format=video_pixel_format),
        "audio_tracks": audio_tracks,
        "subtitle_tracks": subtitle_tracks,
    }
