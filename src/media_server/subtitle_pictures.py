"""Subtitles that are pictures: PGS (Blu-ray) and VobSub (DVD).

FFmpeg draws every event of a track as a PNG and ``showinfo`` says when. Files that are the same byte for byte are one picture,
and a blank one ends a cue. The tracks are copied out of the film first, all in one read, and drawn from the copies: drawing
from the film would read the whole of it for every track.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import sys
import time
import uuid
import zlib
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import StereoConfig
from .ffmpeg_process import StereoTranscodeError, run_ffmpeg
from .media_info import RESTAMPED_SUFFIXES
from .paths import ResolvedItem

# What ``showinfo=checksum=0`` prints: which frame, and when.
_SHOWINFO_TIMES = re.compile(r"n:\s*(?P<n>\d+)\s+pts:\s*\S+\s+pts_time:(?P<time>[0-9.]+)")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Below this a cue is an artefact of how the format re-draws itself, not
# something anybody could read.
_MIN_CUE_SECONDS = 0.05
# Bumped when a render changes shape, so stale output is not served forever.
_PICTURE_RENDER_VERSION = "pictures-v2"
# Transport and program streams (Blu-ray .m2ts, DVD .vob, broadcast .ts) are keyed apart, because their renders did
# change.
_RESTAMPED_RENDER_VERSION = "pictures-v3"
# A film has on the order of a thousand cues. Ten thousand means something other
# than a subtitle track was handed to us, and grinding it would take hours.
_MAX_CUES = 10000
# A picture is drawn for a cue's beginning, its end and now and then a change in
# between; past this many the drawing itself stops, instead of filling the disk.
_FRAME_LIMIT = ("-frames:v", str(4 * _MAX_CUES))
_MAX_CUE_SECONDS = 30.0

# What one pass can copy out of a film untouched, and into what — out of a transport stream, a transport stream
# instead (``copy_format``).
_EXTRACT_FORMATS = {
    "hdmv_pgs_subtitle": ("sup", ".sup"),
    "pgssub": ("sup", ".sup"),
    "dvd_subtitle": ("matroska", ".mks"),
    "dvdsub": ("matroska", ".mks"),
    "dvb_subtitle": ("matroska", ".mks"),
    "dvbsub": ("matroska", ".mks"),
}
# From a transport stream a PGS copy is a Blu-ray transport stream too.
_TRANSPORT_SUFFIXES = frozenset({".ts", ".m2ts", ".mts"})
_TOLERANT_FORMAT = ("mpegts", ".m2ts")
_TOLERANT_CODECS = frozenset({"hdmv_pgs_subtitle", "pgssub"})
# A picture wider than this may carry PGS drawn smaller than itself (Blu-ray and UHD Blu-ray PGS are at most 1920
# wide), so its tracks always go through the copy: the copy is where the authored size can be read
# (``_authored_sizes``).
_NATIVE_FROM_WIDTH = 1920
# Marks the cache key of a track stored at its authored size (``picture_cache_dir``).
_NATIVE_KEY = "native"
# FFmpeg naming a subtitle stream's size, per input, as `ffmpeg -i copy -i copy …`
# prints it once it has decoded the first presentation of each.
_INPUT_SUBTITLE_SIZE = re.compile(
    r"Stream #(?P<input>\d+):\d+(?:\[[^\]]*\])?(?:\([^)]*\))?: Subtitle: [^\n]*?\b(?P<width>\d{2,5})x(?P<height>\d{2,5})\b"
)
# Added to every copied timestamp and taken off again when the copy is drawn.
_EXTRACT_OFFSET_SECONDS = 3600
# FFmpeg's own count of what each output received, printed at -loglevel verbose.
_MUXED_PACKETS = re.compile(r"\[out#(?P<output>\d+)/[^\]]*\]\s+Total:\s+(?P<packets>\d+) packets")
# How many tracks are drawn at once from their copies.
RENDER_SLOTS = max(1, min(4, (os.cpu_count() or 4) // 4))
# Copies left behind by a process that was killed mid-film.
_STALE_WORK_SECONDS = 6 * 3600


class EmptySubtitleTrack(StereoTranscodeError):
    """The track holds nothing to show: no event in it ever draws a picture."""


@dataclass(frozen=True, slots=True)
class _Frame:
    index: int
    seconds: float
    blank: bool
    # What identifies the picture: the digest of its PNG (``identify_frames``).
    checksum: str = ""


@dataclass(frozen=True, slots=True)
class TrackRender:
    """What became of one picture track: ``rendered``, ``cached``, ``empty`` or ``failed``."""

    state: str
    manifest: dict[str, Any] | None = None
    error: str | None = None

    @property
    def usable(self) -> bool:
        return self.state in {"rendered", "cached"}


def subtitle_canvas(track: dict[str, Any], video_size: tuple[int, int] | None) -> tuple[int, int] | None:
    """The frame a picture subtitle was drawn for, which is not the film's frame."""
    declared = track.get("canvas_width"), track.get("canvas_height")
    if declared[0] and declared[1]:
        return int(declared[0]), int(declared[1])
    if video_size is None:
        return None
    width, height = video_size
    return width, max(height, round(width * 9 / 16))


