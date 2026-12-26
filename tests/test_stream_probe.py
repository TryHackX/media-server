"""Asking FFmpeg about a film: what is read, how many ask at once, and why it failed."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from media_tools import item_of

from media_server import compatible_stream, ffmpeg_process, media_info
from media_server.config import StereoConfig
from media_server.ffmpeg_process import ffmpeg_reason
from media_server.media_info import _STREAM_PATTERN, _parsed_media_info, _stream_facts


def test_a_file_held_for_a_moment_is_asked_about_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    answers = [b"film.mkv: Permission denied\n",
               b"Input #0, matroska,webm, from 'film.mkv':\n  Duration: 00:01:00.00, start: 0.000000\n    Stream #0:0: Video: h264 (High), yuv420p, 1920x1080\n"]

    async def header(*_: object) -> bytes:
        return answers.pop(0) if len(answers) > 1 else answers[0]

    monkeypatch.setattr(media_info, "_probe_header", header)
    config = StereoConfig(ffmpeg_path="ffmpeg")
    assert [asyncio.run(media_info.probe_media_info(item_of(film), config))["video_codec"] for _ in range(2)] == [None, "h264"]


def test_stream_lines_are_read_whichever_order_the_container_prints() -> None:
    """Matroska writes `#0:1(pol):`, MP4 writes `#0:1[0x2](und):` — both are streams."""

    matroska = (
        b"  Stream #0:1(pol): Audio: ac3, 48000 Hz, 5.1(side), fltp, 448 kb/s (default)\n"
        b"  Stream #0:3(eng): Subtitle: subrip (srt)\n"
    )
    mp4 = (
        b"  Stream #0:0[0x1](und): Video: h264 (High), yuv420p, 1128x480, 476 kb/s, 25 fps (default)\n"
        b"  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 48000 Hz, stereo, fltp, 128 kb/s\n"
    )
    found = [
        (match.group("kind"), match.group("language"), match.group("codec"))
        for match in _STREAM_PATTERN.finditer(matroska + mp4)
    ]
    assert found == [
        (b"Audio", b"pol", b"ac3"),
        (b"Subtitle", b"eng", b"subrip"),
        (b"Video", b"und", b"h264"),
        (b"Audio", b"und", b"aac"),
    ]


def test_a_track_keeps_the_name_its_file_gives_it(tmp_path: Path) -> None:
    """Two Polish tracks are told apart by "Lektor" and "Dubbing"; the film's own title is nobody's name."""

    stderr = (
        b"Input #0, matroska,webm, from 'x.mkv':\n  Metadata:\n    title           : Tytul filmu\n  Duration: 01:00:00.00\n"
        b"  Chapters:\n    Chapter #0:0: start 0.000000, end 60.000000\n      Metadata:\n        title           : Rozdzial\n"
        b"  Stream #0:0: Video: h264 (High), yuv420p, 1920x1080, 24 fps (default)\n"
        b"  Stream #0:1(pol): Audio: ac3, 48000 Hz, stereo, fltp, 192 kb/s (default)\n    Metadata:\n      title           : Lektor\r\n"
        b"  Stream #0:2(pol): Audio: ac3, 48000 Hz, 5.1(side), fltp, 448 kb/s\n    Metadata:\n      BPS             : 448000\n      title           : Dubbing \xc5\x82\n"
        b"  Stream #0:3(pol): Subtitle: subrip (srt)\n  Stream #0:4(pol): Subtitle: subrip (srt) (forced)\n    Metadata:\n      title           : Tylko obce kwestie\n"
        b"At least one output file must be specified\n"
    )
    film = tmp_path / "Film.mkv"
    film.write_bytes(b"")
    info = _parsed_media_info(item_of(film), [], stderr)
    assert [track.get("title") for track in info["audio_tracks"]] == ["Lektor", "Dubbing ł"]
    assert [track.get("title") for track in info["subtitle_tracks"]] == [None, "Tylko obce kwestie"]


def test_stream_facts_are_data_not_a_sentence() -> None:
    """The label is written in the browser now, so the service sends the parts."""

    assert _stream_facts("ac3", ", 48000 Hz, 5.1(side), fltp, 640 kb/s (default)") == {
        "codec": "ac3",
        "channel_layout": "5.1",
        "bitrate_kbps": 640,
        "default": True,
    }
    assert _stream_facts("truehd", ", 48000 Hz, 7.1, s32 (24 bit)") == {
        "codec": "truehd",
        "channel_layout": "7.1",
    }
    assert _stream_facts("aac", ", 44100 Hz, stereo") == {"codec": "aac", "channel_layout": "stereo"}
    # Nothing ffmpeg left out is invented.
    assert _stream_facts("dts", "") == {"codec": "dts"}
    assert _stream_facts("subrip", " (forced)") == {"codec": "subrip", "forced": True}


class _CountingProcess:
    """A probe that takes a moment and remembers how many of its kind ran at once."""

    running = 0
    peak = 0

    stdout = stderr = None

    def __init__(self) -> None:
        self.returncode: int | None = None
        self.pid = 0

    async def wait(self) -> int:
        type(self).running += 1
        type(self).peak = max(type(self).peak, type(self).running)
        try:
            await asyncio.sleep(0.02)
        finally:
            type(self).running -= 1
        self.returncode = 0
        return 0


def test_a_burst_of_probes_shares_a_few_slots(tmp_path: Path, monkeypatch) -> None:
    """A scrubbing viewer's stereo-keyframe burst used to start one FFmpeg per request."""
    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg")
    _CountingProcess.running = _CountingProcess.peak = 0

    async def spawn(*_args, **_kwargs):
        return _CountingProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)

    async def burst() -> None:
        # Landing probes and stream probes draw from the same slots.
        await asyncio.gather(
            *(compatible_stream._seek_landing(item, config, 10.0 + second) for second in range(12)),
            *(media_info._probe_stderr(item, config) for _ in range(6)),
        )

    asyncio.run(burst())
    assert _CountingProcess.peak == media_info._PROBE_SLOTS


