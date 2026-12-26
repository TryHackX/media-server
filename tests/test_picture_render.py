"""Drawing picture subtitles: what is on a frame, from which copy it is read, and under which key it is kept."""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from media_tools import item_of
from picture_harness import _cue, _FakeFFmpeg, _media, _pgs, _picture, _png, _showinfo

from media_server import subtitle_jobs, subtitle_pictures
from media_server.config import StereoConfig
from media_server.ffmpeg_process import StereoTranscodeError
from media_server.paths import ResolvedItem
from media_server.subtitle_pictures import (
    _Frame,
    extract_command,
    extracted_frames_command,
    frame_times,
    identify_frames,
    picture_cache_dir,
    picture_render_version,
    plan_cues,
    png_is_blank,
    read_picture_manifest,
    render_film_pictures,
    render_subtitle_pictures,
    subtitle_canvas,
    subtitle_frames_command,
    sweep_stale_work,
)


def test_one_picture_per_cue_not_one_per_frame_of_film(tmp_path: Path) -> None:
    """`-fps_mode passthrough` is what makes this a thousand images, not 145,000."""
    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    config = StereoConfig(ffmpeg_path="ffmpeg")

    command = subtitle_frames_command(item_of(film), config, 2, tmp_path / "out")
    assert command[command.index("-fps_mode") + 1] == "passthrough"
    # Timestamps only: what a frame shows is read from its picture (identify_frames).
    assert command[command.index("-filter_complex") + 1] == "[0:s:2]showinfo=checksum=0[v]"
    assert command[command.index("-map") + 1] == "[v]"
    assert command[command.index("-f") + 1] == "image2"
    assert command[-1].endswith("%06d.png")


def test_the_subtitle_canvas_is_stated_rather_than_guessed(tmp_path: Path) -> None:
    """A line near the bottom of the disc's frame must not fall off a cropped film."""
    # A 2.35:1 rip: the disc's 16:9 frame is restored, so nothing is cut.
    assert subtitle_canvas({}, (1920, 808)) == (1920, 1080)
    assert subtitle_canvas({}, (1280, 536)) == (1280, 720)
    # An ordinary 16:9 or 4:3 file is left exactly as it was.
    assert subtitle_canvas({}, (1920, 1080)) == (1920, 1080)
    assert subtitle_canvas({}, (720, 480)) == (720, 480)
    # When the container states the subtitle's own frame, that is the answer.
    assert subtitle_canvas({"canvas_width": 1920, "canvas_height": 1080}, (1920, 808)) == (1920, 1080)
    assert subtitle_canvas({"canvas_width": 720, "canvas_height": 576}, (720, 304)) == (720, 576)
    assert subtitle_canvas({}, None) is None

    # And it reaches FFmpeg as an input option, before -i.
    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    config = StereoConfig(ffmpeg_path="ffmpeg")
    command = subtitle_frames_command(
        item_of(film), config, 0, tmp_path, (1920, 808), canvas=(1920, 1080)
    )
    assert command[command.index("-canvas_size") + 1] == "1920x1080"
    assert command.index("-canvas_size") < command.index("-i")
    assert command[command.index("-filter_complex") + 1] == (
        "[0:s:0]scale=1920:808:force_original_aspect_ratio=increase,crop=1920:808,showinfo=checksum=0[v]"
    )


def test_blank_frames_are_the_ends_of_cues() -> None:
    """A cue's end is the moment its picture goes away — the next, empty frame."""
    frames = [
        _Frame(index=0, seconds=1.0, blank=False, checksum="AAAAAAAA"),
        _Frame(index=1, seconds=3.0, blank=True, checksum="00000000"),
        _Frame(index=2, seconds=4.5, blank=False, checksum="BBBBBBBB"),
        _Frame(index=3, seconds=7.0, blank=True, checksum="00000000"),
    ]
    # Only the drawn frames become cues, and each ends where the next frame begins.
    assert plan_cues(frames) == [(0, 1.0, 3.0), (2, 4.5, 7.0)]