def canvas_filter(video_size: tuple[int, int] | None, *, background: bool = False) -> str:
    """Map the subtitle's own canvas onto the picture, without distorting it."""
    if video_size is None:
        return ""
    width, height = video_size
    threads = ":threads=1" if background else ""
    return f"scale={width}:{height}:force_original_aspect_ratio=increase{threads},crop={width}:{height},"


# How each picture is written.
_PNG_OPTIONS = ("-pred", "none")


def restamped(item: ResolvedItem) -> bool:
    """A transport or program stream, whose zero FFmpeg moves to the streams in use."""
    return item.path.suffix.lower() in RESTAMPED_SUFFIXES


def picture_render_version(item: ResolvedItem) -> str:
    return _RESTAMPED_RENDER_VERSION if restamped(item) else _PICTURE_RENDER_VERSION


def subtitle_frames_command(
    item: ResolvedItem,
    config: StereoConfig,
    subtitle_track: int,
    directory: Path,
    video_size: tuple[int, int] | None = None,
    *,
    canvas: tuple[int, int] | None = None,
    background: bool = False,
) -> list[str]:
    """Render every cue of one bitmap subtitle track as an image, straight from the film."""
    if config.ffmpeg_path is None:
        raise StereoTranscodeError("FFmpeg compatibility mode is not configured")
    shape = canvas_filter(video_size, background=background)
    return [
        config.ffmpeg_path,
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "info",
        "-y",
        # Before -i: it tells the decoder how big the subtitle's own frame is.
        *(["-canvas_size", f"{canvas[0]}x{canvas[1]}"] if canvas is not None else []),
        "-i",
        str(item.path),
        "-filter_complex",
        # Timestamps only: what each frame shows is read from its picture.
        f"[0:s:{subtitle_track}]{shape}showinfo=checksum=0[v]",
        "-map",
        "[v]",
        # One image per subtitle event.
        "-fps_mode",
        "passthrough",
        *_PNG_OPTIONS,
        *_FRAME_LIMIT,
        "-f",
        "image2",
        str(directory / "%06d.png"),
        # A transport or program stream is drawn on the picture's timeline, as its copy is (``extract_command``): only
        # the fallback when the copy failed comes here, and without the picture it would put every cue of a track that
        # starts late too early — under the key that promises they are not.
        *(["-map", "0:v:0?", "-c", "copy", "-f", "null", "-"] if restamped(item) else []),
    ]


