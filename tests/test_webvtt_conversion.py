"""Subtitles turned into WebVTT: one read of the film, its cache, its ceilings and its code pages."""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from media_tools import item_of

from media_server import ffmpeg_process, webvtt
from media_server.config import PROJECT_ROOT, StereoConfig
from media_server.paths import ResolvedItem
from media_server.webvtt import sanitize_webvtt, shift_webvtt, subtitle_webvtt_command


def test_webvtt_sanitizer_removes_only_the_number_of_the_next_cue() -> None:
    """Any number alone in the last line went, and with it the answer to "Ile masz lat?"."""
    source = (
        b"WEBVTT\n\n"
        b"00:00.000 --> 00:01.000\nIle masz lat?\n12\n\n"
        b"00:01.000 --> 00:02.000\n3\n\n"
        b"cue-id\n00:02.000 --> 00:03.000\nDruga linia\n4\n\n"
        b"00:03.000 --> 00:04.000\nPokoj\n4\n"
    )
    result = sanitize_webvtt(source)
    assert b"Ile masz lat?\n12" in result and b"00:01.000 --> 00:02.000\n3\n" in result
    assert b"Druga linia\n\n" in result and result.endswith(b"Pokoj\n4\n")
    assert result.startswith(b"WEBVTT")


def _subtitles_of(film: Path, cache: Path | None, track: int = 0, **options: Any) -> str:
    config = StereoConfig(ffmpeg_path=shutil.which("ffmpeg"), subtitle_cache_path=cache)
    return asyncio.run(webvtt.extract_subtitle_webvtt(item_of(film), config, track, **options)).decode("utf-8")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16-le", "utf-16-be", "cp1250"])