def test_a_redrawn_picture_is_still_the_same_cue() -> None:
    """PGS clears and re-draws at the same instant: what stays on screen is one subtitle."""
    frames = [
        _Frame(index=0, seconds=49.165, blank=True, checksum="00000000"),     # clear, at the same instant as…
        _Frame(index=1, seconds=49.165, blank=False, checksum="79AD7E83"),    # …the picture that replaces it
        _Frame(index=2, seconds=51.584, blank=False, checksum="79AD7E83"),    # the very same picture, re-sent
        _Frame(index=3, seconds=51.585, blank=True, checksum="00000000"),     # and finally wiped
    ]
    assert plan_cues(frames) == [(1, 49.165, 51.585)]


def test_a_last_cue_with_no_blank_after_it_is_kept() -> None:
    """Some files simply stop; dropping that cue would lose a real line."""
    frames = [_Frame(index=0, seconds=10.0, blank=False, checksum="A")]
    assert plan_cues(frames) == [(0, 10.0, 14.0)]
    # And a cue that would run for an hour is clamped rather than believed.
    long_gap = [
        _Frame(index=0, seconds=0.0, blank=False, checksum="A"),
        _Frame(index=1, seconds=4000.0, blank=True, checksum="0"),
    ]
    assert plan_cues(long_gap) == [(0, 0.0, 30.0)]
    # A frame with nothing after it and nothing drawn is not a cue at all.
    assert plan_cues([_Frame(index=0, seconds=1.0, blank=True, checksum="0")]) == []
    # Nor is a flicker too short for anyone to read.
    flicker = [
        _Frame(index=0, seconds=1.0, blank=False, checksum="A"),
        _Frame(index=1, seconds=1.001, blank=True, checksum="0"),
    ]
    assert plan_cues(flicker) == []


def _reads_of(item: ResolvedItem, fake: _FakeFFmpeg) -> list[str]:
    """Every FFmpeg run that opened the film itself, by what it was for."""
    return [what for what, command in fake.calls if command[command.index("-i") + 1] == str(item.path)]


def test_a_film_with_many_picture_tracks_is_read_once(tmp_path: Path, monkeypatch) -> None:
    """24.6 TB of reading for the library came from one full read of a film per track."""
    item = _media(tmp_path, "Film.mkv")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    fake = _FakeFFmpeg({0: _cue("AAAAAAAA"), 1: _cue("BBBBBBBB", 2.0, 5.5), 2: []}, packets={2: 0})
    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)

    results = asyncio.run(render_film_pictures(item, config, _pgs(0, 1, 2), (1920, 1080)))

    assert _reads_of(item, fake) == ["Subtitle extraction"], "the film was read more than once"
    extraction = fake.calls[0][1]
    maps = [extraction[position + 1] for position, argument in enumerate(extraction) if argument == "-map"]
    assert maps == ["0:s:0", "0:s:1", "0:s:2"]
    assert extraction.count("-output_ts_offset") == 3 and "null" not in extraction
    assert {index: result.state for index, result in results.items()} == {0: "rendered", 1: "rendered", 2: "empty"}
    drawn = [command for what, command in fake.calls if what == "Subtitle rendering"]
    # The slot without a single packet is empty without being drawn at all.
    assert len(drawn) == 2
    for command in drawn:
        assert "-copyts" in command and command[command.index("-itsoffset") + 1] == "-3600"
    assert read_picture_manifest(picture_cache_dir(item, config, 1))["cues"] == [
        {"start": 2.0, "end": 5.5, "frame": "000002"}
    ]
    # Only the picture a cue names is kept, and the copies do not outlive the pass.
    kept = sorted(path.name for path in picture_cache_dir(item, config, 0).iterdir())
    assert kept == ["000002.png", "manifest.json"]
    assert list((tmp_path / "cache" / "work").iterdir()) == []

    fake.calls.clear()
    again = asyncio.run(render_film_pictures(item, config, _pgs(0, 1), (1920, 1080)))
    assert {result.state for result in again.values()} == {"cached"} and fake.calls == []


