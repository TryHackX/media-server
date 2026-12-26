"""Subtitles in a file beside the film: which film they belong to, their letters and their speed."""
from __future__ import annotations

import asyncio
import os
import stat
from pathlib import Path

from media_tools import item_of

from media_server import media_info, subtitle_jobs, webvtt
from media_server.config import StereoConfig
from media_server.media_info import stream_frame_rate
from media_server.sidecars import (
    external_subtitle_files,
    external_subtitle_path,
    sidecar_format,
    sidecar_track,
    subtitle_charset,
)
from media_server.webvtt import subtitle_webvtt_command


def test_sidecar_subtitles_belong_to_the_film_they_are_named_after(tmp_path: Path) -> None:
    """Only files named after this film, in its own folder, and in a stable order."""
    film = tmp_path / "Film (2019).mkv"
    film.write_bytes(b"film")
    for name in (
        "Film (2019).srt",
        "Film (2019).pl.srt",
        "Film (2019).en.forced.ass",
        "Film (2019) - polish.vtt",
    ):
        (tmp_path / name).write_text("1\n", encoding="utf-8")
    # Everything below belongs to something else, or is not a subtitle at all.
    (tmp_path / "Inny film (2020).pl.srt").write_text("1\n", encoding="utf-8")
    (tmp_path / "Film (2019).nfo").write_text("1\n", encoding="utf-8")
    (tmp_path / "Film (2019).sub").write_text("1\n", encoding="utf-8")
    (tmp_path / "Film (2019) Extras.mkv").write_bytes(b"film")

    found = [path.name for path in external_subtitle_files(item_of(film))]
    assert found == [
        "Film (2019) - polish.vtt",
        "Film (2019).en.forced.ass",
        "Film (2019).pl.srt",
        "Film (2019).srt",
    ]

    # A sidecar's name is read for a language, and never sent on as a path.
    tracks = [sidecar_track(item_of(film), path, index)
              for index, path in enumerate(external_subtitle_files(item_of(film)))]
    assert [track["language"] for track in tracks] == ["pol", "eng", "pol", "und"]
    assert tracks[1]["forced"] is True
    assert tracks[3].get("title") is None
    assert all(track["supported"] and track["source"] == "external" for track in tracks)
    assert all("path" not in track and str(tmp_path) not in repr(track) for track in tracks)


def test_a_sidecar_goes_to_the_film_whose_name_matches_furthest(tmp_path: Path) -> None:
    """`Film 2.pl.srt` starts with `Film` too, and belongs to neither by accident."""
    short = tmp_path / "Film.mkv"
    long = tmp_path / "Film 2.mkv"
    for film in (short, long):
        film.write_bytes(b"film")
    (tmp_path / "Film.pl.srt").write_text("1\n", encoding="utf-8")
    (tmp_path / "Film 2.pl.srt").write_text("1\n", encoding="utf-8")

    assert [path.name for path in external_subtitle_files(item_of(short))] == ["Film.pl.srt"]
    assert [path.name for path in external_subtitle_files(item_of(long))] == ["Film 2.pl.srt"]

    # Two containers of the same film share the subtitle.
    twin = tmp_path / "Film.avi"
    twin.write_bytes(b"film")
    assert [path.name for path in external_subtitle_files(item_of(twin))] == ["Film.pl.srt"]


def test_sidecar_track_numbers_continue_after_the_embedded_ones(tmp_path: Path) -> None:
    """One integer names a track everywhere, and it resolves back to one file."""
    film = tmp_path / "Serial S01E02.mkv"
    film.write_bytes(b"film")
    (tmp_path / "Serial S01E02.pl.srt").write_text("1\n", encoding="utf-8")
    (tmp_path / "Serial S01E02.en.srt").write_text("1\n", encoding="utf-8")
    resolved = item_of(film)
    info = {
        "subtitle_tracks": [
            {"index": 0, "source": "embedded", "supported": True},
            {"index": 1, "source": "external", "supported": True},
            {"index": 2, "source": "external", "supported": True},
        ]
    }

    assert external_subtitle_path(resolved, info, 0) is None
    assert external_subtitle_path(resolved, info, 1).name == "Serial S01E02.en.srt"
    assert external_subtitle_path(resolved, info, 2).name == "Serial S01E02.pl.srt"
    assert external_subtitle_path(resolved, info, 9) is None

    config = StereoConfig(ffmpeg_path="ffmpeg", bitrate_kbps=192)
    sidecar = external_subtitle_path(resolved, info, 1)
    command = subtitle_webvtt_command(resolved, config, 1, sidecar, "cp1250")
    # The file is the track, so the film is not even opened and the number is
    # not carried into the mapping.
    assert command[command.index("-i") + 1] == str(sidecar)
    assert command[command.index("-map") + 1] == "0:s:0"
    assert command[command.index("-sub_charenc") + 1] == "cp1250"
    assert str(film) not in command
    # An embedded track is unchanged by any of this.
    embedded = subtitle_webvtt_command(resolved, config, 1)
    assert embedded[embedded.index("-i") + 1] == str(film)
    assert embedded[embedded.index("-map") + 1] == "0:s:1"
    assert "-sub_charenc" not in embedded