def test_a_sidecar_keeps_its_letters_whatever_it_was_saved_in(ffmpeg: Callable[..., Path], tmp_path: Path, encoding: str) -> None:
    del ffmpeg
    film, sidecar = tmp_path / "film.mkv", tmp_path / "film.srt"
    film.write_bytes(b"film")
    words = "1\n00:00:01,000 --> 00:00:02,000\nZażółć gęślą jaźń\n\n2\n00:00:03,000 --> 00:00:04,000\nIle masz lat?\n12\n"
    sidecar.write_bytes({"utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}.get(encoding, b"") + words.encode(encoding))
    result = _subtitles_of(film, None, source=sidecar)
    assert "Zażółć gęślą jaźń" in result and "Ile masz lat?\n12" in result


def test_a_full_cache_disk_costs_no_subtitles_and_one_line_in_the_log(
    ffmpeg: Callable[..., Path], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The words were ready, and the viewer got an error because they could not be kept."""
    film = _film_with_subtitles(ffmpeg, tmp_path)
    nowhere = tmp_path / "cache"
    nowhere.write_bytes(b"a file where the folder should be")
    webvtt._SUBTITLE_CACHE.clear()
    with caplog.at_level("WARNING", logger="media_server.stereo"):
        assert "Pierwsza" in _subtitles_of(film, nowhere) and "Druga" in _subtitles_of(film, nowhere, 1)
    assert [record.event for record in caplog.records] == ["subtitle_cache_unwritable"]
    config = StereoConfig(ffmpeg_path=shutil.which("ffmpeg"), subtitle_cache_path=nowhere)
    webvtt._SUBTITLE_CACHE.clear()
    with pytest.raises(OSError):
        asyncio.run(webvtt.extract_film_webvtt(item_of(film), config, [0, 1]))
    assert asyncio.run(webvtt.extract_film_webvtt(item_of(film), config, [0])) == {0: ("failed", "Subtitles could not be kept")}


def _film_with_subtitles(ffmpeg: Callable[..., Path], tmp_path: Path) -> Path:
    for number, word in enumerate(("Pierwsza", "Druga")):
        (tmp_path / f"{number}.srt").write_text(f"1\n00:00:00,500 --> 00:00:01,500\n{word}\n", encoding="utf-8")
    made = ffmpeg("words.mkv", "-i", str(tmp_path / "0.srt"), "-i", str(tmp_path / "1.srt"), "-map", "0:v", "-map", "3:s", "-map", "4:s", "-c:v", "libx264", "-c:s", "srt")
    return Path(shutil.copy(made, tmp_path / "words.mkv"))


def test_a_viewer_does_not_wait_for_words_converted_once_already(ffmpeg: Callable[..., Path], tmp_path: Path) -> None:
    """Reading a large film again takes minutes: the earlier conversion serves until the background pass has made a new one."""
    film, cache = _film_with_subtitles(ffmpeg, tmp_path), tmp_path / "cache"
    config = StereoConfig(ffmpeg_path=shutil.which("ffmpeg"), subtitle_cache_path=cache)
    names = [webvtt.embedded_subtitle_cache_names(item_of(film), track) for track in (0, 1)]
    # One track is converted alone, two in one reading of the film.
    for tracks in ([0], [0, 1]):
        shutil.rmtree(cache, ignore_errors=True)
        for _, earlier in names:
            (cache / earlier[:2]).mkdir(parents=True, exist_ok=True)
            (cache / earlier[:2] / f"{earlier}.vtt").write_bytes(b"WEBVTT\n\n00:00.500 --> 00:01.500\nEarlier\n")
        webvtt._SUBTITLE_CACHE.clear()
        assert "Earlier" in _subtitles_of(film, cache)
        assert asyncio.run(webvtt.extract_film_webvtt(item_of(film), config, tracks)) == {track: ("generated", None) for track in tracks}
        assert {file.stem for file in cache.rglob("*.vtt")} == {names[track][0 if track in tracks else 1] for track in (0, 1)}
        assert "Pierwsza" in _subtitles_of(film, cache)
    webvtt._SUBTITLE_CACHE.clear()
    assert "Druga" in _subtitles_of(film, cache, 1)
    assert asyncio.run(webvtt.extract_film_webvtt(item_of(film), config, [0, 1])) == {0: ("cached", None), 1: ("cached", None)}


def test_webvtt_cache_payload_is_shifted_without_running_ffmpeg_again() -> None:
    source = (
        b"WEBVTT\n\n"
        b"00:00:08.000 --> 00:00:11.000\nToo early\n\n"
        b"cue-two\n00:00:12.500 --> 00:00:15.000 position:50%\nVisible\n"
    )
    result = shift_webvtt(source, 10.0)
    assert b"Too early" in result
    assert b"00:00:00.000 --> 00:00:01.000" in result
    assert b"00:00:02.500 --> 00:00:05.000 position:50%" in result


def test_a_sidecar_conversion_is_cached_under_the_sidecar_not_the_film(tmp_path: Path, monkeypatch) -> None:
    """Written under the key it is read back with, and never on an embedded track's."""

    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    sidecar = tmp_path / "Film.pl.srt"
    sidecar.write_text("1\n00:00:00,000 --> 00:00:01,000\nHej\n", encoding="utf-8")
    cache = tmp_path / "cache"
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=cache)
    item = item_of(film)
    converted = "print('WEBVTT\\n\\n00:00.000 --> 00:01.000\\nHej')"
    monkeypatch.setattr(webvtt, "subtitle_webvtt_command", lambda *_args, **_kwargs: [sys.executable, "-c", converted])

    payload = asyncio.run(webvtt.extract_subtitle_webvtt(item, config, 0, 0.0, None, sidecar))
    assert payload.startswith(b"WEBVTT")
    assert webvtt.subtitle_cache_file(item, config, 0, sidecar).is_file()
    # Track 0 of the film itself is a different subtitle and must stay unwritten.
    assert not webvtt.subtitle_cache_file(item, config, 0).exists()

    # The disk cache now answers on its own: no FFmpeg, nothing in memory.
    webvtt._SUBTITLE_CACHE.clear()
    failing = [sys.executable, "-c", "raise SystemExit(3)"]
    monkeypatch.setattr(webvtt, "subtitle_webvtt_command", lambda *_args, **_kwargs: failing)
    assert asyncio.run(webvtt.extract_subtitle_webvtt(item, config, 0, 0.0, None, sidecar)).startswith(b"WEBVTT")


def test_text_tracks_of_one_film_are_converted_in_one_read(tmp_path: Path, monkeypatch) -> None:
    """1484 text tracks were 3.74 TB of reading, one read of the film per track."""

    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    runs: list[list[str]] = []
    writer = (
        "import sys\n"
        "for target in sys.argv[1:]:\n"
        "    open(target, 'wb').write(b'WEBVTT\\n\\n00:00.000 --> 00:01.000\\nCue ' + target[-5:-4].encode() + b'\\n')\n"
    )

    def command(_item, _config, tracks):
        runs.append([str(target) for _, target in tracks])
        return [sys.executable, "-c", writer, *(str(target) for _, target in tracks)]

    monkeypatch.setattr(webvtt, "film_webvtt_command", command)

    outcome = asyncio.run(webvtt.extract_film_webvtt(item, config, [2, 5, 7], None))

    assert outcome == {2: ("generated", None), 5: ("generated", None), 7: ("generated", None)}
    assert len(runs) == 1, "the film was read more than once"
    assert webvtt.subtitle_cache_file(item, config, 5).read_bytes().endswith(b"Cue 5\n")
    assert not (tmp_path / "cache" / "work").exists() or not any((tmp_path / "cache" / "work").iterdir())
    # Already converted: nothing runs.
    assert asyncio.run(webvtt.extract_film_webvtt(item, config, [2, 5, 7], None)) == {
        2: ("cached", None), 5: ("cached", None), 7: ("cached", None)
    }
    assert len(runs) == 1


def _converting_alone(asked: list[int], refused: int = -1) -> Any:
    """Stands in for the conversion of one track, and keeps something where the real one would."""
    async def one(item: ResolvedItem, config: StereoConfig, track: int, *_args: Any, **_options: Any) -> bytes:
        asked.append(track)
        if track == refused:
            raise ffmpeg_process.StereoTranscodeError("Subtitle conversion failed")
        kept = webvtt.subtitle_cache_file(item, config, track)
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(b"WEBVTT\n")
        return b"WEBVTT\n"

    return one


def test_a_failed_one_read_conversion_falls_back_track_by_track(tmp_path: Path, monkeypatch) -> None:
    """One track nothing can convert must cost only itself."""

    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    monkeypatch.setattr(
        webvtt, "film_webvtt_command", lambda *_args: [sys.executable, "-c", "raise SystemExit(1)"]
    )
    alone: list[int] = []
    monkeypatch.setattr(webvtt, "extract_subtitle_webvtt", _converting_alone(alone, refused=5))

    outcome = asyncio.run(webvtt.extract_film_webvtt(item, config, [2, 5], None))

    assert alone == [2, 5]
    assert outcome == {2: ("generated", None), 5: ("failed", "Subtitle conversion failed")}


def test_text_tracks_of_a_transport_stream_are_still_converted_one_by_one(tmp_path: Path, monkeypatch) -> None:
    """Converted together they would share a zero they do not have alone."""
    film = tmp_path / "00001.m2ts"
    film.write_bytes(b"film")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    alone: list[int] = []

    def never(*_args):
        raise AssertionError("a transport stream went through the one-read conversion")

    monkeypatch.setattr(webvtt, "extract_subtitle_webvtt", _converting_alone(alone))
    monkeypatch.setattr(webvtt, "film_webvtt_command", never)
    assert asyncio.run(webvtt.extract_film_webvtt(item, config, [0, 1], None)) == {
        0: ("generated", None), 1: ("generated", None)
    }
    assert alone == [0, 1]


def test_the_one_read_conversion_writes_what_one_track_alone_would(tmp_path: Path) -> None:
    """Same options per output as the single-track command; only the target differs."""
    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg")
    alone = subtitle_webvtt_command(item, config, 3)
    together = webvtt.film_webvtt_command(item, config, [(3, tmp_path / "3.vtt"), (4, tmp_path / "4.vtt")])
    per_output = alone[alone.index("-map") : alone.index("pipe:1")]
    assert together[together.index("-map") : together.index(str(tmp_path / "3.vtt"))] == per_output


def _real_ffmpeg() -> str | None:


    bundled = sorted(PROJECT_ROOT.joinpath("runtime").glob("ffmpeg-*/bin/ffmpeg*"))
    return str(bundled[-1]) if bundled else shutil.which("ffmpeg")


def test_a_microdvd_sidecar_converts_with_the_real_ffmpeg(tmp_path: Path) -> None:
    """End to end with FFmpeg itself: the fallback rate, the file's own rate winning, a two-line file."""

    ffmpeg = _real_ffmpeg()
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed here")
    film = tmp_path / "Film.avi"
    film.write_bytes(b"film")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path=ffmpeg, subtitle_cache_path=tmp_path / "cache")
    bare = tmp_path / "Film.pl.sub"
    bare.write_bytes(b"{24}{72}Pierwsza|druga linia\r\n{240}{288}{y:i}Kursywa\r\n")
    named = tmp_path / "Film.en.sub"
    named.write_bytes(b"{1}{1}25.000\r\n{25}{75}One\r\n{250}{300}Two\r\n")

    at_film_rate = asyncio.run(webvtt.extract_subtitle_webvtt(item, config, 0, 0.0, None, bare, "24000/1001"))
    at_pal = asyncio.run(webvtt.extract_subtitle_webvtt(item, config, 0, 0.0, None, bare, "25"))
    own_rate = asyncio.run(webvtt.extract_subtitle_webvtt(item, config, 1, 0.0, None, named, "24000/1001"))

    assert at_film_rate.startswith(b"WEBVTT")
    assert b"00:01.001 --> 00:03.003\nPierwsza\ndruga linia" in at_film_rate
    assert b"00:10.010 --> 00:12.012\n<i>Kursywa</i>" in at_film_rate
    assert b"00:00.960 --> 00:02.880" in at_pal
    # The file's own {1}{1}25 line wins over the film's rate, and is not a cue itself.
    assert b"00:01.000 --> 00:03.000\nOne" in own_rate and b"25.000" not in own_rate


def _fake_converter(tmp_path: Path, name: str, cues: list[str], unreadable: int, code: int = 0) -> list[str]:
    """A stand-in FFmpeg: prints ``cues`` as WebVTT, and one "Invalid UTF-8" per unreadable packet."""

    script = tmp_path / f"{name}.py"
    body = "".join(f"00:{index:02d}.000 --> 00:{index:02d}.500\n{cue}\n\n" for index, cue in enumerate(cues))
    script.write_text(
        "import sys\n"
        f"sys.stdout.buffer.write(('WEBVTT\\n\\n' + {body!r}).encode('utf-8'))\n"
        f"sys.stderr.write('[srt @ 000001fbc8720c40] Invalid UTF-8 in decoded subtitles text\\n' * {unreadable})\n"
        + (
            "sys.stderr.write('[sist#0:2/subrip @ 000001fb] [dec:srt @ 000001fc] "
            "Decode error rate 0.75 exceeds maximum 0.666667\\n')\n"
            if code else ""
        )
        + f"raise SystemExit({code})\n",
        encoding="utf-8",
    )
    return [sys.executable, str(script)]


def test_an_embedded_track_that_is_not_utf8_is_read_again_in_cp1250(tmp_path: Path, monkeypatch) -> None:
    """Seven of The Coast Patrol's eight Polish tracks are CP1250 in a track Matroska calls UTF-8.

    FFmpeg gave up on them ("Decode error rate 0.805 exceeds maximum 0.667"), the
    viewer got no subtitles and the background pass seven errors.
    """
    import pytest

    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    read_as_utf8 = _fake_converter(tmp_path, "utf8", ["Pearl Harbor"], unreadable=3, code=69)
    read_as_cp1250 = _fake_converter(tmp_path, "cp1250", ["Pearl Harbor", "Japończycy zbombardowali"], 0)
    asked: list[str | None] = []

    def command(_item, _config, _track, _source, charset, _rate):
        asked.append(charset)
        return read_as_cp1250 if charset == "cp1250" else read_as_utf8

    monkeypatch.setattr(webvtt, "subtitle_webvtt_command", command)
    payload = asyncio.run(webvtt.extract_subtitle_webvtt(item, config, 1))
    assert asked == [None, "cp1250"]
    assert "Japończycy zbombardowali" in payload.decode("utf-8")
    assert "Japończycy zbombardowali" in webvtt.subtitle_cache_file(item, config, 1).read_text(encoding="utf-8")

    # Unreadable in CP1250 as well: the failure says what FFmpeg said.
    monkeypatch.setattr(webvtt, "subtitle_webvtt_command", lambda *_args: read_as_utf8)
    with pytest.raises(ffmpeg_process.StereoTranscodeError, match="Decode error rate 0.75 exceeds maximum"):
        asyncio.run(webvtt.extract_subtitle_webvtt(item, config, 2))

    # Only the subtitle decoders are told; the film's video and audio have no text.
    told = subtitle_webvtt_command(item, config, 1, None, "cp1250")
    assert told[told.index("-sub_charenc:s") + 1] == "cp1250" and told.index("-sub_charenc:s") < told.index("-i")


def test_a_utf8_track_with_one_broken_packet_is_not_read_in_cp1250(tmp_path: Path, monkeypatch) -> None:
    """Read in CP1250, every Polish letter of a UTF-8 track would come out mangled."""
    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    cues = [f"Zażółć gęślą jaźń {index}" for index in range(30)]
    asked: list[str | None] = []

    def command(_item, _config, _track, _source, charset, _rate):
        asked.append(charset)
        return _fake_converter(tmp_path, "scratched", cues, unreadable=1)

    monkeypatch.setattr(webvtt, "subtitle_webvtt_command", command)
    payload = asyncio.run(webvtt.extract_subtitle_webvtt(item, config, 0)).decode("utf-8")
    assert asked == [None]
    assert "Zażółć gęślą jaźń 29" in payload


def test_the_one_read_pass_hands_a_track_in_another_codepage_to_the_one_by_one_pass(
    tmp_path: Path, monkeypatch
) -> None:
    """FFmpeg finishes the pass without the unreadable cues and does not say which track they were in."""

    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    item = item_of(film)
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    writer = (
        "import sys\n"
        "for target in sys.argv[1:]:\n"
        "    open(target, 'wb').write(b'WEBVTT\\n\\n00:00.000 --> 00:01.000\\nCue\\n')\n"
        "sys.stderr.write('[srt @ 000001fbc8720c40] Invalid UTF-8 in decoded subtitles text\\n')\n"
    )
    monkeypatch.setattr(
        webvtt, "film_webvtt_command",
        lambda _item, _config, tracks: [sys.executable, "-c", writer, *(str(target) for _, target in tracks)],
    )
    alone: list[int] = []
    monkeypatch.setattr(webvtt, "extract_subtitle_webvtt", _converting_alone(alone))
    assert asyncio.run(webvtt.extract_film_webvtt(item, config, [2, 5], None)) == {
        2: ("generated", None), 5: ("generated", None)
    }
    assert alone == [2, 5]


def test_a_cp1250_track_inside_matroska_converts_with_the_real_ffmpeg(tmp_path: Path) -> None:
    """End to end: the bytes The Coast Patrol has, in a Matroska file FFmpeg itself wrote."""


    ffmpeg = _real_ffmpeg()
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed here")
    config = StereoConfig(ffmpeg_path=ffmpeg, subtitle_cache_path=tmp_path / "cache")
    polish = ["Japończycy zbombardowali", "Nie znamy szczegółów ataku.", "Żółć gęślą jaźń"]
    plain = ["Pearl Harbor", "Roosevelt", "Hawaje"]

    def film(name: str, encoding: str, cues: list[str]) -> ResolvedItem:
        srt = tmp_path / f"{name}.srt"
        srt.write_bytes("".join(
            f"{index + 1}\r\n00:00:{index:02d},000 --> 00:00:{index:02d},500\r\n{cue}\r\n\r\n"
            for index, cue in enumerate(cues)
        ).encode(encoding))
        target = tmp_path / f"{name}.mkv"
        subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(srt),
             "-c:s", "copy", "-f", "matroska", str(target)],
            check=True, capture_output=True,
        )
        return item_of(target)

    def converted(item: ResolvedItem) -> str:
        return asyncio.run(webvtt.extract_subtitle_webvtt(item, config, 0)).decode("utf-8")

    # Every cue unreadable as UTF-8: FFmpeg gave up on the track.
    assert all(cue in converted(film("all", "cp1250", polish)) for cue in polish)
    # Half of them: FFmpeg converted the track without those and said nothing.
    assert all(cue in converted(film("half", "cp1250", polish + plain)) for cue in polish + plain)
    # A UTF-8 track comes out as it always did.
    assert all(cue in converted(film("utf8", "utf-8", polish + plain)) for cue in polish + plain)