def test_one_track_of_an_ordinary_file_is_drawn_straight_from_the_film(tmp_path: Path, monkeypatch) -> None:
    """One pass either way — and drawn while it is read, which a copy cannot be."""
    item = _media(tmp_path, "Film.mkv")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    fake = _FakeFFmpeg({3: _cue("CCCCCCCC")})
    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)

    manifest = asyncio.run(render_subtitle_pictures(item, config, 3, (1920, 1080), None, _pgs(3)[0]))

    assert manifest["cues"] == [{"start": 1.0, "end": 3.0, "frame": "000002"}]
    assert _reads_of(item, fake) == ["Subtitle rendering"]
    command = fake.calls[0][1]
    assert command[command.index("-filter_complex") + 1].startswith("[0:s:3]")
    assert "-copyts" not in command and "-nostats" in command


def test_a_transport_stream_is_copied_with_the_picture_setting_its_clock(tmp_path: Path, monkeypatch) -> None:
    """Decoded alone, a late-starting track of a .m2ts gets its own zero and every cue comes early; the picture sets the right one."""
    item = _media(tmp_path, "00141.m2ts")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    fake = _FakeFFmpeg({0: _cue("AAAAAAAA")})
    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)

    # Even a single track goes through the copy here.
    result = asyncio.run(render_film_pictures(item, config, _pgs(0), (1920, 1080)))[0]

    assert result.state == "rendered"
    extraction = fake.calls[0][1]
    anchor = extraction.index("0:v:0?")
    assert extraction[anchor - 1 : anchor + 6] == ["-map", "0:v:0?", "-c", "copy", "-f", "null", "-"]
    assert anchor < extraction.index("0:s:0")
    # Raw .sup refuses packets an .m2ts carries, and only Blu-ray mode files PGS as PGS.
    copy = extraction[extraction.index("0:s:0") :]
    assert copy[copy.index("-f") + 1] == "mpegts" and copy[copy.index("-f") + 2].endswith("0.m2ts")
    assert copy[copy.index("-muxdelay") + 1] == "0" and copy[copy.index("-muxpreload") + 1] == "0"
    assert copy[copy.index("-mpegts_m2ts_mode") + 1] == "1"
    assert picture_render_version(item) == "pictures-v3"
    assert picture_render_version(_media(tmp_path, "Film.mkv")) == "pictures-v2"

    # When the copy fails, the track drawn straight from the film is anchored on the picture too.
    fallback = subtitle_pictures.subtitle_frames_command(item, config, 0, tmp_path / "out")
    assert fallback[-7:] == ["-map", "0:v:0?", "-c", "copy", "-f", "null", "-"]
    assert "0:v:0?" not in subtitle_pictures.subtitle_frames_command(
        _media(tmp_path, "Film.mkv"), config, 0, tmp_path / "out"
    )

    # The copied track is output 1 — output 0 is the picture — and its count is read there.
    empty = _media(tmp_path, "00142.m2ts")
    fake = _FakeFFmpeg({0: _cue("AAAAAAAA")}, packets={0: 0})
    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)
    assert asyncio.run(render_film_pictures(empty, config, _pgs(0), (1920, 1080)))[0].state == "empty"


def test_a_copy_that_fails_falls_back_to_a_pass_per_track(tmp_path: Path, monkeypatch) -> None:
    """Slower than one read, never worse than before — once the tolerant copy has failed too."""
    item = _media(tmp_path, "Film.mkv")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    fake = _FakeFFmpeg({0: _cue("AAAAAAAA"), 1: _cue("BBBBBBBB")}, extraction_fails=True)
    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)

    results = asyncio.run(render_film_pictures(item, config, _pgs(0, 1), (1920, 1080)))

    assert {result.state for result in results.values()} == {"rendered"}
    assert _reads_of(item, fake) == [
        "Subtitle extraction", "Subtitle extraction", "Subtitle rendering", "Subtitle rendering"
    ]


