"""The compatibility stream: FFmpeg's command, the routes and what a film needs encoded anew."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from media_tools import item_of, ticket

from media_server import ffmpeg_process, media_info, routes_compat
from media_server.app import create_app
from media_server.compatible_stream import CompatibleProcessRegistry, compatible_stream_command
from media_server.config import AppConfig, StereoConfig
from media_server.media_info import copies_video
from media_server.paths import ResolvedItem
from media_server.webvtt import subtitle_webvtt_command


class _FakeLease:
    def __init__(self) -> None:
        self.releases = 0

    async def release(self) -> None:
        self.releases += 1


def test_new_compatible_generation_reclaims_abandoned_response_lease() -> None:
    async def scenario() -> None:
        registry = CompatibleProcessRegistry()
        lease = _FakeLease()
        first = await registry.begin("browser-viewer-1")
        assert await registry.bind_lease("browser-viewer-1", first, lease)
        second = await registry.begin("browser-viewer-1")
        assert second == first + 1
        assert lease.releases == 1
        assert not await registry.bind_lease("browser-viewer-1", first, _FakeLease())

    asyncio.run(scenario())


def test_compatible_command_copies_video_and_downmixes_audio(tmp_path: Path) -> None:
    source_path = tmp_path / "movie.mkv"
    source_path.write_bytes(b"movie")
    command = compatible_stream_command(
        item_of(source_path),
        StereoConfig(ffmpeg_path="ffmpeg", bitrate_kbps=192),
    )

    assert command[command.index("-c:v") + 1] == "copy"
    assert command[command.index("-c:a") + 1] == "aac"
    assert command[command.index("-ac") + 1] == "2"
    assert command[command.index("-f") + 1] == "mp4"
    # No first_pts: the sound would run ahead of the picture by a whole seek interval.
    assert command[command.index("-af") + 1] == "aresample=48000:async=1000"
    assert command[command.index("-fps_mode:v") + 1] == "passthrough"
    assert command[command.index("-avoid_negative_ts") + 1] == "make_zero"
    assert command[-1] == "pipe:1"
    assert "empty_moov" in command[command.index("-movflags") + 1]
    surround = compatible_stream_command(
        item_of(source_path), StereoConfig(ffmpeg_path="ffmpeg"), audio_profile="surround_aac"
    )
    assert "-ac" not in surround and "aformat=channel_layouts=" in surround[surround.index("-af") + 1]
    assert surround[surround.index("-b:a") + 1] == "512k"

    seek_command = compatible_stream_command(
        item_of(source_path),
        StereoConfig(ffmpeg_path="ffmpeg", bitrate_kbps=192),
        321.25,
    )
    # Seeking stays on the input side: a copied picture trimmed at the output freezes on one still image.
    seek_positions = [index for index, argument in enumerate(seek_command) if argument == "-ss"]
    assert len(seek_positions) == 1
    assert seek_command[seek_positions[0] + 1] == "321.250"
    assert seek_positions[0] < seek_command.index("-i")
    # Sound and picture must begin at the same instant.
    assert "-noaccurate_seek" in seek_command
    assert seek_command.index("-noaccurate_seek") < seek_command.index("-i")
    assert "-noaccurate_seek" not in command  # nothing to align when starting at zero
    transcoded_seek = compatible_stream_command(
        item_of(source_path),
        StereoConfig(ffmpeg_path="ffmpeg", bitrate_kbps=192),
        321.25,
        video_codec="mpeg4",
    )
    transcode_positions = [index for index, argument in enumerate(transcoded_seek) if argument == "-ss"]
    assert len(transcode_positions) == 1
    assert transcoded_seek[transcode_positions[0] + 1] == "321.250"
    assert transcode_positions[0] < transcoded_seek.index("-i")
    # A picture encoded anew can start at the very request, and the player is told it does.
    assert "-noaccurate_seek" not in transcoded_seek


def _compatible(film: Path, **options: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """What the service says of a film, and the streams a browser would get of it."""
    config = StereoConfig(ffmpeg_path=shutil.which("ffmpeg"))
    info = asyncio.run(media_info.probe_media_info(item_of(film), config))
    command = compatible_stream_command(item_of(film), config, video_codec=info["video_codec"], pixel_format=info["video_pixel_format"], **options)
    made = film.with_suffix(".out.mp4")
    made.write_bytes(subprocess.run(command, check=True, capture_output=True).stdout)
    probe = subprocess.run([str(shutil.which("ffprobe")), "-v", "error", "-show_streams", "-of", "json", str(made)], check=True, capture_output=True, text=True)
    return info, json.loads(probe.stdout)["streams"]


@pytest.mark.parametrize("codec", ["ac3", "eac3", "dca"])
def test_a_film_with_sound_for_a_living_room_keeps_a_layout_a_browser_knows(ffmpeg: Callable[..., Path], codec: str) -> None:
    """Chrome refused the whole film: AAC described "5.1(side)" in words of its own."""
    film = ffmpeg(f"{codec}.mkv", "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                  "-af", "aformat=channel_layouts=5.1(side)", "-c:a", codec, "-strict", "-2")
    _, streams = _compatible(film, audio_profile="surround_aac")
    [sound] = [stream for stream in streams if stream["codec_type"] == "audio"]
    assert (sound["channels"], sound["channel_layout"]) == (6, "5.1")


def test_a_cover_inside_a_film_is_not_its_picture(ffmpeg: Callable[..., Path]) -> None:
    film = ffmpeg("cover.mp4", "-map", "0:v", "-map", "1:a", "-map", "2:v", "-c:v:0", "libx264", "-pix_fmt:v:0", "yuv420p", "-c:v:1", "mjpeg",
                  "-disposition:v:1", "attached_pic", "-c:a", "aac")
    info, streams = _compatible(film)
    assert (info["video_codec"], info["video_transcoded"], info["video_width"]) == ("h264", False, 128)
    assert [stream["codec_name"] for stream in streams if stream["codec_type"] == "video"] == ["h264"]
    assert next(stream for stream in streams if stream["codec_type"] == "video")["width"] == 128
    sound = ffmpeg("sound.m4a", "-map", "1:a", "-map", "2:v", "-c:a", "aac", "-c:v", "mjpeg", "-disposition:v:0", "attached_pic")
    assert asyncio.run(media_info.probe_media_info(item_of(sound), StereoConfig(ffmpeg_path=shutil.which("ffmpeg"))))["video_codec"] is None


def test_ten_bits_of_h264_are_encoded_anew_and_eight_are_not(ffmpeg: Callable[..., Path]) -> None:
    for pixels, transcoded in (("yuv420p10le", True), ("yuv422p", True), ("yuv420p", False)):
        film = ffmpeg(f"{pixels}.mkv", "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", pixels, "-c:a", "aac")
        info, streams = _compatible(film)
        assert (info["video_codec"], info["video_pixel_format"], info["video_transcoded"]) == ("h264", pixels, transcoded)
        assert next(stream for stream in streams if stream["codec_type"] == "video")["pix_fmt"] == "yuv420p"
    assert copies_video("h264", "h264_fallback") is True, "an unknown format is copied, or every plain film would be encoded"


def test_the_player_is_told_where_a_film_of_ten_bits_starts_and_gets_it_in_eight(ffmpeg: Callable[..., Path], app_config: AppConfig, tmp_path: Path) -> None:
    """A copied picture starts at its keyframe, one encoded anew where it was asked to."""
    config = replace(app_config, stereo=StereoConfig(ffmpeg_path=shutil.which("ffmpeg")))
    films = {pixels: ffmpeg(f"served-{pixels}.mkv", "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-g", "250", "-pix_fmt", pixels, "-c:a", "aac")
             for pixels in ("yuv420p", "yuv420p10le")}
    for pixels, start in (("yuv420p", 0), ("yuv420p10le", 1.5)):
        shutil.copy(films[pixels], app_config.roots["music"] / "film.mkv")
        with TestClient(create_app(config)) as client:
            token = ticket(config, "film.mkv", purpose="compat")
            assert client.get(f"/v1/stereo-keyframe/{token}?start_seconds=1.5").json()["start_seconds"] == start
            played = tmp_path / "played.mp4"
            played.write_bytes(client.get(f"/v1/stereo/{token}?start_seconds=1.5").content)
        probe = subprocess.run([str(shutil.which("ffprobe")), "-v", "error", "-select_streams", "v", "-show_streams", "-of", "json", str(played)],
                               check=True, capture_output=True, text=True)
        assert json.loads(probe.stdout)["streams"][0]["pix_fmt"] == "yuv420p"


def test_compatible_command_transcodes_legacy_video_and_builds_webvtt(tmp_path: Path) -> None:
    source_path = tmp_path / "legacy.mts"
    source_path.write_bytes(b"avi-xvid")
    resolved = item_of(source_path)
    config = StereoConfig(ffmpeg_path="ffmpeg", bitrate_kbps=192)

    command = compatible_stream_command(resolved, config, video_codec="mpeg4")
    assert command[command.index("-c:v") + 1] == "libx264"
    assert command[command.index("-pix_fmt") + 1] == "yuv420p"
    native_hevc = compatible_stream_command(
        resolved,
        StereoConfig(ffmpeg_path="ffmpeg", bitrate_kbps=192, video_encoder="h264_nvenc"),
        video_codec="hevc",
        video_profile="native_copy",
    )
    assert native_hevc[native_hevc.index("-c:v") + 1] == "copy"
    assert native_hevc[native_hevc.index("-tag:v") + 1] == "hvc1"
    assert "-hwaccel" not in native_hevc
    native_av1 = compatible_stream_command(resolved, config, video_codec="av1", video_profile="native_copy")
    assert native_av1[native_av1.index("-c:v") + 1] == "copy"
    assert native_av1[native_av1.index("-tag:v") + 1] == "av01"
    native_vp9 = compatible_stream_command(resolved, config, video_codec="vp9", video_profile="native_copy")
    assert native_vp9[native_vp9.index("-c:v") + 1] == "copy"
    assert native_vp9[native_vp9.index("-tag:v") + 1] == "vp09"
    vp9_fallback = compatible_stream_command(resolved, config, video_codec="vp9", video_profile="h264_fallback")
    assert vp9_fallback[vp9_fallback.index("-c:v") + 1] == "libx264"
    hardware_fallback = compatible_stream_command(
        resolved,
        StereoConfig(ffmpeg_path="ffmpeg", bitrate_kbps=192, video_encoder="h264_nvenc"),
        video_codec="hevc",
        video_profile="h264_fallback",
    )
    assert hardware_fallback[hardware_fallback.index("-c:v") + 1] == "h264_nvenc"
    assert hardware_fallback[hardware_fallback.index("-preset") + 1] == "p1"
    assert hardware_fallback[hardware_fallback.index("-hwaccel") + 1] == "cuda"
    assert hardware_fallback[hardware_fallback.index("-vf") + 1] == "scale_cuda=format=nv12"
    assert "-pix_fmt" not in hardware_fallback
    for codec, pixels in (("vp9", None), ("av1", None), ("h264", "yuv420p10le")):
        through_the_card = compatible_stream_command(
            resolved, StereoConfig(ffmpeg_path="ffmpeg", video_encoder="h264_nvenc"), video_codec=codec, video_profile="h264_fallback", pixel_format=pixels)
        assert through_the_card[through_the_card.index("-c:v") + 1] == "h264_nvenc"
        assert through_the_card[through_the_card.index("-pix_fmt") + 1] == "yuv420p", "the card gave an empty file for ten bits"
    subtitle = subtitle_webvtt_command(resolved, config, subtitle_track=1)
    assert subtitle[subtitle.index("-map") + 1] == "0:s:1"
    assert subtitle[subtitle.index("-f") + 1] == "webvtt"


def test_stereo_endpoint_streams_one_compatible_media_response(
    app_config: AppConfig,
    media_root: Path,
    monkeypatch,
) -> None:
    movie = media_root / "movie.mkv"
    movie.write_bytes(b"video-source")
    config = replace(app_config, stereo=StereoConfig(ffmpeg_path="ffmpeg"))
    token = ticket(config, "movie.mkv", purpose="compat")
    calls = 0
    starts: list[float] = []

    async def fake_chunks(
        _source: ResolvedItem,
        _selected: StereoConfig,
        _chunk_size: int,
        start_seconds: float = 0.0,
        audio_track: int = 0,
        subtitle_track: int = -1,
        video_codec: str | None = None,
        audio_profile: str = "stereo_standard",
        video_profile: str = "native_copy",
        stream_id: str = "",
        stream_generation: int = 0,
        process_registry=None,
        pixel_format: str | None = None,
    ):
        nonlocal calls
        calls += 1
        starts.append(start_seconds)
        yield b"fragment-one"
        yield b"fragment-two"

    async def fake_info(_source: ResolvedItem, _selected: StereoConfig) -> dict[str, object]:
        return {
            "duration_seconds": 5432.25,
            "video_codec": "h264",
            "video_transcoded": False,
            "audio_tracks": [{"index": 0, "codec": "ac3", "channel_layout": "5.1"}],
            "subtitle_tracks": [{"index": 0, "codec": "subrip", "supported": True}],
        }

    async def fake_subtitles(*_args, **_kwargs) -> bytes:
        return b"WEBVTT\n\n00:00.000 --> 00:01.000\nTest\n"

    monkeypatch.setattr(routes_compat, "compatible_media_chunks", fake_chunks)
    monkeypatch.setattr(routes_compat, "probe_media_info", fake_info)
    monkeypatch.setattr(routes_compat, "extract_subtitle_webvtt", fake_subtitles)
    with TestClient(create_app(config)) as client:
        info = client.get(f"/v1/stereo-info/{token}")
        response = client.get(f"/v1/stereo/{token}?start_seconds=120.5&audio_track=0")
        cancelled = client.delete(f"/v1/stereo/{token}?stream_id=test-viewer-123")
        subtitles = client.get(f"/v1/subtitles/{token}?subtitle_track=0&start_seconds=120.5")

    assert info.status_code == 200
    assert info.json()["audio_tracks"][0]["channel_layout"] == "5.1"
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("video/mp4")
    assert response.headers["cache-control"] == "no-store"
    assert response.content == b"fragment-onefragment-two"
    assert cancelled.status_code == 204
    assert subtitles.status_code == 200
    assert subtitles.headers["content-type"].startswith("text/vtt")
    assert subtitles.content.startswith(b"WEBVTT")
    assert calls == 1
    assert starts == [120.5]


def test_stereo_endpoint_reports_startup_failure_before_sending_200(
    app_config: AppConfig,
    media_root: Path,
    monkeypatch,
) -> None:
    movie = media_root / "broken.mkv"
    movie.write_bytes(b"video-source")
    config = replace(app_config, stereo=StereoConfig(ffmpeg_path="ffmpeg"))
    token = ticket(config, "broken.mkv", purpose="compat")

    async def broken_chunks(*_args, **_kwargs):
        if False:
            yield b""
        raise ffmpeg_process.StereoTranscodeError("invalid ffmpeg command")

    async def fake_info(*_args, **_kwargs) -> dict[str, object]:
        return {
            "duration_seconds": 60.0,
            "video_codec": "h264",
            "video_transcoded": False,
            "audio_tracks": [],
            "subtitle_tracks": [],
        }

    monkeypatch.setattr(routes_compat, "compatible_media_chunks", broken_chunks)
    monkeypatch.setattr(routes_compat, "probe_media_info", fake_info)
    with TestClient(create_app(config), raise_server_exceptions=False) as client:
        response = client.get(f"/v1/stereo/{token}")

    assert response.status_code == 503


def test_one_seek_looks_for_the_place_to_start_once(app_config: AppConfig, media_root: Path, monkeypatch) -> None:
    (media_root / "movie.mkv").write_bytes(b"video-source")
    config = replace(app_config, stereo=StereoConfig(ffmpeg_path="ffmpeg"))
    token = ticket(config, "movie.mkv", purpose="compat")
    asked: list[float] = []
    started: list[float] = []

    async def fake_plan(_source, _config, target: float, _duration) -> tuple[float, float]:
        asked.append(target)
        return target, target - 4

    async def fake_chunks(_source, _config, _chunk_size, start_seconds: float, *_args, **_kwargs):
        started.append(start_seconds)
        yield b"fragment"

    async def fake_info(*_args, **_kwargs) -> dict[str, object]:
        return {"duration_seconds": 600.0, "video_codec": "h264", "audio_tracks": [], "subtitle_tracks": []}

    monkeypatch.setattr(routes_compat, "resolve_seek_plan", fake_plan)
    monkeypatch.setattr(routes_compat, "compatible_media_chunks", fake_chunks)
    monkeypatch.setattr(routes_compat, "probe_media_info", fake_info)
    with TestClient(create_app(config)) as client:
        plan = client.get(f"/v1/stereo-keyframe/{token}?start_seconds=300").json()
        assert plan["start_seconds"] == 296
        assert client.get(f"/v1/stereo/{token}?start_seconds={plan['seek_seconds']}").status_code == 200
    assert asked == [300] and started == [300]


def test_stereo_endpoint_is_disabled_without_ffmpeg(
    app_config: AppConfig,
    media_root: Path,
) -> None:
    (media_root / "movie.mkv").write_bytes(b"movie")
    token = ticket(app_config, "movie.mkv", purpose="compat")

    with TestClient(create_app(app_config)) as client:
        response = client.get(f"/v1/stereo/{token}")

    assert response.status_code == 503
