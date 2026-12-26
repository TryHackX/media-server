"""The queue that reads tags and film facts, on real files and a real database."""
from __future__ import annotations

import shutil
import subprocess
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from media_server import metadata_worker
from media_server.metadata_worker import RETRY_AFTER_SECONDS, _MetadataReader, _read_audio, run_metadata_worker

WORDS = {"title": "Żółta łódź", "artist": "Zespół Próbny", "album": "Ósma płyta"}


def _tone(path: Path, **words: str) -> Path:
    """A second of sound with ID3 words inside, made without FFmpeg."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(path.name.encode().ljust(16000, b"\0"))
    _tag(path, **words)
    return path


def _tag(path: Path, **words: str) -> None:
    from mutagen import id3
    from mutagen.wave import WAVE

    track = WAVE(path)
    if track.tags is None:
        track.add_tags()
    track.tags.clear()
    for frame, word in words.items():
        track.tags.add(getattr(id3, frame)(encoding=3, text=[word]))
    track.save()


def _run(bridge_db, bridge_library, **options: Any) -> dict[str, Any]:
    roots = {root: bridge_library.root_path(root) for root in ("music", "movies")}
    return run_metadata_worker(**{"database": bridge_db.config, "roots": roots, "limit": 100, "timeout_seconds": 15.0, "ffprobe_path": None} | options)


def _items(bridge_db) -> dict[str, dict[str, Any]]:
    return {str(row["relative_path"]): row for row in bridge_db.rows("SELECT * FROM media_items")}


def _job(bridge_db, path: str) -> dict[str, Any]:
    [row] = bridge_db.rows(
        "SELECT bj.*, TIMESTAMPDIFF(SECOND, CURRENT_TIMESTAMP(6), bj.available_at) AS wait FROM background_jobs bj"
        " INNER JOIN media_items mi ON mi.id = JSON_EXTRACT(bj.payload_json, '$.media_item_id') WHERE mi.relative_path = %s", (path,))
    return row


@pytest.fixture(scope="module")
def ffmpeg(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., Path]:
    program = shutil.which("ffmpeg")
    if program is None:
        pytest.skip("FFmpeg nie jest dostępny w PATH")
    folder = tmp_path_factory.mktemp("sounds")

    def make(name: str, *options: str) -> Path:
        words = [part for key, value in (WORDS | {"date": "1999-05-07", "genre": "Rock"}).items() for part in ("-metadata", f"{key}={value}")]
        subprocess.run([program, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=2:r=48000", *options, *words, str(folder / name)], check=True, capture_output=True)
        return folder / name

    return make


@pytest.mark.parametrize(("name", "options"), [
    ("a.mp3", ()), ("a.flac", ()), ("a.m4a", ()), ("a.m4b", ("-f", "ipod")), ("a.ogg", ("-c:a", "libvorbis")), ("a.oga", ("-c:a", "flac")), ("a.opus", ()),
    ("a.wv", ()), ("a.wma", ()), ("a.wav", ()), ("a.aac", ("-write_id3v2", "1")), ("a.mka", ("-c:a", "flac")), ("alac.m4a", ("-c:a", "alac")),
    ("a.aiff", ("-write_id3v2", "1")), ("a.aif", ("-write_id3v2", "1", "-f", "aiff")),
])
def test_every_kind_of_track_gives_its_words(ffmpeg: Callable[..., Path], name: str, options: tuple[str, ...]) -> None:
    """WMA came without an artist, WAV and AIFF without a word, and MKA was said to be damaged."""
    probe = shutil.which("ffprobe")
    with _MetadataReader(30) as reader:
        outcome, value = _read_audio(reader, ffmpeg(name, *options), Path(probe) if probe else None, 30)
    assert outcome == "ok", value
    assert {key: value[key] for key in WORDS} == WORDS
    assert 1900 <= value["duration_ms"] <= 2200 and value["technical"].get("sample_rate", 48000) == 48000
    assert (value["technical"]["year"], value["technical"]["genre"]) == ("1999", "Rock")
    if name.endswith(".m4a"):
        assert value["columns"]["audio_codec"] == ("alac" if name == "alac.m4a" else "aac")


def test_the_words_of_other_taggers_are_known_too(ffmpeg: Callable[..., Path], tmp_path: Path) -> None:
    """Names as Windows Media Player and ID3 inside a WAV write them, without ffprobe's help."""
    from mutagen.asf import ASF

    track = ASF(ffmpeg("plain.wma", "-map_metadata", "-1"))
    track.tags.clear()
    track.update({"Title": WORDS["title"], "Author": [WORDS["artist"], "Drugi"], "WM/AlbumTitle": WORDS["album"], "WM/Year": "1987", "WM/Genre": "Jazz"})
    track.save()
    files = [Path(track.filename), _tone(tmp_path / "a.wav", TIT2=WORDS["title"], TPE1=WORDS["artist"], TALB=WORDS["album"], TDRC="1987-02-03", TCON="Jazz")]
    with _MetadataReader(30) as reader:
        for file in files:
            outcome, value = _read_audio(reader, file, None, 30)
            assert outcome == "ok" and {key: value[key] for key in WORDS} == WORDS, file.name
            assert (value["technical"]["year"], value["technical"]["genre"]) == ("1987", "Jazz")