def test_a_probe_that_cannot_get_a_slot_answers_as_a_failed_probe(tmp_path: Path, monkeypatch) -> None:
    """Landing on the click is a slower seek, not an error — and no FFmpeg is started for it."""
    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    item = item_of(film)
    started: list[object] = []

    async def spawn(*_args, **_kwargs):
        started.append(object())
        return _CountingProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(media_info, "_PROBE_QUEUE_SECONDS", 0.05)

    async def scenario() -> tuple[object, object]:
        gate = media_info._probe_gate()
        for _ in range(media_info._PROBE_SLOTS):
            await gate.acquire()
        try:
            return (
                await compatible_stream._seek_landing(item, StereoConfig(ffmpeg_path="ffmpeg"), 10.0),
                await media_info._probe_stderr(item, StereoConfig(ffmpeg_path="ffmpeg")),
            )
        finally:
            for _ in range(media_info._PROBE_SLOTS):
                gate.release()

    assert asyncio.run(scenario()) == (None, None)
    assert started == []


def test_the_background_probe_asks_again_and_says_why_when_it_cannot(tmp_path: Path, monkeypatch) -> None:
    """The pass had a viewer's twelve seconds, and took a slow answer for a film with nothing in it.

    23 films of the first full run were passed over that way without a word; asked
    again, every one of them was described in a tenth of a second.
    """
    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    (tmp_path / "Film.pl.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHej\n", encoding="utf-8")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg")
    header = (
        b"Input #0, matroska,webm, from 'Film.mkv':\n  Duration: 01:30:00.00, start: 0.000000, bitrate: 1200 kb/s\n"
        b"  Stream #0:0: Video: h264 (High), yuv420p(progressive), 1920x1080, 23.98 fps, 23.98 tbr, 1k tbn\n"
        b"  Stream #0:1(pol): Subtitle: hdmv_pgs_subtitle (pgssub), 1920x1080\n"
    )
    slow = media_info.ProbeFailed("FFmpeg did not describe the file within 60 s")
    answers: list[object] = []
    deadlines: list[float] = []

    async def header_read(_item, _config, deadline):
        deadlines.append(deadline)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(media_info, "_probe_header", header_read)

    def probe():
        media_info._PROBE_CACHE.clear()
        return asyncio.run(media_info.probe_media_info_patiently(item, config, pause_seconds=0))

    answers[:] = [slow, header]
    info, problem = probe()
    assert problem is None and info["duration_seconds"] == 5400.0
    assert [(track["codec"], track["source"]) for track in info["subtitle_tracks"]] == [
        ("hdmv_pgs_subtitle", "embedded"), ("srt", "external")
    ]
    assert deadlines == [media_info._BACKGROUND_PROBE_SECONDS] * 2
    assert media_info._BACKGROUND_PROBE_SECONDS > media_info._PROBE_SECONDS

    # Never described: the reason comes back, the sidecar is still offered, and
    # nothing is remembered for the next asker.
    answers[:] = [slow, slow]
    info, problem = probe()
    assert problem == "FFmpeg did not describe the file within 60 s"
    assert not media_info.described(info)
    assert [track["source"] for track in info["subtitle_tracks"]] == ["external"]
    assert not media_info._PROBE_CACHE

    # FFmpeg's own verdict on the file is not asked for twice, and is passed on
    # without the film's absolute path.
    answers[:] = [f"{film}: Invalid data found when processing input\n".encode()]
    info, problem = probe()
    assert problem == "Invalid data found when processing input" and answers == []