def extract_command(
    item: ResolvedItem,
    config: StereoConfig,
    plan: list[tuple[int, str, Path]],
) -> list[str]:
    """One read of the film: each planned track copied, untouched, into its own file."""
    if config.ffmpeg_path is None:
        raise StereoTranscodeError("FFmpeg compatibility mode is not configured")
    command = [
        config.ffmpeg_path, "-nostdin", "-hide_banner", "-nostats",
        # Verbose for the closing count of packets per output: a track with none
        # is an empty slot, and Matroska with nothing in it cannot even be opened.
        "-loglevel", "verbose", "-y", "-i", str(item.path),
    ]
    if restamped(item):
        command.extend(["-map", "0:v:0?", "-c", "copy", "-f", "null", "-"])
    for track, muxer, target in plan:
        command.extend([
            "-map", f"0:s:{track}", "-c", "copy",
            # Every packet, including any before the first one flagged as a key.
            "-copyinkf",
            "-output_ts_offset", str(_EXTRACT_OFFSET_SECONDS),
            # The TS muxer delays every timestamp by 0.7 s unless told not to, and
            # only in Blu-ray mode does it file PGS as PGS (stream type 0x90).
            *(["-muxdelay", "0", "-muxpreload", "0", "-mpegts_m2ts_mode", "1"] if muxer == "mpegts" else []),
            "-f", muxer, str(target),
        ])
    return command


def copy_format(item: ResolvedItem, codec: str, *, tolerant: bool = False) -> tuple[str, str]:
    """The muxer and suffix one track is copied into (see ``_TRANSPORT_SUFFIXES``)."""
    codec = codec.lower()
    if codec in _TOLERANT_CODECS and (tolerant or item.path.suffix.lower() in _TRANSPORT_SUFFIXES):
        return _TOLERANT_FORMAT
    return _EXTRACT_FORMATS[codec]


def extracted_frames_command(
    config: StereoConfig,
    source: Path,
    directory: Path,
    video_size: tuple[int, int] | None = None,
    *,
    canvas: tuple[int, int] | None = None,
    background: bool = False,
    picture: tuple[int, int] | None = None,
) -> list[str]:
    """Draw one copied track exactly as ``subtitle_frames_command`` draws it from the film."""
    if config.ffmpeg_path is None:
        raise StereoTranscodeError("FFmpeg compatibility mode is not configured")
    shape = (
        native_filter(picture, background=background)
        if picture is not None
        else canvas_filter(video_size, background=background)
    )
    return [
        config.ffmpeg_path, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info", "-y",
        "-copyts", "-itsoffset", f"-{_EXTRACT_OFFSET_SECONDS}",
        *(["-canvas_size", f"{canvas[0]}x{canvas[1]}"] if canvas is not None else []),
        "-i", str(source),
        "-filter_complex", f"[0:s:0]{shape}showinfo=checksum=0[v]",
        "-map", "[v]",
        "-fps_mode", "passthrough",
        *_PNG_OPTIONS,
        *_FRAME_LIMIT,
        "-f", "image2", str(directory / "%06d.png"),
    ]


def frame_times(stderr: str) -> list[tuple[int, float]]:
    """Each emitted frame's number and timestamp, in order, from ``showinfo=checksum=0``."""
    return sorted((int(match.group("n")), float(match.group("time"))) for match in _SHOWINFO_TIMES.finditer(stderr))