@pytest.mark.parametrize(("name", "options", "gain"), [
    ("gain.mp3", ("-metadata", "REPLAYGAIN_TRACK_GAIN=-7.30 dB"), -7.3), ("gain.flac", ("-metadata", "replaygain_track_gain=+2.5 dB"), 2.5),
    ("gain.opus", ("-metadata", "R128_TRACK_GAIN=-1152"), 0.5), ("wrong.flac", ("-metadata", "replaygain_track_gain=loud"), None),
])
def test_how_loud_a_track_asks_to_be_played(ffmpeg: Callable[..., Path], name: str, options: tuple[str, ...], gain: float | None) -> None:
    with _MetadataReader(30) as reader:
        assert reader.read(ffmpeg(name, *options))[1]["technical"].get("gain") == gain


def test_one_file_the_database_refuses_fails_alone(bridge_db, bridge_library, monkeypatch: pytest.MonkeyPatch) -> None:
    """The run ended at such a file, every night at the same one, and what stood behind it was never read."""
    for number in range(1, 6):
        _tone(bridge_library.root_path("music") / f"{number}.wav", TIT2="t" * 600 if number == 4 else f"Track {number}")
    bridge_library.scan("music", "music", metadata_enabled=True)
    read = _MetadataReader.read

    def huge(self: _MetadataReader, path: Path) -> Any:
        outcome, value = read(self, path)
        if path.name == "2.wav":
            value["duration_ms"] = 2**70
        if path.name == "3.wav":
            raise OverflowError("cannot convert float infinity to integer")
        return outcome, value

    monkeypatch.setattr(_MetadataReader, "read", huge)
    report = _run(bridge_db, bridge_library)
    assert (report["completed"], report["failed"]) == (3, 2)
    items = _items(bridge_db)
    assert [items[f"{number}.wav"]["title"] for number in (1, 4, 5)] == ["Track 1", "t" * 512, "Track 5"]
    assert "duration_ms" in _job(bridge_db, "2.wav")["last_error"] and "infinity" in _job(bridge_db, "3.wav")["last_error"]


def test_a_file_that_could_not_be_read_is_tried_again_later_and_later(bridge_db, bridge_library) -> None:
    """Three films read while FFmpeg was missing stayed without a size until somebody found the button."""
    file = bridge_library.root_path("music") / "a.wav"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"not a sound")
    bridge_library.scan("music", "music", metadata_enabled=True)
    for attempt, seconds in enumerate((*RETRY_AFTER_SECONDS, RETRY_AFTER_SECONDS[-1]), start=1):
        assert _run(bridge_db, bridge_library)["failed"] == 1
        job = _job(bridge_db, "a.wav")
        assert (job["status"], job["attempts"]) == ("failed", attempt) and seconds - 60 <= job["wait"] <= seconds
        assert _run(bridge_db, bridge_library)["claimed"] == 0, "its time has not come"
        bridge_db.execute("UPDATE background_jobs SET available_at = '2020-01-01'")
    assert _run(bridge_db, bridge_library)["claimed"] == 0, "after five times only the panel asks again"

    # Put right in the meantime, it needs nobody.
    bridge_db.execute("UPDATE background_jobs SET attempts = 2")
    _tone(file, TIT2="Mended")
    report = _run(bridge_db, bridge_library)
    assert (report["retried"], report["completed"]) == (1, 1) and _items(bridge_db)["a.wav"]["title"] == "Mended"