def test_a_sup_that_refuses_a_packet_is_copied_again_as_a_transport_stream(tmp_path: Path, monkeypatch) -> None:
    """One cut-short PGS segment ended the copy of a 40 GB .m2ts, and every track read the film again."""
    item = _media(tmp_path, "Film.mkv")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    fake = _FakeFFmpeg({0: _cue("AAAAAAAA"), 1: _cue("BBBBBBBB", 2.0, 5.5)}, sup_refuses=True)
    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)

    results = asyncio.run(render_film_pictures(item, config, _pgs(0, 1), (1920, 1080)))

    assert {index: result.state for index, result in results.items()} == {0: "rendered", 1: "rendered"}
    # Two reads of the film at most, and no track drawn straight from it.
    assert _reads_of(item, fake) == ["Subtitle extraction", "Subtitle extraction"]
    second = [command for what, command in fake.calls if what == "Subtitle extraction"][1]
    assert second.count("mpegts") == 2 and "sup" not in second
    drawn = [command[command.index("-i") + 1] for what, command in fake.calls if what == "Subtitle rendering"]
    assert sorted(Path(source).name for source in drawn) == ["0.m2ts", "1.m2ts"]
    assert read_picture_manifest(picture_cache_dir(item, config, 1))["cues"] == [
        {"start": 2.0, "end": 5.5, "frame": "000002"}
    ]


def test_what_cannot_be_copied_out_is_drawn_from_the_film(tmp_path: Path, monkeypatch) -> None:
    """XSUB has no file of its own to go into; a track with no known canvas needs the film's video."""
    item = _media(tmp_path, "Film.mkv")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    fake = _FakeFFmpeg({0: _cue("AAAAAAAA"), 1: _cue("BBBBBBBB"), 2: _cue("CCCCCCCC")})
    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)
    tracks = [*_pgs(0, 1), {"index": 2, "codec": "xsub", "image": True}]

    results = asyncio.run(render_film_pictures(item, config, tracks, (1920, 1080)))

    assert {result.state for result in results.values()} == {"rendered"}
    assert sorted(_reads_of(item, fake)) == ["Subtitle extraction", "Subtitle rendering"]
    extraction = next(command for what, command in fake.calls if what == "Subtitle extraction")
    assert "0:s:2" not in extraction


def test_the_copy_and_the_drawing_agree_on_the_offset(tmp_path: Path) -> None:
    item = _media(tmp_path, "Film.mkv")
    config = StereoConfig(ffmpeg_path="ffmpeg")
    copy = extract_command(item, config, [(4, "sup", tmp_path / "4.sup")])
    drawing = extracted_frames_command(config, tmp_path / "4.sup", tmp_path / "out", (1920, 808), canvas=(1920, 1080))
    assert copy[copy.index("-output_ts_offset") + 1] == "3600"
    assert drawing[drawing.index("-itsoffset") + 1] == "-3600"
    assert drawing.index("-copyts") < drawing.index("-i") and drawing.index("-canvas_size") < drawing.index("-i")
    assert drawing[drawing.index("-filter_complex") + 1] == (
        "[0:s:0]scale=1920:808:force_original_aspect_ratio=increase,crop=1920:808,showinfo=checksum=0[v]"
    )


def test_copies_left_by_a_killed_process_are_swept_and_fresh_ones_kept(tmp_path: Path) -> None:
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path)
    old = tmp_path / "work" / "123-old"
    fresh = tmp_path / "work" / "456-fresh"
    old.mkdir(parents=True)
    fresh.mkdir()
    (old / "0.sup").write_bytes(b"x")
    stale = time.time() - 7 * 3600
    os.utime(old, (stale, stale))
    assert sweep_stale_work(config) == 1
    assert not old.exists() and fresh.exists()


