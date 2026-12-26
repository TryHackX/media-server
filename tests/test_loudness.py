"""How loud a track is, heard by the real FFmpeg and kept until the file changes."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from media_server import loudness
from media_server.config import AppConfig
from media_server.loudness import measure_loudness


@pytest.fixture
def config(app_config: AppConfig, bridge_db, bridge_library) -> AppConfig:
    program = shutil.which("ffmpeg")
    if program is None:
        pytest.skip("FFmpeg nie jest dostępny w PATH")
    return replace(app_config, database=bridge_db.config, roots={"music": bridge_library.root_path("music")}, stereo=replace(app_config.stereo, ffmpeg_path=program))


def _tone(path: Path, decibels: int, channels: int = 2) -> None:
    """Four seconds of a tone as loud as ReplayGain wants a track, and so many decibels louder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    both = ",pan=stereo|c0=c0|c1=c0" if channels == 2 else ""
    subprocess.run([shutil.which("ffmpeg") or "", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=f=1000:d=4:r=44100,volume={decibels}dB{both}",
                    "-c:a", "pcm_s16le", str(path)], check=True, capture_output=True)


def _gains(bridge_db) -> dict[str, Any]:
    return {row["relative_path"]: None if row["loudness_gain"] is None else round(float(row["loudness_gain"])) for row in bridge_db.rows("SELECT relative_path, loudness_gain FROM media_items")}


def test_every_track_without_a_word_of_its_own_is_measured_once(config: AppConfig, bridge_db, bridge_library, monkeypatch: pytest.MonkeyPatch) -> None:
    music = config.roots["music"]
    _tone(music / "głośny.wav", 12)
    _tone(music / "cichy.wav", -6)
    # One channel is played by two loudspeakers, and is as loud as two.
    _tone(music / "mono.wav", 12, channels=1)
    _tone(music / "opisany.wav", 12)
    (music / "zepsuty.wav").write_bytes(b"to nie jest dzwiek")
    _tone(music / "znikający.wav", 0)
    bridge_library.scan("music", "music")
    bridge_db.tag("opisany.wav", metadata_json='{"audio": {"gain": -7.5}}')
    (music / "znikający.wav").rename(music.parent / "schowany.wav")

    heard: list[str] = []
    listen = loudness._gain
    monkeypatch.setattr(loudness, "_gain", lambda ffmpeg, path: heard.append(path.name) or listen(ffmpeg, path))
    assert measure_loudness(config) == {"measured": 3, "unreadable": 1, "away": 1, "remaining": 1}
    assert _gains(bridge_db) == {"głośny.wav": -12, "cichy.wav": 6, "mono.wav": -12, "opisany.wav": None, "zepsuty.wav": None, "znikający.wav": None}
    assert sorted(heard) == ["cichy.wav", "głośny.wav", "mono.wav", "zepsuty.wav"]

    # The next night there is only the one that was away, and one that has changed since.
    (music.parent / "schowany.wav").rename(music / "znikający.wav")
    _tone(music / "cichy.wav", 6)
    bridge_library.scan("music", "music")
    heard.clear()
    assert measure_loudness(config) == {"measured": 2, "unreadable": 0, "away": 0, "remaining": 0}
    assert sorted(heard) == ["cichy.wav", "znikający.wav"] and _gains(bridge_db)["cichy.wav"] == -6


def test_a_night_takes_its_time_and_starts_with_what_is_played_most(config: AppConfig, bridge_db, bridge_library, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("a.wav", "b.wav", "c.wav"):
        (config.roots["music"]).mkdir(parents=True, exist_ok=True)
        (config.roots["music"] / name).write_bytes(name.encode())
    bridge_library.scan("music", "music")
    bridge_db.insert("media_play_totals", media_item_id=bridge_db.item_id("b.wav"), play_count=9)
    clock = iter(range(0, 1000, 25))
    monkeypatch.setattr(loudness.time, "monotonic", lambda: next(clock))
    heard: list[str] = []
    monkeypatch.setattr(loudness, "_gain", lambda _ffmpeg, path: heard.append(path.name) or -3.0)
    assert measure_loudness(config, minutes=1) == {"measured": 1, "unreadable": 0, "away": 0, "remaining": 2}
    assert heard == ["b.wav"]


def test_without_ffmpeg_nothing_is_measured(config: AppConfig) -> None:
    assert measure_loudness(replace(config, stereo=replace(config.stereo, ffmpeg_path=None)))["reason"] == "brak FFmpeg"