def test_subtitle_encoding_is_guessed_only_when_utf8_is_impossible() -> None:
    """A guess is made because refusing costs the whole subtitle; it is stated as one."""
    assert subtitle_charset("Zażółć gęślą jaźń".encode("utf-8")) is None
    assert subtitle_charset(b"\xef\xbb\xbfZa" + "żółć".encode("utf-8")) is None
    assert subtitle_charset(b"plain ascii cue text") is None
    assert subtitle_charset("Zażółć gęślą jaźń".encode("cp1250")) == "cp1250"
    # A character cut in half by the end of the sample is where we stopped reading.
    assert subtitle_charset("aaaaaaaaaaż".encode("utf-8")[:-1]) is None


def test_a_sidecar_that_is_a_link_is_not_offered(tmp_path: Path, monkeypatch) -> None:
    """A link named Film.pl.srt could point anywhere the service can read."""

    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    (tmp_path / "Film.en.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    secret = tmp_path / "outside.txt"
    secret.write_text("not a subtitle", encoding="utf-8")
    link = tmp_path / "Film.pl.srt"
    try:
        os.symlink(secret, link)
    except (OSError, NotImplementedError):
        # Windows without the privilege cannot make a symlink: pretend the file is one.
        link.write_text("1\n00:00:00,000 --> 00:00:01,000\nX\n", encoding="utf-8")
        real_lstat = Path.lstat

        def lstat(self: Path, *args, **kwargs):
            facts = real_lstat(self, *args, **kwargs)
            if self.name != link.name:
                return facts
            fields = list(facts[:10])
            fields[0] = stat.S_IFLNK | 0o777
            return os.stat_result(fields)

        monkeypatch.setattr(Path, "lstat", lstat)

    assert [path.name for path in external_subtitle_files(item_of(film))] == ["Film.en.srt"]


def test_a_sub_file_is_offered_only_when_it_is_microdvd_text(tmp_path: Path) -> None:
    """`.sub` is MicroDVD text or the binary half of a VobSub pair; the bytes decide, not the name."""

    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    (tmp_path / "Film.pl.sub").write_bytes(
        b"\xef\xbb\xbf{1}{1}23.976\r\n{24}{72}Cze\xc5\x9b\xc4\x87|druga linia\r\n{100}{150}{y:i}Kursywa\r\n"
    )
    # VobSub: MPEG program stream packets, read through the .idx beside them.
    (tmp_path / "Film.sub").write_bytes(b"\x00\x00\x01\xba" + bytes(2044))
    (tmp_path / "Film.idx").write_text("# VobSub index file, v7\nsize: 720x576\n", encoding="ascii")
    # SubViewer calls itself .sub as well.
    (tmp_path / "Film.en.sub").write_text("[INFORMATION]\n00:00:01.00,00:00:03.00\nHello\n", encoding="ascii")

    assert sidecar_format(tmp_path / "Film.pl.sub") == "microdvd"
    assert sidecar_format(tmp_path / "Film.sub") == "vobsub"
    assert sidecar_format(tmp_path / "Film.en.sub") is None
    found = external_subtitle_files(item_of(film))
    assert [path.name for path in found] == ["Film.pl.sub"]
    track = sidecar_track(item_of(film), found[0], 0)
    assert (track["codec"], track["language"], track["supported"]) == ("microdvd", "pol", True)


def test_a_microdvd_sidecar_is_read_at_the_films_frame_rate(tmp_path: Path) -> None:
    """Frames, not times: counted at the rate the file names, else at the film's own."""
    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    sidecar = tmp_path / "Film.pl.sub"
    sidecar.write_text("{24}{72}Hej\n", encoding="utf-8")
    srt = tmp_path / "Film.pl.srt"
    srt.write_text("1\n", encoding="utf-8")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")

    command = subtitle_webvtt_command(item, config, 2, sidecar, None, "24000/1001")
    # The demuxer is named (FFmpeg's probe wants three lines), the fallback rate given, both before the input.
    assert command[command.index("-f") + 1] == "microdvd" and command.index("-f") < command.index("-i")
    assert command[command.index("-subfps") + 1] == "24000/1001" and command.index("-subfps") < command.index("-i")
    # Without a known rate FFmpeg's own default stands, and other sidecars are untouched.
    assert "-subfps" not in subtitle_webvtt_command(item, config, 2, sidecar)
    plain = subtitle_webvtt_command(item, config, 2, srt, None, "24000/1001")
    assert "-subfps" not in plain and "microdvd" not in plain
    # The rate is part of what a MicroDVD conversion is cached under, and of nothing else's.
    assert webvtt.subtitle_cache_file(item, config, 2, sidecar, "25") != webvtt.subtitle_cache_file(
        item, config, 2, sidecar, "24000/1001"
    )
    assert webvtt.subtitle_cache_file(item, config, 2, srt, "25") == webvtt.subtitle_cache_file(item, config, 2, srt)


def test_the_films_frame_rate_is_read_back_the_way_ffmpeg_means_it() -> None:
    """FFmpeg prints 23.976 as "23.98 fps"; read as 23.98, a two-hour film's last cue lands 1.2 s early."""

    assert stream_frame_rate(", yuv420p, 1920x800 [SAR 1:1 DAR 12:5], 23.98 fps, 23.98 tbr, 1k tbn") == "24000/1001"
    assert stream_frame_rate(", yuv420p, 720x576 [SAR 16:15 DAR 4:3], 25 fps, 25 tbr, 1k tbn") == "25"
    assert stream_frame_rate(", 1280x720, 29.97 fps, 29.97 tbr, 90k tbn") == "30000/1001"
    assert stream_frame_rate(", 1920x1080, 59.94 tbr, 90k tbn") == "60000/1001"
    assert stream_frame_rate(", 640x480, 12.5 fps, 12.5 tbr") == "12.5"
    assert stream_frame_rate(", 1920x1080, 1k tbn") is None


def test_the_probe_offers_a_microdvd_sidecar_with_the_films_rate(tmp_path: Path, monkeypatch) -> None:
    film = tmp_path / "Film.avi"
    film.write_bytes(b"film")
    (tmp_path / "Film.pl.sub").write_text("{24}{72}Hej\n{100}{150}Druga\n", encoding="utf-8")
    stderr = (
        b"Input #0, avi, from 'Film.avi':\n  Duration: 01:30:00.00, start: 0.000000, bitrate: 1200 kb/s\n"
        b"  Stream #0:0: Video: mpeg4 (Advanced Simple Profile) (XVID / 0x44495658), yuv420p, 720x304"
        b" [SAR 1:1 DAR 45:19], 1000 kb/s, 23.98 fps, 23.98 tbr, 23.98 tbn\n"
        b"  Stream #0:1: Audio: mp3 (U[0][0][0] / 0x0055), 48000 Hz, stereo, fltp, 128 kb/s\n"
    )

    async def probe(_item, _config):
        return stderr

    monkeypatch.setattr(media_info, "_probe_stderr", probe)
    media_info._PROBE_CACHE.clear()
    info = asyncio.run(media_info.probe_media_info(item_of(film), StereoConfig(ffmpeg_path="ffmpeg")))

    assert info["video_frame_rate"] == "24000/1001"
    assert [(track["codec"], track["source"]) for track in info["subtitle_tracks"]] == [("microdvd", "external")]


def test_the_background_pass_converts_a_microdvd_sidecar_at_the_films_rate(tmp_path: Path, monkeypatch) -> None:

    film = tmp_path / "Film.avi"
    film.write_bytes(b"film")
    sidecar = tmp_path / "Film.pl.sub"
    sidecar.write_text("{24}{72}Hej\n", encoding="utf-8")
    item = item_of(film)
    from types import SimpleNamespace

    config = SimpleNamespace(stereo=StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache"))
    info = {
        "video_frame_rate": "25",
        "subtitle_tracks": [{"index": 0, "source": "external", "supported": True, "codec": "microdvd"}],
    }
    seen: list[tuple] = []

    async def convert(_item, _config, track, _start, _semaphore, source, frame_rate=None):
        seen.append((track, source.name, frame_rate))
        return b"WEBVTT\n"

    monkeypatch.setattr(subtitle_jobs, "extract_subtitle_webvtt", convert)
    status = {"cached_tracks": 0, "generated_tracks": 0, "errors": 0}
    failed = asyncio.run(subtitle_jobs._warm_text(item, info, config, status, asyncio.Semaphore(1), False))

    assert failed == 0 and status["generated_tracks"] == 1
    assert seen == [(0, "Film.pl.sub", "25")]