@pytest.mark.parametrize("suffix", [".m2ts", ".ts", ".mts", ".vob", ".mpg"])
def test_transport_and_program_streams_are_keyed_apart(tmp_path: Path, suffix: str) -> None:
    item = _media(tmp_path, f"Film{suffix}")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    assert picture_render_version(item) == "pictures-v3"
    assert picture_cache_dir(item, config, 0) != picture_cache_dir(
        _media(tmp_path, "Film.mkv"), config, 0
    )
    # Films already recorded as done under the old key are walked again.
    assert subtitle_jobs._STATE_VERSION.startswith("3/")


def test_what_a_frame_shows_is_read_from_its_picture(tmp_path: Path) -> None:
    """Equal bytes are the same picture, and the transparent one is the blank that ends it."""
    for index, checksum in enumerate(["00000000", "AAAAAAAA", "AAAAAAAA", "00000000", "BBBBBBBB", "00000000"]):
        (tmp_path / f"{index + 1:06d}.png").write_bytes(_picture(checksum))
    stderr = "".join(
        _showinfo(index, seconds, "ignored", 1.0)
        for index, seconds in enumerate([1.0, 1.0, 2.9, 3.0, 4.0, 6.5])
    )

    frames = identify_frames(tmp_path, frame_times(stderr))

    assert [frame.blank for frame in frames] == [True, False, False, True, False, True]
    assert frames[1].checksum == frames[2].checksum != frames[4].checksum
    assert plan_cues(frames) == [(1, 1.0, 3.0), (4, 4.0, 6.5)]


def test_a_blank_picture_is_one_with_every_pixel_zero(tmp_path: Path) -> None:
    blank, drawn, other = tmp_path / "blank.png", tmp_path / "drawn.png", tmp_path / "palette.png"
    blank.write_bytes(_png(3, 3, bytes(36)))
    pixels = bytearray(36)
    pixels[35] = 1  # one byte of alpha in the last pixel is enough to be seen
    drawn.write_bytes(_png(3, 3, bytes(pixels)))
    other.write_bytes(_png(3, 3, bytes(36), colour=3))
    assert png_is_blank(blank) is True
    assert png_is_blank(drawn) is False
    # Not what the encoder is handed: refused, not guessed at.
    with pytest.raises(StereoTranscodeError):
        png_is_blank(other)


def test_a_frame_without_its_picture_fails_the_track(tmp_path: Path) -> None:
    (tmp_path / "000001.png").write_bytes(_picture("AAAAAAAA"))
    with pytest.raises(StereoTranscodeError):
        identify_frames(tmp_path, [(0, 1.0), (1, 2.0)])


def test_a_track_drawn_smaller_than_the_film_is_stored_at_its_own_size() -> None:
    """A UHD disc's PGS is 1920x1080; cut to the film's shape at that size, never upscaled."""
    native = subtitle_pictures.native_picture_size
    assert native((3840, 2160), (1920, 1080)) == (1920, 1080)
    # A 2.40:1 4K film keeps the middle of the authored frame, as the cover and crop did at full size.
    assert native((3840, 1600), (1920, 1080)) == (1920, 800)
    # The film's size or larger is stored as it always was.
    assert native((1920, 1080), (1920, 1080)) is None
    assert native((1280, 720), (1920, 1080)) is None
    assert native((3840, 2160), None) is None and native(None, (1920, 1080)) is None
    assert subtitle_pictures.native_filter((1920, 800), background=True) == "crop=1920:800,scale=threads=1,"