def png_is_blank(path: Path) -> bool:
    """Whether a rendered picture is fully transparent: every pixel byte zero."""
    data = path.read_bytes()
    if not data.startswith(_PNG_SIGNATURE):
        raise StereoTranscodeError("Subtitle rendering wrote something that is not a PNG")
    position = len(_PNG_SIGNATURE)
    width = height = 0
    header: bytes = b""
    image = bytearray()
    while position + 8 <= len(data):
        length = int.from_bytes(data[position : position + 4], "big")
        kind = data[position + 4 : position + 8]
        body = data[position + 8 : position + 8 + length]
        if kind == b"IHDR":
            header = body
            width, height = int.from_bytes(body[0:4], "big"), int.from_bytes(body[4:8], "big")
        elif kind == b"IDAT":
            image += body
        elif kind == b"IEND":
            break
        position += 12 + length
    if len(header) < 13 or header[8] != 8 or header[9] != 6 or header[12] != 0:
        raise StereoTranscodeError("Subtitle rendering wrote a picture in an unexpected format")
    try:
        raw = zlib.decompress(bytes(image))
    except zlib.error as exc:
        raise StereoTranscodeError("Subtitle rendering wrote a damaged picture") from exc
    stride = 1 + width * 4
    if len(raw) != stride * height:
        raise StereoTranscodeError("Subtitle rendering wrote a damaged picture")
    filters_set = height - raw[0::stride].count(0)
    return raw.count(0) == len(raw) - filters_set


def identify_frames(directory: Path, times: list[tuple[int, float]]) -> list[_Frame]:
    """Frames with what they show, read from the pictures FFmpeg wrote for them."""
    digests: dict[int, str] = {}
    smallest: dict[str, tuple[int, int]] = {}
    for index, _ in times:
        try:
            data = (directory / f"{index + 1:06d}.png").read_bytes()
        except OSError as exc:
            raise StereoTranscodeError("Subtitle rendering left a picture out") from exc
        digest = hashlib.blake2b(data, digest_size=16).hexdigest()
        digests[index] = digest
        smallest.setdefault(digest, (len(data), index))
    blank: str | None = None
    for digest, (_, index) in sorted(smallest.items(), key=lambda entry: entry[1])[:3]:
        if png_is_blank(directory / f"{index + 1:06d}.png"):
            blank = digest
            break
    return [
        _Frame(index=index, seconds=seconds, blank=digests[index] == blank, checksum=digests[index])
        for index, seconds in times
    ]


def plan_cues(frames: list[_Frame]) -> list[tuple[int, float, float]]:
    """Turn the stream of frames into cues: which picture, from when, until when."""
    planned: list[tuple[int, float, float]] = []
    position = 0
    while position < len(frames):
        frame = frames[position]
        run_end = position + 1
        while run_end < len(frames) and frames[run_end].checksum == frame.checksum:
            run_end += 1
        if not frame.blank:
            end = frames[run_end].seconds if run_end < len(frames) else frame.seconds + 4.0
            end = min(end, frame.seconds + _MAX_CUE_SECONDS)
            if end - frame.seconds >= _MIN_CUE_SECONDS:
                planned.append((frame.index, frame.seconds, end))
        position = run_end
    return planned


def picture_cache_dir(
    item: ResolvedItem, config: StereoConfig, subtitle_track: int, *, native: bool = False
) -> Path | None:
    """Where one track's rendered cues live; keyed like the WebVTT cache."""
    if config.subtitle_cache_path is None:
        return None
    parts = [picture_render_version(item), str(item.path), str(item.mtime_ns), str(item.size), str(subtitle_track)]
    if native:
        parts.append(_NATIVE_KEY)
    identity = "\0".join(parts).encode("utf-8", errors="surrogatepass")
    return config.subtitle_cache_path / "pictures" / hashlib.sha256(identity).hexdigest()


def find_picture_track(
    item: ResolvedItem, config: StereoConfig, subtitle_track: int
) -> tuple[Path | None, dict[str, Any] | None]:
    """The rendered track and its manifest: stored at its own size if it was, else as before."""
    for native in (True, False):
        directory = picture_cache_dir(item, config, subtitle_track, native=native)
        manifest = read_picture_manifest(directory)
        if manifest is not None:
            return directory, manifest
    return picture_cache_dir(item, config, subtitle_track), None


