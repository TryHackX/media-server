"""Music no browser plays, turned into what every browser does: on real files, through the service."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from media_server import audio
from media_server.app import create_app
from media_server.config import AppConfig, StereoConfig
from media_server.paths import ResolvedItem, resolve_item
from media_server.security import GrantItem, seal_grant


@pytest.fixture
def config(app_config: AppConfig, tmp_path: Path) -> AppConfig:
    return replace(app_config, stereo=StereoConfig(ffmpeg_path=shutil.which("ffmpeg"), audio_cache_path=tmp_path / "audio"))


@pytest.fixture
def track(config: AppConfig) -> Callable[..., str]:
    """Puts a small real recording in the library; the options are FFmpeg's own."""
    program = config.stereo.ffmpeg_path
    if program is None:
        pytest.skip("FFmpeg nie jest dostępny w PATH")

    def make(name: str, *options: str) -> str:
        subprocess.run([program, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=3:r=48000", *options, str(config.roots["music"] / name)], check=True)
        return name

    return make


def _address(config: AppConfig, name: str, purpose: str = "play", route: str = "audio") -> str:
    token = seal_grant(
        key=config.security.transfer_key, kind="file", items=[GrantItem(root="music", path=name)], download_name=name,
        disposition="attachment" if purpose == "download" else "inline", ttl_seconds=300, purpose=purpose)
    return f"/v1/{route}/{token}"


def _sound(content: bytes, tmp_path: Path) -> dict[str, object]:
    file = tmp_path / "answer.m4a"
    file.write_bytes(content)
    probe = subprocess.run([str(shutil.which("ffprobe")), "-v", "error", "-show_streams", "-of", "json", str(file)], check=True, capture_output=True, text=True)
    [stream] = json.loads(probe.stdout)["streams"]
    return stream


@pytest.mark.parametrize(("name", "options"), [
    ("a.wma", ()), ("a.aiff", ()), ("a.wv", ()), ("a.m4a", ("-c:a", "alac")), ("wide.wv", ("-ar", "192000", "-af", "aformat=channel_layouts=5.1(side)")),
])
def test_a_track_no_browser_plays_comes_in_one_they_all_do(
    config: AppConfig, track: Callable[..., str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, options: tuple[str, ...]
) -> None:
    """The album stood on the list with its cover, and played as silence."""
    track(name, *options)
    with TestClient(create_app(config)) as client:
        answer = client.get(_address(config, name))
        assert (answer.status_code, answer.headers["content-type"], answer.headers["accept-ranges"]) == (200, "audio/mp4", "bytes")
        sound = _sound(answer.content, tmp_path)
        assert (sound["codec_name"], sound["sample_rate"]) == ("aac", "48000") and int(str(sound["channels"])) <= 2
        assert 2.9 < float(str(sound["duration"])) < 3.2

        async def never(*_: object) -> None:
            raise AssertionError("it was made already")

        monkeypatch.setattr(audio, "_encode", never)
        part = client.get(_address(config, name), headers={"Range": "bytes=100-199"})
        assert (part.status_code, part.content) == (206, answer.content[100:200])
        # A download is the file itself.
        original = client.get(_address(config, name, "download", "files"))
        assert original.content == (config.roots["music"] / name).read_bytes()
        assert client.get(_address(config, name, "download")).status_code == 403


def test_what_cannot_be_turned_is_said_and_leaves_nothing_behind(
    config: AppConfig, track: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (config.roots["music"] / "broken.wma").write_bytes(b"not a sound")
    track("film.mkv")
    track("good.wma")
    folder = Path(str(config.stereo.audio_cache_path))
    with TestClient(create_app(config)) as client:
        assert [client.get(_address(config, name)).status_code for name in ("broken.wma", "film.mkv")] == [415, 415]
        assert list(folder.iterdir()) == []

        async def half(_ffmpeg: str, _source: Path, target: Path) -> None:
            target.write_bytes(b"half of it")
            raise audio.AudioError("the encoding took too long")

        with monkeypatch.context() as patch:
            patch.setattr(audio, "_encode", half)
            assert client.get(_address(config, "good.wma")).status_code == 415
        assert list(folder.iterdir()) == []
        shutil.rmtree(folder)
        folder.write_bytes(b"a file where the folder should be")
        assert client.get(_address(config, "good.wma")).status_code == 415
    with TestClient(create_app(replace(config, stereo=replace(config.stereo, ffmpeg_path=None)))) as client:
        assert client.get(_address(config, "good.wma")).status_code == 415


def test_tracks_are_turned_one_at_a_time_and_each_once(config: AppConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    busy = most = 0
    made: list[str] = []

    async def encode(_ffmpeg: str, source: Path, target: Path) -> None:
        nonlocal busy, most
        busy += 1
        most = max(most, busy)
        await asyncio.sleep(0.01)
        target.write_bytes(b"sound")
        made.append(source.name)
        busy -= 1

    monkeypatch.setattr(audio, "_encode", encode)
    for name in ("a.wma", "b.wma"):
        (config.roots["music"] / name).write_bytes(name.encode())
    items = [resolve_item(GrantItem(root="music", path=name), config.roots) for name in ("a.wma", "b.wma", "a.wma")]

    async def all_at_once() -> list[ResolvedItem]:
        turn = asyncio.Semaphore(1)
        return await asyncio.gather(*(audio.playable_audio(item, replace(config, stereo=replace(config.stereo, ffmpeg_path="ffmpeg")), turn) for item in items))

    first, second, again = asyncio.run(all_at_once())
    assert most == 1 and sorted(made) == ["a.wma", "b.wma"] and first.path == again.path != second.path


def test_what_was_listened_to_longest_ago_makes_room(tmp_path: Path) -> None:
    now = time.time()
    for name, days in (("old", 9), ("older", 20), ("new", 0)):
        (tmp_path / f"{name}.m4a").write_bytes(b"x" * 100)
        os.utime(tmp_path / f"{name}.m4a", (now - days * 86400,) * 2)
    (tmp_path / "half.m4a.tmp").write_bytes(b"x" * 100)
    audio._make_room(tmp_path, 250, "new.m4a")
    assert sorted(path.name for path in tmp_path.iterdir()) == ["half.m4a.tmp", "new.m4a", "old.m4a"]
    kept = audio._kept(tmp_path, "old.m4a")
    assert kept is not None and time.time() - kept.mtime_ns / 1e9 < 60, "listened to again, it is no longer the oldest"
    audio._make_room(tmp_path, 1, "new.m4a")
    assert sorted(path.name for path in tmp_path.iterdir()) == ["half.m4a.tmp", "new.m4a"], "the one being listened to stays"


def test_the_panel_says_how_much_room_there_is(bridge_db, bridge_http, app_config: AppConfig) -> None:
    assert audio._room(bridge_db.config) == 10 * 1024**3
    bridge_db.user("boss", role="admin")
    boss = bridge_http.client()
    assert boss.sign_in("boss").status == 200
    assert boss.post("admin_settings", {"audio_cache_gb": -1}).status == 422
    assert boss.post("admin_settings", {"audio_cache_gb": 0}).json["settings"]["audio_cache_gb"] == 0
    assert audio._room(bridge_db.config) == 0
    config = replace(app_config, database=bridge_db.config, stereo=StereoConfig(ffmpeg_path="ffmpeg", audio_cache_path=app_config.roots["music"]))
    (config.roots["music"] / "a.wma").write_bytes(b"sound")
    with pytest.raises(audio.AudioError, match="switched off"):
        asyncio.run(audio.playable_audio(resolve_item(GrantItem(root="music", path="a.wma"), config.roots), config, asyncio.Semaphore(1)))