def test_a_failed_probe_says_why(tmp_path: Path, monkeypatch) -> None:
    import pytest

    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg")

    async def cannot_start(*_args, **_kwargs):
        raise OSError("[WinError 1455] The paging file is too small")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", cannot_start)
    with pytest.raises(media_info.ProbeFailed, match="could not be started: .*paging file"):
        asyncio.run(media_info._probe_header(item, config, 1.0))

    async def too_slow(*_args, **_kwargs):
        raise TimeoutError

    monkeypatch.setattr(media_info, "run_ffmpeg", too_slow)
    with pytest.raises(media_info.ProbeFailed, match="did not describe the file within 1 s"):
        asyncio.run(media_info._probe_header(item, config, 1.0))

    monkeypatch.setattr(media_info, "_PROBE_QUEUE_SECONDS", 0.05)

    async def busy() -> None:
        gate = media_info._probe_gate()
        for _ in range(media_info._PROBE_SLOTS):
            await gate.acquire()
        try:
            await media_info._probe_header(item, config, 1.0)
        finally:
            for _ in range(media_info._PROBE_SLOTS):
                gate.release()

    with pytest.raises(media_info.ProbeFailed, match="no probe slot came free within 0.05 s"):
        asyncio.run(busy())
    # The viewer's probe still answers every one of these with "nothing known".
    assert asyncio.run(media_info._probe_stderr(item, StereoConfig(ffmpeg_path=None))) is None


def test_ffmpegs_reason_is_its_last_telling_line_without_addresses_or_paths(tmp_path: Path) -> None:

    film = tmp_path / "Film.mkv"
    stderr = (
        b"[srt @ 000001fbc8720c40] Invalid UTF-8 in decoded subtitles text; maybe missing -sub_charenc option\n"
        b"[sist#0:4/subrip @ 000001fbc8720440] [dec:srt @ 000001fbc68ecd00] "
        b"Decode error rate 0.805492 exceeds maximum 0.666667\n"
        b"[sist#0:4/subrip @ 000001fbc8720440] [dec:srt @ 000001fbc68ecd00] "
        b"Task finished with error: Error number -1145393733 occurred\n"
        b"[sist#0:4/subrip @ 0x55d5c1e0] [dec:srt @ 0x55d5c1f0] "
        b"Terminating thread with error: Error number -1145393733 occurred\n"
        b"Conversion failed!\n"
    )
    assert ffmpeg_reason(stderr) == "Decode error rate 0.805492 exceeds maximum 0.666667"
    assert ffmpeg_reason(f"{film}: Permission denied\n".encode(), film) == "Permission denied"
    assert ffmpeg_reason(b"") == ffmpeg_reason(None) == "FFmpeg said nothing"


def test_a_blu_ray_menu_clip_is_described_with_nothing_in_it(tmp_path: Path, monkeypatch) -> None:
    """One interactive-graphics stream, no picture, no duration: not a film that FFmpeg could not describe."""
    clip = tmp_path / "00005.m2ts"
    clip.write_bytes(b"clip")
    item = item_of(clip)
    header = (
        b"[in#0/mpegts @ 0000026d78b13600] Could not find codec parameters for stream 0 (Unknown: none "
        b"([145][0][0][0] / 0x0091)): unknown codec\n"
        b"Consider increasing the value for the 'analyzeduration' (0) and 'probesize' (5000000) options\n"
        + f"Input #0, mpegts, from '{clip}':\n".encode()
        + b"  Duration: N/A, start: 600.000000, bitrate: N/A\n  Program 1 \n"
        b"  Stream #0:0[0x1400]: Unknown: none ([145][0][0][0] / 0x0091), start 600.000000\n"
        b"At least one output file must be specified\n"
    )

    async def header_read(_item, _config, _deadline):
        return header

    monkeypatch.setattr(media_info, "_probe_header", header_read)
    media_info._PROBE_CACHE.clear()
    info, problem = asyncio.run(
        media_info.probe_media_info_patiently(item, StereoConfig(ffmpeg_path="ffmpeg"), pause_seconds=0)
    )
    assert problem is None
    assert info["subtitle_tracks"] == [] and info["video_codec"] is None and info["duration_seconds"] is None
    # What FFmpeg says after every description is never the reason for anything.
    complaint = b"[in#0 @ 000001] Some real complaint\nAt least one output file must be specified\n"
    assert ffmpeg_process.ffmpeg_reason(complaint) == "Some real complaint"


def test_a_probe_reads_at_normal_io_priority(tmp_path: Path, monkeypatch) -> None:
    """The service inherits low I/O priority from its scheduled task, and so did every probe.

    Behind one ordinary reader of the media disk a description took 4.7–26 s
    instead of 0.2–1.2 s; four films of the full run of 09.11 never got theirs.
    """
    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg")
    lifted: list[int] = []

    class _Started(_CountingProcess):
        def __init__(self) -> None:
            super().__init__()
            self.pid = 4242

    async def spawn(*_args, **_kwargs):
        return _Started()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(ffmpeg_process, "read_at_normal_priority", lambda pid: lifted.append(pid) or True)

    async def both() -> None:
        await media_info._probe_header(item, config, 5.0)
        await compatible_stream._seek_landing(item, config, 10.0)

    asyncio.run(both())
    assert lifted == [4242, 4242]