def native_picture_size(
    video_size: tuple[int, int] | None, authored: tuple[int, int] | None
) -> tuple[int, int] | None:
    """The picture to store for a track authored smaller than the film, or None to store it as before."""
    if video_size is None or authored is None:
        return None
    (width, height), (authored_width, authored_height) = video_size, authored
    if authored_width <= 0 or authored_height <= 0 or authored_width >= width:
        return None
    if width * authored_height >= height * authored_width:
        # Wider than the authored frame: the full width, and the middle of its height.
        return authored_width, max(2, round(height * authored_width / width))
    return max(2, round(width * authored_height / height)), authored_height


def native_filter(picture: tuple[int, int], *, background: bool = False) -> str:
    """Cut the authored frame to the stored picture; no scaling, only sub2video's BGRA turned to RGBA."""
    threads = "=threads=1" if background else ""
    return f"crop={picture[0]}:{picture[1]},scale{threads},"


def read_picture_manifest(directory: Path | None) -> dict[str, Any] | None:
    """The finished manifest, or None while a render is unfinished or absent."""
    if directory is None:
        return None
    try:
        payload = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) and isinstance(payload.get("cues"), list) else None


def picture_frame_file(directory: Path | None, manifest: dict[str, Any], frame: str) -> Path | None:
    """One cue's image, and only if the manifest itself named it."""
    if directory is None:
        return None
    if not any(str(cue.get("frame")) == frame for cue in manifest.get("cues", [])):
        return None
    candidate = directory / f"{frame}.png"
    return candidate if candidate.is_file() else None


# Tracks being drawn right now, by any job in this process.
_IN_FLIGHT: dict[str, asyncio.Future[TrackRender]] = {}


def _claim(directory: Path) -> asyncio.Future[TrackRender] | None:
    """Our own future if the track is now ours; None while somebody else draws it."""
    key = str(directory)
    running = asyncio.get_running_loop()
    held = _IN_FLIGHT.get(key)
    if held is not None and not held.done() and held.get_loop() is running:
        return None
    future: asyncio.Future[TrackRender] = running.create_future()
    _IN_FLIGHT[key] = future
    return future


def _settle(directory: Path, future: asyncio.Future[TrackRender], result: TrackRender) -> None:
    if not future.done():
        future.set_result(result)
    if _IN_FLIGHT.get(str(directory)) is future:
        del _IN_FLIGHT[str(directory)]


async def _await_other(directory: Path, native: Path | None = None) -> TrackRender:
    future = _IN_FLIGHT.get(str(directory))
    if future is None or future.get_loop() is not asyncio.get_running_loop():
        for candidate in (native, directory):
            manifest = await asyncio.to_thread(read_picture_manifest, candidate) if candidate is not None else None
            if manifest is not None:
                return TrackRender("cached", manifest)
        return TrackRender("failed", error="Not rendered")
    # Shielded: a viewer who gives up waiting must not cancel the render itself.
    result = await asyncio.shield(future)
    return TrackRender("cached", result.manifest) if result.usable else result


async def _run_ffmpeg(command: list[str], *, timeout: float, background: bool, what: str) -> tuple[int, str]:
    """How one FFmpeg ended, and everything it said: the times of the pictures are read out of that."""
    try:
        returncode, _, said = await run_ffmpeg(command, timeout, notes=sys.maxsize, background=background)
    except TimeoutError as exc:
        raise StereoTranscodeError(f"{what} timed out") from exc
    except OSError as exc:
        raise StereoTranscodeError(f"{what} could not start") from exc
    return returncode, said.decode("utf-8", errors="replace")


def _write_track(
    staging: Path,
    directory: Path,
    planned: list[tuple[int, float, float]],
    video_size: tuple[int, int] | None,
    scale: float | None = None,
) -> dict[str, Any]:
    """Keep the pictures the cues name, write the manifest, and move it all into place."""
    wanted = {index for index, _, _ in planned}
    cues = [{"start": round(start, 3), "end": round(end, 3), "frame": f"{index + 1:06d}"} for index, start, end in planned]
    for image in staging.glob("*.png"):
        if int(image.stem) - 1 not in wanted:
            image.unlink(missing_ok=True)
    manifest: dict[str, Any] = {
        "width": video_size[0] if video_size else None,
        "height": video_size[1] if video_size else None,
        **({"scale": scale} if scale is not None else {}),
        "cues": cues,
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, separators=(",", ":")), encoding="utf-8")
    shutil.rmtree(directory, ignore_errors=True)
    staging.replace(directory)
    return read_picture_manifest(directory) or manifest