def test_a_conversion_leaves_no_lock_behind(tmp_path: Path, monkeypatch) -> None:

    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    item = item_of(film)
    started = tmp_path / "started.txt"
    converted = (
        "import time; open(%r, 'a').write('x'); time.sleep(0.2); "
        "print('WEBVTT\\n\\n00:00.000 --> 00:01.000\\nHej')" % str(started)
    )
    monkeypatch.setattr(webvtt, "subtitle_webvtt_command", lambda *_args, **_kwargs: [sys.executable, "-c", converted])
    webvtt._SUBTITLE_CACHE.clear()
    webvtt._SUBTITLE_LOCKS.clear()

    async def three_viewers() -> list[bytes]:
        return await asyncio.gather(*(webvtt.extract_subtitle_webvtt(item, config, 0) for _ in range(3)))

    answers = asyncio.run(three_viewers())
    assert all(answer.startswith(b"WEBVTT") for answer in answers)
    # Converted once for the three of them, and nothing is left holding the key.
    assert started.read_text() == "x"
    assert webvtt._SUBTITLE_LOCKS == {}

    failing = [sys.executable, "-c", "raise SystemExit(3)"]
    monkeypatch.setattr(webvtt, "subtitle_webvtt_command", lambda *_args, **_kwargs: failing)
    with pytest.raises(ffmpeg_process.StereoTranscodeError):
        asyncio.run(webvtt.extract_subtitle_webvtt(item, config, 1))
    assert webvtt._SUBTITLE_LOCKS == {}