def test_a_file_that_ends_every_run_is_put_aside(bridge_db, bridge_library) -> None:
    for name in ("a.wav", "b.wav"):
        _tone(bridge_library.root_path("music") / name, TIT2=name)
    bridge_library.scan("music", "music", metadata_enabled=True)

    def left_running(attempts: int) -> None:
        bridge_db.execute(
            "UPDATE background_jobs SET status = 'running', attempts = %s, leased_until = '2020-01-01', available_at = '2020-01-01' WHERE id = %s",
            (attempts, _job(bridge_db, "a.wav")["id"]))

    left_running(3)
    assert _run(bridge_db, bridge_library)["completed"] == 1
    assert _job(bridge_db, "a.wav")["status"] == "failed" and _job(bridge_db, "b.wav")["status"] == "done"
    left_running(1)
    assert _run(bridge_db, bridge_library)["completed"] == 1 and _job(bridge_db, "a.wav")["status"] == "done"


def test_films_wait_for_an_ffprobe_and_music_does_not_wait_for_them(bridge_db, bridge_library, ffmpeg: Callable[..., Path]) -> None:
    movies = bridge_library.root_path("movies")
    movies.mkdir(parents=True)
    shutil.copy(ffmpeg("film.mkv", "-f", "lavfi", "-i", "testsrc2=s=128x72:d=1", "-map", "1:v", "-map", "0:a", "-c:v", "libx264"), movies / "film.mkv")
    bridge_library.scan("movies", "movies", metadata_enabled=True)
    _tone(bridge_library.root_path("music") / "a.wav", TIT2="A")
    bridge_library.scan("music", "music", metadata_enabled=True)

    report = _run(bridge_db, bridge_library)
    assert (report["completed"], report["failed"], report["films_without_ffprobe"]) == (1, 0, 1)
    assert (_job(bridge_db, "film.mkv")["status"], _job(bridge_db, "film.mkv")["attempts"]) == ("queued", 0)
    report = _run(bridge_db, bridge_library, ffprobe_path=Path(str(shutil.which("ffprobe"))))
    assert (report["completed"], report["films_without_ffprobe"]) == (1, 0) and _items(bridge_db)["film.mkv"]["video_height"] == 72


def test_a_tag_taken_out_of_a_file_goes_from_the_catalogue(bridge_db, bridge_library) -> None:
    file = _tone(bridge_library.root_path("music") / "Album" / "07 - Song.wav", TIT2="Song", TPE1="Band", TALB="Album", TDRC="1999")

    def read() -> dict[str, Any]:
        bridge_library.scan("music", "music", metadata_enabled=True)
        assert _run(bridge_db, bridge_library)["completed"] == 1
        return {key: _items(bridge_db)["Album/07 - Song.wav"][key] for key in ("title", "artist", "album", "release_year", "release_year_source")}

    assert read() == {"title": "Song", "artist": "Band", "album": "Album", "release_year": 1999, "release_year_source": "tag"}
    _tag(file, TPE1="Other band")
    assert read() == {"title": "07 - Song", "artist": "Other band", "album": None, "release_year": None, "release_year_source": None}

    # What did not come from the file is not the file's to take away.
    bridge_db.execute("UPDATE media_items SET album = 'From the old portal', release_year = 1970, release_year_source = 'manual'")
    _tag(file)
    assert read() == {"title": "07 - Song", "artist": None, "album": "From the old portal", "release_year": 1970, "release_year_source": "manual"}