async def _draw(
    command: list[str],
    staging: Path,
    directory: Path,
    video_size: tuple[int, int] | None,
    config: StereoConfig,
    *,
    background: bool,
    scale: float | None = None,
) -> TrackRender:
    """Run one drawing command into ``staging`` and turn what it printed into a track."""
    await asyncio.to_thread(shutil.rmtree, staging, True)
    await asyncio.to_thread(staging.mkdir, parents=True, exist_ok=True)
    try:
        returncode, stderr = await _run_ffmpeg(
            command,
            timeout=float(config.subtitle_render_timeout_seconds),
            background=background,
            what="Subtitle rendering",
        )
        if returncode != 0:
            raise StereoTranscodeError("Subtitle rendering failed")
        times = frame_times(stderr)
        if len(times) >= int(_FRAME_LIMIT[1]):
            raise StereoTranscodeError("Subtitle track has implausibly many cues")
        planned = plan_cues(await asyncio.to_thread(identify_frames, staging, times))
        if not planned:
            raise EmptySubtitleTrack("Subtitle track produced no pictures to show")
        if len(planned) > _MAX_CUES:
            raise StereoTranscodeError("Subtitle track has implausibly many cues")
        manifest = await asyncio.to_thread(_write_track, staging, directory, planned, video_size, scale)
        return TrackRender("rendered", manifest)
    except EmptySubtitleTrack as exc:
        await asyncio.to_thread(shutil.rmtree, staging, True)
        return TrackRender("empty", error=str(exc))
    except (StereoTranscodeError, OSError) as exc:
        # A full disk or a vanished folder is this track's failure, not the film's:
        # its neighbours may be drawing from their copies at this very moment.
        await asyncio.to_thread(shutil.rmtree, staging, True)
        return TrackRender("failed", error=str(exc))
    except BaseException:
        await asyncio.to_thread(shutil.rmtree, staging, True)
        raise


def _work_root(config: StereoConfig) -> Path:
    if config.subtitle_cache_path is None:
        raise StereoTranscodeError("Subtitle cache is not configured")
    return config.subtitle_cache_path / "work"


def sweep_stale_work(config: StereoConfig, *, now: float | None = None) -> int:
    """Remove copies a killed process left behind; ones still in use are recent."""
    if config.subtitle_cache_path is None:
        return 0
    root = config.subtitle_cache_path / "work"
    removed = 0
    cutoff = (now if now is not None else time.time()) - _STALE_WORK_SECONDS
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        try:
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def _extractable(track: dict[str, Any], video_size: tuple[int, int] | None) -> bool:
    """Whether a track can be copied out and drawn from the copy exactly as from the film."""
    return str(track.get("codec", "")).lower() in _EXTRACT_FORMATS and subtitle_canvas(track, video_size) is not None


async def _extract(
    item: ResolvedItem,
    config: StereoConfig,
    tracks: list[dict[str, Any]],
    work: Path,
    *,
    background: bool,
    tolerant: bool = False,
) -> dict[int, tuple[Path, int]]:
    """Copy the tracks out in one read; each track's file and how many packets it got."""
    plan: list[tuple[int, str, Path]] = []
    for track in tracks:
        index = int(track["index"])
        muxer, suffix = copy_format(item, str(track.get("codec", "")), tolerant=tolerant)
        plan.append((index, muxer, work / f"{index}{suffix}"))
    await asyncio.to_thread(work.mkdir, parents=True, exist_ok=True)
    returncode, stderr = await _run_ffmpeg(
        extract_command(item, config, plan),
        timeout=float(config.subtitle_render_timeout_seconds),
        background=background,
        what="Subtitle extraction",
    )
    if returncode != 0:
        raise StereoTranscodeError("Subtitle extraction failed")
    counts = {int(match["output"]): int(match["packets"]) for match in _MUXED_PACKETS.finditer(stderr)}
    first_output = 1 if restamped(item) else 0
    return {
        index: (target, counts.get(first_output + position, -1))
        for position, (index, _, target) in enumerate(plan)
    }


