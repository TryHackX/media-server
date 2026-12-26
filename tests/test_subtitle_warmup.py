"""The background pass over the subtitles: what it does again, what it records and what it does not wait for."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from media_tools import item_of
from picture_harness import _cue, _FakeFFmpeg, _media, _pgs

from media_server import subtitle_jobs, subtitle_pictures
from media_server.config import StereoConfig
from media_server.subtitle_pictures import (
    TrackRender,
    extracted_frames_command,
    render_film_pictures,
    render_subtitle_pictures,
)


def test_a_walk_record_from_before_this_render_version_is_walked_again(tmp_path: Path) -> None:
    """A "done" written before pictures were rendered must not hide them forever."""
    from types import SimpleNamespace

    from media_server import subtitle_jobs

    config = SimpleNamespace(stereo=SimpleNamespace(subtitle_cache_path=tmp_path))
    (tmp_path / "warm-state.json").write_text(
        json.dumps({"version": 1, "done": {"movies/Film.mkv": "10:20"}}), encoding="utf-8"
    )
    assert subtitle_jobs._load_state(config) == {}

    subtitle_jobs._save_state(config, {"movies/Film.mkv": "10:20"})
    assert subtitle_jobs._load_state(config) == {"movies/Film.mkv": "10:20"}
    # The record names the render it was made for, so the next bump re-walks too.
    saved = json.loads((tmp_path / "warm-state.json").read_text(encoding="utf-8"))
    assert subtitle_jobs._PICTURE_RENDER_VERSION in saved["version"]


def test_a_viewer_waits_for_the_render_the_background_pass_is_already_doing(tmp_path: Path, monkeypatch) -> None:
    item = _media(tmp_path, "Film.mkv")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")

    async def scenario() -> tuple[dict, int]:
        fake = _FakeFFmpeg({0: _cue("AAAAAAAA"), 1: _cue("BBBBBBBB")}, gate=asyncio.Event())
        monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)
        background = asyncio.create_task(
            render_film_pictures(item, config, _pgs(0, 1), (1920, 1080), background=True)
        )
        await fake.started.wait()
        viewer = asyncio.create_task(
            render_subtitle_pictures(item, config, 0, (1920, 1080), asyncio.Semaphore(1), _pgs(0)[0])
        )
        await asyncio.sleep(0.05)
        assert not viewer.done()
        fake.gate.set()
        manifest = await viewer
        await background
        return manifest, len(fake.calls)

    manifest, runs = asyncio.run(scenario())
    assert manifest["cues"] == [{"start": 1.0, "end": 3.0, "frame": "000002"}]
    assert runs == 3, "the viewer started an FFmpeg of its own"


def test_the_background_pass_draws_the_same_pixels_on_less_cpu(tmp_path: Path, monkeypatch) -> None:
    """One scaler thread and no PNG row prediction: the same pixels for a fraction of the CPU."""
    item = _media(tmp_path, "Film.mkv")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path / "cache")
    for build in (
        lambda **kw: extracted_frames_command(config, tmp_path / "4.sup", tmp_path / "out", (3840, 2160), **kw),
        lambda **kw: subtitle_pictures.subtitle_frames_command(item, config, 4, tmp_path / "out", (3840, 2160), **kw),
    ):
        background, viewer = build(background=True), build()
        assert "force_original_aspect_ratio=increase:threads=1," in background[background.index("-filter_complex") + 1]
        assert "threads" not in viewer[viewer.index("-filter_complex") + 1]
        for command in (background, viewer):
            # Lossless whatever the setting: only the bytes change, never a pixel.
            assert command[command.index("-pred") + 1] == "none" and command.index("-pred") < command.index("image2")

    # The background pass hands its flag down to every drawing it starts.
    fake = _FakeFFmpeg({0: _cue("AAAAAAAA"), 1: _cue("BBBBBBBB")})
    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", fake)
    asyncio.run(render_film_pictures(item, config, _pgs(0, 1), (1920, 1080), background=True))
    drawn = [command for what, command in fake.calls if what == "Subtitle rendering"]
    assert len(drawn) == 2 and all(":threads=1," in command[command.index("-filter_complex") + 1] for command in drawn)


def _warm_config(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(stereo=SimpleNamespace(subtitle_cache_path=tmp_path))


def test_one_track_that_renders_nothing_does_not_end_the_film(tmp_path: Path, monkeypatch) -> None:
    films = {name: _media(tmp_path, name) for name in ("A.mkv", "B.mkv", "C.mkv")}
    infos = {
        "A.mkv": {"duration_seconds": 10.0, "video_codec": "h264", "subtitle_tracks": [
            {"index": 0, "image": True}, {"index": 1, "image": True}, {"index": 2, "supported": True}]},
        "B.mkv": {"duration_seconds": 10.0, "video_codec": "h264", "subtitle_tracks": [{"index": 0, "image": True}]},
        # The probe failed: nothing embedded is known, so nothing may be called done.
        "C.mkv": {"duration_seconds": None, "video_codec": None, "subtitle_tracks": []},
    }
    problems = {"C.mkv": "FFmpeg did not describe the file within 60 s"}
    rendered: list[tuple[str, int]] = []
    saved: list[dict] = []

    async def render(item, _config, tracks, _size, **_kwargs):
        results = {}
        for track in tracks:
            index = int(track["index"])
            if (item.path.name, index) == ("A.mkv", 0):
                results[index] = TrackRender("empty", error="Subtitle track produced no pictures to show")
            elif item.path.name == "B.mkv":
                results[index] = TrackRender("failed", error="Subtitle rendering failed")
            else:
                rendered.append((item.path.name, index))
                results[index] = TrackRender("rendered", {"cues": []})
        return results

    async def probe(item, _config):
        return infos[item.path.name], problems.get(item.path.name)

    async def text(_item, _config, tracks, _semaphore, **_kwargs):
        return {track: ("generated", None) for track in tracks}

    monkeypatch.setattr(subtitle_jobs, "_catalog_videos", lambda *_args: [("movies", name) for name in films])
    monkeypatch.setattr(subtitle_jobs, "_resolved", lambda _config, _root, name: films[name])
    monkeypatch.setattr(subtitle_jobs, "_load_state", lambda _config: {})
    monkeypatch.setattr(subtitle_jobs, "_save_state", lambda _config, done: saved.append(dict(done)))
    monkeypatch.setattr(subtitle_jobs, "probe_media_info_patiently", probe)
    monkeypatch.setattr(subtitle_jobs, "render_film_pictures", render)
    monkeypatch.setattr(subtitle_jobs, "extract_film_webvtt", text)

    status: dict = {}
    asyncio.run(subtitle_jobs.warm_subtitle_cache(
        _warm_config(tmp_path), status, asyncio.Semaphore(1), root_slug=None, item_ids=[], refresh=False
    ))

    assert rendered == [("A.mkv", 1)], "the track after the empty one was never rendered"
    assert status["empty_tracks"] == 1 and status["picture_tracks"] == 1
    # B's track, and C's probe.
    assert status["errors"] == 2
    assert sorted((failure["path"], failure["state"]) for failure in status["recent_failures"]) == [
        ("movies/B.mkv", "failed"), ("movies/C.mkv", "probe_failed")
    ]
    assert status["generated_tracks"] == 2  # A's picture track 1 and its text track 2
    # A went all the way through; B is tried again next run; C's probe found nothing.
    assert list(saved[-1]) == ["movies/A.mkv"]
    # What the panel reads is all still there.
    assert status["state"] == "completed" and status["finished"] is True and status["current_file"] == ""
    assert status["processed_files"] == status["total_files"] == 3 and status["skipped_files"] == 0


def test_doing_one_film_again_forgets_nothing_about_the_others(tmp_path: Path, monkeypatch) -> None:
    from media_server import subtitle_jobs

    films = {}
    for name in ("A.mkv", "B.mkv", "C.mkv"):
        (tmp_path / name).write_bytes(name.encode())
        films[name] = item_of(tmp_path / name)
    walked: list[str] = []

    async def probe(item, _config):
        walked.append(item.path.name)
        return {"subtitle_tracks": []}, ("not today" if item.path.name == "C.mkv" else None)

    asked: list[tuple[str, str]] = []
    monkeypatch.setattr(subtitle_jobs, "_catalog_videos", lambda *_args: list(asked))
    monkeypatch.setattr(subtitle_jobs, "_resolved", lambda _config, _root, name: films[name])
    monkeypatch.setattr(subtitle_jobs, "probe_media_info_patiently", probe)
    config = _warm_config(tmp_path)

    def run(names: list[str], *, refresh: bool) -> dict[str, str]:
        asked[:] = [("movies", name) for name in names]
        walked.clear()
        asyncio.run(subtitle_jobs.warm_subtitle_cache(config, {}, asyncio.Semaphore(1), root_slug=None, item_ids=[], refresh=refresh))
        return subtitle_jobs._load_state(config)

    subtitle_jobs._save_state(config, {f"movies/{name}": "an earlier look" for name in films})
    before = run(["A.mkv"], refresh=True)
    assert walked == ["A.mkv"]
    assert before["movies/B.mkv"] == before["movies/C.mkv"] == "an earlier look" != before["movies/A.mkv"]
    # A film that could not be done again is not left standing as done.
    assert "movies/C.mkv" not in run(["C.mkv"], refresh=True)
    assert run(["A.mkv"], refresh=False) and walked == []


def test_a_broken_track_stops_being_drawn_long_before_it_fills_the_disk(tmp_path: Path, monkeypatch) -> None:
    from media_server import subtitle_pictures

    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    config = StereoConfig(ffmpeg_path="ffmpeg", subtitle_cache_path=tmp_path)
    for command in (subtitle_pictures.subtitle_frames_command(item_of(film), config, 0, tmp_path),
                    subtitle_pictures.extracted_frames_command(config, film, tmp_path)):
        assert command[command.index("-frames:v") + 1] == "40000"

    async def endless(*_args, **_kwargs):
        return 0, "\n".join(f"[Parsed_showinfo_0] n:{number:4d} pts:{number} pts_time:{number}" for number in range(12))

    monkeypatch.setattr(subtitle_pictures, "_run_ffmpeg", endless)
    monkeypatch.setattr(subtitle_pictures, "_FRAME_LIMIT", ("-frames:v", "12"))
    result = asyncio.run(subtitle_pictures._draw([], tmp_path / "work", tmp_path / "made", None, config, background=False))
    assert (result.state, result.error) == ("failed", "Subtitle track has implausibly many cues")


def test_every_failure_of_a_run_is_logged_with_its_film_track_and_reason(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """One line per failed film or track, with the reason, and the latest few in the status."""
    films = {name: _media(tmp_path, name) for name in ("Gone.mkv", "Mute.mkv", "Text.mkv", "Pgs.mkv", "Bug.mkv")}

    def item_of(_config, _root, name):
        return None if name == "Gone.mkv" else films[name]

    async def probe(item, _config):
        name = item.path.name
        if name == "Mute.mkv":
            nothing = {"duration_seconds": None, "video_codec": None, "subtitle_tracks": []}
            return nothing, "FFmpeg did not describe the file within 60 s"
        if name == "Bug.mkv":
            raise RuntimeError("something nobody expected")
        tracks = [{"index": 0, "codec": "subrip", "supported": True}] if name == "Text.mkv" else _pgs(0, 1)
        return {"duration_seconds": 10.0, "video_codec": "h264", "subtitle_tracks": tracks}, None

    async def text(_item, _config, tracks, _semaphore, **_kwargs):
        reason = "Subtitle conversion failed: Decode error rate 0.8 exceeds maximum 0.67"
        return {track: ("failed", reason) for track in tracks}

    async def render(_item, _config, tracks, _size, **_kwargs):
        return {
            0: TrackRender("rendered", {"cues": []}),
            1: TrackRender("failed", error="Subtitle rendering failed"),
        }

    monkeypatch.setattr(subtitle_jobs, "_catalog_videos", lambda *_args: [("movies", f"Dir/{name}") for name in films])
    monkeypatch.setattr(subtitle_jobs, "_resolved", lambda config, root, relative: item_of(config, root, relative[4:]))
    monkeypatch.setattr(subtitle_jobs, "_load_state", lambda _config: {})
    monkeypatch.setattr(subtitle_jobs, "_save_state", lambda _config, done: None)
    monkeypatch.setattr(subtitle_jobs, "probe_media_info_patiently", probe)
    monkeypatch.setattr(subtitle_jobs, "extract_film_webvtt", text)
    monkeypatch.setattr(subtitle_jobs, "render_film_pictures", render)
    monkeypatch.setattr(subtitle_jobs, "_RECENT_FAILURES", 3)

    status: dict = {}
    with caplog.at_level("WARNING", logger="media_server.subtitle_jobs"):
        asyncio.run(subtitle_jobs.warm_subtitle_cache(
            _warm_config(tmp_path), status, asyncio.Semaphore(1), root_slug=None, item_ids=[], refresh=False
        ))

    lines = {
        (record.path, record.track): (record.root, record.codec, record.state, record.reason)
        for record in caplog.records if getattr(record, "event", None) == "subtitle_cache_failure"
    }
    assert lines == {
        ("Dir/Gone.mkv", None): ("movies", None, "missing", "not on disk at its catalogued path"),
        ("Dir/Mute.mkv", None): ("movies", None, "probe_failed", "FFmpeg did not describe the file within 60 s"),
        ("Dir/Text.mkv", 0): (
            "movies", "subrip", "failed", "Subtitle conversion failed: Decode error rate 0.8 exceeds maximum 0.67"
        ),
        ("Dir/Pgs.mkv", 1): ("movies", "hdmv_pgs_subtitle", "failed", "Subtitle rendering failed"),
        ("Dir/Bug.mkv", None): ("movies", None, "error", "RuntimeError: something nobody expected"),
    }
    # The one nobody expected carries its traceback.
    assert [record.exc_info is not None for record in caplog.records if record.path == "Dir/Bug.mkv"] == [True]
    assert status["errors"] == 5 and status["picture_tracks"] == 1
    # Only the latest few stay in the status, in the order they happened.
    assert len(status["recent_failures"]) == 3
    assert status["recent_failures"][-1] in [
        {"path": "movies/Dir/Bug.mkv", "track": None, "codec": None, "state": "error",
         "reason": "RuntimeError: something nobody expected"},
        {"path": "movies/Dir/Pgs.mkv", "track": 1, "codec": "hdmv_pgs_subtitle", "state": "failed",
         "reason": "Subtitle rendering failed"},
    ]


def test_the_next_film_is_read_while_the_one_before_is_drawn(tmp_path: Path, monkeypatch) -> None:
    """Reading is the disk and drawing is the CPU; one film each, at the same time."""
    films = {name: _media(tmp_path, name) for name in ("A.mkv", "B.mkv")}
    started: list[str] = []

    async def scenario() -> None:
        release = asyncio.Event()

        async def render(item, _config, _tracks, _size, **_kwargs):
            started.append(item.path.name)
            if item.path.name == "A.mkv":
                await release.wait()
            return {0: TrackRender("rendered", {"cues": []})}

        async def probe(_item, _config):
            info = {"duration_seconds": 1.0, "video_codec": "h264", "subtitle_tracks": [{"index": 0, "image": True}]}
            return info, None

        monkeypatch.setattr(subtitle_jobs, "_catalog_videos", lambda *_args: [("movies", name) for name in films])
        monkeypatch.setattr(subtitle_jobs, "_resolved", lambda _config, _root, name: films[name])
        monkeypatch.setattr(subtitle_jobs, "_load_state", lambda _config: {})
        monkeypatch.setattr(subtitle_jobs, "_save_state", lambda _config, done: None)
        monkeypatch.setattr(subtitle_jobs, "probe_media_info_patiently", probe)
        monkeypatch.setattr(subtitle_jobs, "render_film_pictures", render)
        status: dict = {}
        job = asyncio.create_task(subtitle_jobs.warm_subtitle_cache(
            _warm_config(tmp_path), status, asyncio.Semaphore(1), root_slug=None, item_ids=[], refresh=False
        ))
        for _ in range(200):
            if sorted(started) == ["A.mkv", "B.mkv"]:
                break
            await asyncio.sleep(0.01)
        # A is still being drawn (it waits for the release), and B is already going.
        assert sorted(started) == ["A.mkv", "B.mkv"], "B waited for A to be drawn"
        release.set()
        await job
        assert status["picture_tracks"] == 2

    asyncio.run(scenario())