def test_the_authored_size_is_read_from_every_copy_in_one_ffmpeg(tmp_path: Path, monkeypatch) -> None:
    config = StereoConfig(ffmpeg_path="ffmpeg")
    stderr = (
        "Input #0, sup, from '0.sup':\n  Stream #0:0: Subtitle: hdmv_pgs_subtitle (pgssub), 1920x1080, start 3673.19\n"
        "Input #1, mpegts, from '3.m2ts':\n  Stream #1:0[0x1200]: Subtitle: hdmv_pgs_subtitle (pgssub)"
        " ([144][0][0][0] / 0x0090), 3840x2160, start 3602.41\n"
        "Input #2, sup, from '5.sup':\n  Stream #2:0: Subtitle: hdmv_pgs_subtitle (pgssub)\n"
    )
    calls = []

    async def run(command, *, timeout, background, what):
        calls.append(command)
        return 1, stderr

    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", run)
    copies = {0: (tmp_path / "0.sup", 7), 3: (tmp_path / "3.m2ts", 4), 5: (tmp_path / "5.sup", 2), 6: (tmp_path / "6.sup", 0)}
    sizes = asyncio.run(subtitle_pictures._authored_sizes(config, copies, background=True))

    # A size FFmpeg does not report is not guessed, and an empty copy is not even opened.
    assert sizes == {0: (1920, 1080), 3: (3840, 2160)}
    assert len(calls) == 1 and calls[0].count("-i") == 3


def test_a_4k_film_with_1080p_pgs_is_rendered_native_and_scaled_by_the_player(tmp_path: Path, monkeypatch) -> None:
    item = _media(tmp_path, "Film.mkv")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    fake = _FakeFFmpeg({0: _cue("AAAAAAAA", 2.0, 5.5)}, authored={0: (1920, 1080)})
    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)

    # One track of an ordinary file, yet copied: the copy is where its size can be read.
    result = asyncio.run(render_film_pictures(item, config, _pgs(0), (3840, 1600), background=True))[0]

    assert [what for what, _ in fake.calls] == ["Subtitle extraction", "Subtitle probe", "Subtitle rendering"]
    drawing = fake.calls[-1][1]
    assert drawing[drawing.index("-canvas_size") + 1] == "1920x1080"
    assert drawing[drawing.index("-filter_complex") + 1] == "[0:s:0]crop=1920:800,scale=threads=1,showinfo=checksum=0[v]"
    # Cue times and the picture choice are exactly what they were; only the size and the key changed.
    assert result.manifest == {"width": 1920, "height": 800, "scale": 2.0, "cues": [
        {"start": 2.0, "end": 5.5, "frame": "000002"}
    ]}
    native = picture_cache_dir(item, config, 0, native=True)
    assert subtitle_pictures.find_picture_track(item, config, 0) == (native, result.manifest)
    assert read_picture_manifest(picture_cache_dir(item, config, 0)) is None


def test_an_upscaled_4k_track_already_rendered_is_still_served(tmp_path: Path, monkeypatch) -> None:
    item = _media(tmp_path, "Film.mkv")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    legacy = picture_cache_dir(item, config, 0)
    legacy.mkdir(parents=True)
    old = {"width": 3840, "height": 2160, "cues": [{"start": 1.0, "end": 3.0, "frame": "000002"}]}
    (legacy / "manifest.json").write_text(json.dumps(old), encoding="utf-8")
    fake = _FakeFFmpeg({0: _cue("AAAAAAAA")}, authored={0: (1920, 1080)})
    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)

    result = asyncio.run(render_film_pictures(item, config, _pgs(0), (3840, 2160)))[0]

    assert result.state == "cached" and result.manifest == old and fake.calls == []
    assert subtitle_pictures.find_picture_track(item, config, 0) == (legacy, old)


def test_pgs_drawn_at_the_films_own_4k_size_is_stored_as_before(tmp_path: Path, monkeypatch) -> None:
    item = _media(tmp_path, "Film.mkv")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    fake = _FakeFFmpeg({0: _cue("AAAAAAAA")}, authored={0: (3840, 2160)})
    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)

    result = asyncio.run(render_film_pictures(item, config, _pgs(0), (3840, 2160)))[0]

    drawing = fake.calls[-1][1]
    assert "scale=3840:2160:force_original_aspect_ratio=increase" in drawing[drawing.index("-filter_complex") + 1]
    assert result.manifest["width"] == 3840 and "scale" not in result.manifest
    assert read_picture_manifest(picture_cache_dir(item, config, 0)) == result.manifest