async def _authored_sizes(
    config: StereoConfig, copies: dict[int, tuple[Path, int]], *, background: bool
) -> dict[int, tuple[int, int]]:
    """How large each copied track was drawn, read by FFmpeg from the copies themselves."""
    ordered = [(index, path) for index, (path, packets) in copies.items() if packets != 0]
    if not ordered or config.ffmpeg_path is None:
        return {}
    command = [config.ffmpeg_path, "-nostdin", "-hide_banner"]
    for _, path in ordered:
        command.extend(["-i", str(path)])
    try:
        # No output is named, so FFmpeg exits with an error after describing the inputs.
        _returncode, stderr = await _run_ffmpeg(command, timeout=120.0, background=background, what="Subtitle probe")
    except StereoTranscodeError:
        return {}
    sizes: dict[int, tuple[int, int]] = {}
    for match in _INPUT_SUBTITLE_SIZE.finditer(stderr):
        position = int(match["input"])
        if position < len(ordered):
            sizes.setdefault(ordered[position][0], (int(match["width"]), int(match["height"])))
    return sizes


async def render_film_pictures(
    item: ResolvedItem,
    config: StereoConfig,
    tracks: list[dict[str, Any]],
    video_size: tuple[int, int] | None,
    *,
    disk: asyncio.Semaphore | None = None,
    renders: asyncio.Semaphore | None = None,
    refresh: bool = False,
    background: bool = False,
) -> dict[int, TrackRender]:
    """Render picture tracks of one film, reading the film as few times as possible."""
    if config.ffmpeg_path is None:
        raise StereoTranscodeError("FFmpeg compatibility mode is not configured")
    results: dict[int, TrackRender] = {}
    pending: list[tuple[int, dict[str, Any], Path]] = []
    for track in tracks:
        index = int(track["index"])
        directory = picture_cache_dir(item, config, index)
        if directory is None:
            raise StereoTranscodeError("Subtitle cache is not configured")
        if not refresh:
            _found, manifest = await asyncio.to_thread(find_picture_track, item, config, index)
            if manifest is not None:
                results[index] = TrackRender("cached", manifest)
                continue
        pending.append((index, track, directory))
    if not pending:
        return results

    claimed: list[tuple[int, dict[str, Any], Path, asyncio.Future[TrackRender]]] = []
    elsewhere: list[tuple[int, Path]] = []
    copies: dict[int, tuple[Path, int]] = {}
    authored: dict[int, tuple[int, int]] = {}
    work: Path | None = None
    slot: AbstractAsyncContextManager[Any] = disk if disk is not None else nullcontext()
    try:
        async with slot:
            for index, track, directory in pending:
                if not refresh:
                    _found, manifest = await asyncio.to_thread(find_picture_track, item, config, index)
                    if manifest is not None:
                        results[index] = TrackRender("cached", manifest)
                        continue
                future = _claim(directory)
                if future is None:
                    elsewhere.append((index, directory))
                else:
                    claimed.append((index, track, directory, future))

            wide = video_size is not None and video_size[0] > _NATIVE_FROM_WIDTH
            copyable = [entry for entry in claimed if _extractable(entry[1], video_size)]
            if not (restamped(item) or wide or len(copyable) >= 2):
                copyable = []
            direct = [entry for entry in claimed if entry not in copyable]
            if copyable:
                work = _work_root(config) / f"{os.getpid()}-{uuid.uuid4().hex[:12]}"
                described = [entry[1] for entry in copyable]
                try:
                    copies = await _extract(item, config, described, work, background=background)
                except StereoTranscodeError:
                    copies = {}
                    stricter = any(
                        copy_format(item, str(track.get("codec", ""))) != copy_format(
                            item, str(track.get("codec", "")), tolerant=True
                        )
                        for track in described
                    )
                    if stricter:
                        # A raw .sup refuses a packet a transport stream keeps.
                        try:
                            copies = await _extract(
                                item, config, described, work, background=background, tolerant=True
                            )
                        except StereoTranscodeError:
                            copies = {}
                if not copies:
                    direct.extend(copyable)
                    copyable = []
                elif wide:
                    authored = await _authored_sizes(config, copies, background=background)
            for index, track, directory, future in direct:
                canvas = subtitle_canvas(track, video_size)
                result = await _draw(
                    subtitle_frames_command(
                        item, config, index, Path(f"{directory}.partial"), video_size,
                        canvas=canvas, background=background,
                    ),
                    Path(f"{directory}.partial"), directory, video_size, config, background=background,
                )
                results[index] = result
                _settle(directory, future, result)

        async def from_copy(index: int, track: dict[str, Any], directory: Path, future: asyncio.Future[TrackRender]) -> None:
            source, packets = copies[index]
            if packets == 0:
                # Not one packet: an empty slot, exactly what drawing it from the
                # film reported — and Matroska with nothing in it does not open.
                result = TrackRender("empty", error="Subtitle track produced no pictures to show")
            else:
                picture = native_picture_size(video_size, authored.get(index))
                if picture is None:
                    target, canvas, size, scale = directory, subtitle_canvas(track, video_size), video_size, None
                else:
                    # Drawn at the size its author drew it, and scaled by the player.
                    target = picture_cache_dir(item, config, index, native=True) or directory
                    canvas, size = authored[index], picture
                    scale = round(video_size[0] / picture[0], 4) if video_size else None
                staging = Path(f"{target}.partial")
                command = extracted_frames_command(
                    config, source, staging, video_size, canvas=canvas, background=background, picture=picture,
                )
                async with renders if renders is not None else nullcontext():
                    result = await _draw(command, staging, target, size, config, background=background, scale=scale)
            results[index] = result
            _settle(directory, future, result)

        if copyable:
            await asyncio.gather(*(from_copy(*entry) for entry in copyable))
    finally:
        for index, _track, directory, future in claimed:
            # Anything not settled above was interrupted; whoever waits for it
            # hears so instead of waiting for ever.
            _settle(directory, future, results.get(index) or TrackRender("failed", error="Render interrupted"))
        if work is not None:
            await asyncio.to_thread(shutil.rmtree, work, True)

    for index, directory in elsewhere:
        results[index] = await _await_other(directory, picture_cache_dir(item, config, index, native=True))
    return results


async def render_subtitle_pictures(
    item: ResolvedItem,
    config: StereoConfig,
    subtitle_track: int,
    video_size: tuple[int, int] | None,
    semaphore: asyncio.Semaphore | None = None,
    track: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Render one bitmap track to a directory of cues plus a manifest."""
    if config.ffmpeg_path is None:
        raise StereoTranscodeError("FFmpeg compatibility mode is not configured")
    if config.subtitle_cache_path is None:
        raise StereoTranscodeError("Subtitle cache is not configured")
    described = dict(track or {})
    described["index"] = subtitle_track
    result = (await render_film_pictures(item, config, [described], video_size, disk=semaphore))[subtitle_track]
    if result.usable and result.manifest is not None:
        return result.manifest
    if result.state == "empty":
        raise EmptySubtitleTrack(result.error or "Subtitle track produced no pictures to show")
    raise StereoTranscodeError(result.error or "Subtitle rendering failed")