def test_a_film_keeps_its_title_when_it_is_read_again(bridge_db, bridge_library, monkeypatch: pytest.MonkeyPatch) -> None:
    bridge_library.scan("movies", "movies", ["Alien (1979).mkv"], metadata_enabled=True)
    bridge_db.execute("UPDATE media_items SET title = 'Obcy', artist = 'Ridley Scott'")
    facts = {"section": "video", "title": None, "artist": None, "album": None, "duration_ms": 1000, "technical": {"schema": 3}, "columns": {}}
    monkeypatch.setattr(metadata_worker, "_probe_video", lambda *_: facts)
    assert _run(bridge_db, bridge_library, ffprobe_path=Path("ffprobe"))["completed"] == 1
    item = _items(bridge_db)["Alien (1979).mkv"]
    assert (item["title"], item["artist"], item["duration_ms"]) == ("Obcy", "Ridley Scott", 1000)


def test_failures_of_files_that_are_gone_leave_the_list(bridge_db, bridge_library) -> None:
    bridge_library.scan("music", "music", ["a.mp3", "b.mp3"], metadata_enabled=True)
    assert _run(bridge_db, bridge_library)["failed"] == 2
    (bridge_library.root_path("music") / "a.mp3").unlink()
    bridge_library.scan("music", "music", metadata_enabled=True)
    assert _run(bridge_db, bridge_library)["pruned"] == 1
    assert [row["status"] for row in bridge_db.rows("SELECT status FROM background_jobs")] == ["failed"]


def test_a_run_ends_with_its_time_and_the_next_one_goes_on(bridge_db, bridge_library) -> None:
    for number in range(3):
        _tone(bridge_library.root_path("music") / f"{number}.wav", TIT2=str(number))
    bridge_library.scan("music", "music", metadata_enabled=True)
    assert _run(bridge_db, bridge_library, minutes=0)["claimed"] == 0
    report = _run(bridge_db, bridge_library, minutes=60)
    assert (report["status"], report["completed"]) == ("completed", 3)


def test_the_next_file_is_found_without_reading_everything_read_before(bridge_db, bridge_library) -> None:
    """After forty thousand finished readings each file cost a tenth of a second to find, and old failures half a minute to clear."""
    bridge_library.scan("music", "music", [f"{number}.mp3" for number in range(40)])
    ids = [int(row["id"]) for row in bridge_db.rows("SELECT id FROM media_items ORDER BY id")]
    old = "2020-01-01 00:00:00"
    done = [("metadata", f"metadata:{item}:{number}:a1", '{"media_item_id":%d}' % item, "done", old) for item in ids for number in range(100)]
    failed = [("metadata", f"metadata:{item}:x:a1", '{"media_item_id":%d}' % item, "failed", old) for item in ids]
    queued = [("metadata", f"metadata:{item}:{number}:a2", '{"media_item_id":%d}' % item, "queued", old) for item in ids for number in range(50)]
    with bridge_db.connection.cursor() as cursor:
        cursor.executemany("INSERT INTO background_jobs (job_type, job_key, payload_json, status, updated_at) VALUES (%s, %s, %s, %s, %s)", done + failed + queued)
        cursor.execute("UPDATE background_jobs SET updated_at = CURRENT_TIMESTAMP(6) WHERE status = 'done'")
        bridge_db.connection.commit()
        cursor.execute("ANALYZE TABLE background_jobs")
        cursor.fetchall()

        def rows_read(work: Callable[[], Any]) -> int:
            def total() -> int:
                cursor.execute("SHOW SESSION STATUS LIKE 'Handler_read%'")
                return sum(int(row["Value"]) for row in cursor.fetchall())

            before = total()
            work()
            return total() - before

        assert rows_read(lambda: metadata_worker._claim_job(bridge_db.connection, 60, films=True)) < 200
        assert rows_read(lambda: metadata_worker._drop_settled_failures(cursor)) < 3 * len(done)