def test_a_track_that_never_ends_is_stopped_at_the_ceiling(tmp_path: Path, monkeypatch) -> None:

    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    endless = (
        "import sys\n"
        "sys.stdout.write('WEBVTT\\n\\n')\n"
        "while True:\n"
        "    sys.stdout.write('00:00.000 --> 00:01.000\\nagain\\n\\n' * 1000)\n"
        "    sys.stdout.flush()\n"
    )
    monkeypatch.setattr(webvtt, "subtitle_webvtt_command", lambda *_args, **_kwargs: [sys.executable, "-c", endless])
    monkeypatch.setattr(webvtt, "_WEBVTT_MAX_BYTES", 256 * 1024)
    webvtt._SUBTITLE_CACHE.clear()

    began = time.monotonic()
    with pytest.raises(ffmpeg_process.StereoTranscodeError, match="implausibly large"):
        asyncio.run(webvtt.extract_subtitle_webvtt(item_of(film), config, 0))
    assert time.monotonic() - began < 30
    assert webvtt._SUBTITLE_LOCKS == {} and not list((tmp_path / "cache").rglob("*.vtt"))


def test_a_converted_file_past_the_ceiling_is_not_read(tmp_path: Path) -> None:
    small = tmp_path / "small.vtt"
    small.write_bytes(b"WEBVTT\n")
    large = tmp_path / "large.vtt"
    large.write_bytes(b"WEBVTT\n" + b"x" * 100)
    assert webvtt._read_bounded(small, 64) == b"WEBVTT\n"
    assert webvtt._read_bounded(large, 64) == b""
    assert webvtt._read_bounded(tmp_path / "missing.vtt", 64) == b""
    # The name pruning computes for an embedded track is the name the conversion is kept under.
    film = tmp_path / "Film.mkv"
    film.write_bytes(b"film")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    item = item_of(film)
    for track in (0, 7, webvtt.MAX_SUBTITLE_TRACKS - 1):
        assert webvtt.subtitle_cache_file(item, config, track).stem == webvtt.embedded_subtitle_cache_names(item, track)[0]
