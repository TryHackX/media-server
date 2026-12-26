"""Pictures for files: which files get one, where the frame is taken, and when a cached one is still right."""
from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from media_tools import item_of, ticket

from media_server import thumbnails
from media_server.app import create_app
from media_server.config import AppConfig, ThumbnailConfig
from media_server.mediatypes import (
    AUDIO_EXTENSIONS,
    AUXILIARY_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    mime_type_for,
)
from media_server.paths import ResolvedItem


def _config(tmp_path: Path, seek_seconds: int = 120) -> ThumbnailConfig:
    cache = tmp_path / "cache"
    cache.mkdir(exist_ok=True)
    return ThumbnailConfig(cache_path=cache, seek_seconds=seek_seconds)


class _FakeFfmpeg:
    """Stands in for ``asyncio.create_subprocess_exec``: writes a frame only where the film has one."""

    def __init__(self, length_seconds: float, *, hangs: bool = False, transfer: str = "bt709") -> None:
        self.length_seconds = length_seconds
        self.hangs = hangs
        self.header = f"Stream #0:0: Video: hevc (Main 10), yuv420p10le(tv, bt2020nc/bt2020/{transfer}), 3840x2160".encode()
        self.seeks: list[int | None] = []
        self.killed = 0

    async def __call__(self, *command: str, **_: object) -> "_FakeFfmpeg":
        if "-frames:v" not in command:
            return self
        seek = int(command[command.index("-ss") + 1]) if "-ss" in command else None
        self.seeks.append(seek)
        if not self.hangs and (seek is None or seek < self.length_seconds):
            Path(command[-1]).write_bytes(b"jpeg")
        return self

    async def communicate(self) -> tuple[None, bytes]:
        return None, self.header

    async def wait(self) -> int:
        if self.hangs:
            await asyncio.sleep(30)
        # FFmpeg asked for a frame past the end exits cleanly and writes nothing.
        return 0

    def kill(self) -> None:
        self.killed += 1
        self.hangs = False


def test_the_catalogue_and_the_thumbnailer_agree_on_what_a_film_is(tmp_path: Path) -> None:
    config = _config(tmp_path)
    for suffix in sorted(VIDEO_EXTENSIONS):
        film = tmp_path / f"film{suffix}"
        film.write_bytes(b"x")
        assert thumbnails._seek_attempts(item_of(film), config) == (120, 12, 1, 0), suffix
    for suffix in sorted(AUDIO_EXTENSIONS):
        track = tmp_path / f"track{suffix}"
        track.write_bytes(b"x")
        # A track has no frames to seek among: its picture is the cover stored in the file.
        assert thumbnails._seek_attempts(item_of(track), config) == (None,), suffix
    note = tmp_path / "notes.nfo"
    note.write_bytes(b"x")
    assert thumbnails._seek_attempts(item_of(note), config) == ()
    assert {".vob", ".mkv", ".divx"} <= VIDEO_EXTENSIONS and {".aif", ".flac", ".wv"} <= AUDIO_EXTENSIONS
    assert not (VIDEO_EXTENSIONS & AUDIO_EXTENSIONS) and not (IMAGE_EXTENSIONS & AUXILIARY_EXTENSIONS)
    # A short configured seek does not ask the same place twice.
    assert thumbnails._seek_attempts(item_of(tmp_path / "film.mkv"), _config(tmp_path, 5)) == (5, 0, 1)
    assert thumbnails._seek_attempts(item_of(tmp_path / "film.mkv"), _config(tmp_path, 0)) == (0, 1)


def test_types_come_from_one_table_not_from_the_machine() -> None:
    assert mime_type_for(".flac") == "audio/flac"
    assert mime_type_for("FLAC") == mime_type_for(".Flac") == "audio/flac"
    assert mime_type_for(".ts") == mime_type_for(".m2ts") == mime_type_for(".mts") == "video/mp2t"
    assert mime_type_for(".vob") == "video/mpeg" and mime_type_for(".aac") == "audio/aac"
    assert mime_type_for(".mkv") == "video/x-matroska" and mime_type_for(".mp4") == "video/mp4"
    # A subtitle file is text, whatever /etc/mime.types thinks ".ass" stands for.
    assert mime_type_for(".ass") == mime_type_for(".srt") == "text/plain"
    assert mime_type_for(".exe") is None and mime_type_for("") is None
    for suffix in AUDIO_EXTENSIONS | VIDEO_EXTENSIONS | IMAGE_EXTENSIONS | AUXILIARY_EXTENSIONS:
        assert mime_type_for(suffix), suffix


def test_a_short_film_gets_its_frame_nearer_the_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two minutes in is beyond the end of a ninety-second clip; twenty such films had no picture."""
    film = tmp_path / "clip.mkv"
    film.write_bytes(b"ninety seconds")
    config = _config(tmp_path)
    ffmpeg = _FakeFfmpeg(length_seconds=90)
    monkeypatch.setattr(thumbnails.asyncio, "create_subprocess_exec", ffmpeg)

    made = asyncio.run(thumbnails.generate_thumbnail(item_of(film), config, "ffmpeg", asyncio.Semaphore(1)))
    assert made is not None and made.path.read_bytes() == b"jpeg"
    assert ffmpeg.seeks == [120, 12]
    # Found in the cache from now on, without another run.
    assert thumbnails.cached_thumbnail(item_of(film), config) == made
    asyncio.run(thumbnails.generate_thumbnail(item_of(film), config, "ffmpeg", asyncio.Semaphore(1)))
    assert ffmpeg.seeks == [120, 12]
    assert [path.name for path in config.cache_path.iterdir()] == [made.path.name]


def test_the_folder_for_pictures_is_made_when_it_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    config = ThumbnailConfig(cache_path=tmp_path / "state" / "thumbnails", seek_seconds=120)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", _FakeFfmpeg(3600))

    made = asyncio.run(thumbnails.generate_thumbnail(item_of(film), config, "ffmpeg", asyncio.Semaphore(1)))

    assert made is not None and made.path.parent == (tmp_path / "state" / "thumbnails").resolve()


def test_a_folder_that_cannot_be_made_is_named_in_the_log_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    taken = tmp_path / "taken"
    taken.write_text("a file where the folder should be", encoding="utf-8")
    config = ThumbnailConfig(cache_path=taken / "thumbnails", seek_seconds=120)

    for _ in range(3):
        assert thumbnails.cached_thumbnail(item_of(film), config) is None

    assert [record.levelname for record in caplog.records] == ["ERROR"]
    assert caplog.records[0].path == str(taken / "thumbnails")


def test_a_file_without_any_picture_is_remembered_as_such(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    film = tmp_path / "broken.vob"
    film.write_bytes(b"not a film")
    config = _config(tmp_path)
    ffmpeg = _FakeFfmpeg(length_seconds=-1)
    monkeypatch.setattr(thumbnails.asyncio, "create_subprocess_exec", ffmpeg)

    assert asyncio.run(thumbnails.generate_thumbnail(item_of(film), config, "ffmpeg", asyncio.Semaphore(1))) is None
    assert ffmpeg.seeks == [120, 12, 1, 0]
    markers = [path.name for path in config.cache_path.iterdir()]
    assert len(markers) == 1 and markers[0].endswith(".missing")
    # Not asked again while the marker is fresh.
    assert asyncio.run(thumbnails.generate_thumbnail(item_of(film), config, "ffmpeg", asyncio.Semaphore(1))) is None
    assert ffmpeg.seeks == [120, 12, 1, 0]


def test_a_file_that_hangs_ffmpeg_is_not_tried_four_times(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    film = tmp_path / "stuck.mkv"
    film.write_bytes(b"on a share that stopped answering")
    config = _config(tmp_path)
    ffmpeg = _FakeFfmpeg(length_seconds=9999, hangs=True)
    monkeypatch.setattr(thumbnails.asyncio, "create_subprocess_exec", ffmpeg)
    monkeypatch.setattr(thumbnails, "_FFMPEG_TIMEOUT_SECONDS", 0.05)

    assert asyncio.run(thumbnails.generate_thumbnail(item_of(film), config, "ffmpeg", asyncio.Semaphore(1))) is None
    assert ffmpeg.seeks == [120] and ffmpeg.killed == 1
    assert [path.suffix for path in config.cache_path.iterdir()] == [".missing"]


def _made(item: ResolvedItem, config: ThumbnailConfig, ffmpeg_path: str | None = "ffmpeg") -> ResolvedItem | None:
    return asyncio.run(thumbnails.generate_thumbnail(item, config, ffmpeg_path, asyncio.Semaphore(1)))


def test_a_missing_ffmpeg_and_a_slow_disk_do_not_leave_a_film_without_a_picture_for_a_week(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    config = _config(tmp_path)
    for _ in range(2):
        assert _made(item_of(film), config, str(tmp_path / "no-such-ffmpeg")) is None
    assert list(config.cache_path.iterdir()) == [] and [record.event for record in caplog.records] == ["thumbnail_ffmpeg_unusable"]

    monkeypatch.setattr(thumbnails, "_FFMPEG_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(thumbnails.asyncio, "create_subprocess_exec", _FakeFfmpeg(9999, hangs=True))
    assert _made(item_of(film), config) is None
    (marker,) = config.cache_path.iterdir()
    monkeypatch.setattr(thumbnails.asyncio, "create_subprocess_exec", _FakeFfmpeg(9999))
    assert _made(item_of(film), config) is None
    os.utime(marker, (marker.stat().st_mtime - 3700,) * 2)
    assert _made(item_of(film), config) is not None and not marker.exists()


def test_another_ffmpeg_is_asked_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    film = tmp_path / "film.mkv"
    film.write_bytes(b"film")
    config = _config(tmp_path)
    marker = config.cache_path / thumbnails._cache_names(item_of(film), config)[-1]
    # An empty marker is one made before it said which program had looked.
    for said in ("", "none\nold-ffmpeg"):
        marker.write_text(said, encoding="utf-8")
        monkeypatch.setattr(thumbnails.asyncio, "create_subprocess_exec", _FakeFfmpeg(-1))
        assert _made(item_of(film), config, "new-ffmpeg") is None and marker.read_text(encoding="utf-8") == "none\nnew-ffmpeg"


def test_pictures_made_before_stay_but_for_those_of_hdr_films(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(tmp_path)
    for name, transfer, picture in (("film.mkv", "bt709", b"old"), ("hdr.mkv", "smpte2084", b"jpeg"), ("hlg.mkv", "arib-std-b67", b"jpeg")):
        film = tmp_path / name
        film.write_bytes(name.encode())
        current, second, _first, _missing = thumbnails._cache_names(item_of(film), config)
        (config.cache_path / second).write_bytes(b"old")
        monkeypatch.setattr(thumbnails.asyncio, "create_subprocess_exec", _FakeFfmpeg(9999, transfer=transfer))
        made = _made(item_of(film), config)
        assert made is not None and (made.path.name, made.path.read_bytes()) == (current, picture)
        assert not (config.cache_path / second).exists()
    # Nobody to ask about the colours: what there is is better than nothing.
    (config.cache_path / current).rename(config.cache_path / second)
    assert _made(item_of(film), config, None).path.name == second


def ffmpeg_binary() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        pytest.skip("FFmpeg nie jest dostępny w PATH")
    return found


def _ffmpeg(*arguments: str) -> bytes:
    return subprocess.run([ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-y", *arguments], check=True, capture_output=True).stdout


def _size(picture: Path) -> tuple[int, int]:
    said = subprocess.run([ffmpeg_binary(), "-hide_banner", "-i", str(picture)], capture_output=True, text=True).stderr
    width, height = next(word for word in said.replace(",", " ").split() if word.count("x") == 1 and word.replace("x", "").isdigit()).split("x")
    return int(width), int(height)


def test_an_image_is_shown_smaller_and_a_small_one_as_it_is(tmp_path: Path, app_config, media_root: Path) -> None:
    """A card two hundred pixels wide fetched a poster of thirteen megabytes, and another every ten seconds."""
    import time

    from fastapi.testclient import TestClient

    from media_server.app import create_app
    from media_server.security import GrantItem, seal_grant

    noise = "nullsrc=s={}:d=1,geq=random(1)*255:random(2)*255:random(3)*255"
    _ffmpeg("-f", "lavfi", "-i", noise.format("1000x1500"), "-frames:v", "1", str(media_root / "poster.png"))
    (media_root / "poster.png").rename(media_root / "100%d poster.png")
    _ffmpeg("-f", "lavfi", "-i", noise.format("300x300"), "-frames:v", "1", "-q:v", "9", str(media_root / "small.jpg"))
    _ffmpeg("-f", "lavfi", "-i", noise.format("700x500"), "-frames:v", "1", str(media_root / "wide.png"))
    (media_root / "broken.png").write_bytes(b"not a picture" * 40_000)
    config = replace(app_config, thumbnails=_config(tmp_path), stereo=replace(app_config.stereo, ffmpeg_path=ffmpeg_binary()),
                     transfer=replace(app_config.transfer, chunk_size=1024 * 1024))
    with TestClient(create_app(config)) as client:
        def picture(name: str, size: str = ""):
            token = seal_grant(key=config.security.transfer_key, kind="file", items=[GrantItem(root="music", path=name)], download_name=name,
                               disposition="inline", purpose="thumb", ttl_seconds=300, now=int(time.time()))
            return client.get(f"/v1/thumbnails/{token}{size}")

        for name, size in (("100%d poster.png", (640, 960)), ("wide.png", (700, 500))):
            answer = picture(name)
            assert answer.headers["content-type"] == "image/jpeg", answer.text
            assert len(answer.content) < (media_root / name).stat().st_size, name
            (tmp_path / "seen.jpg").write_bytes(answer.content)
            assert _size(tmp_path / "seen.jpg") == size
            assert picture(name).headers["etag"] == answer.headers["etag"]
        for name in ("small.jpg", "broken.png"):
            assert picture(name).content == (media_root / name).read_bytes(), name

        # And smaller still for a card, from the image itself when that is small enough to be shown whole.
        for name, size in (("100%d poster.png", (480, 720)), ("wide.png", (480, 343))):
            answer = picture(name, "?size=small")
            (tmp_path / "seen.jpg").write_bytes(answer.content)
            assert _size(tmp_path / "seen.jpg")[0] == size[0] and abs(_size(tmp_path / "seen.jpg")[1] - size[1]) <= 1, name
            assert picture(name, "?size=small").headers["etag"] == answer.headers["etag"]
        assert picture("broken.png", "?size=small").content == (media_root / "broken.png").read_bytes()


def test_the_night_makes_what_is_missing_the_newest_first_and_stops_in_time(bridge_db, bridge_library, app_config, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config = replace(app_config, database=bridge_db.config, roots={"movies": bridge_library.root_path("movies")}, thumbnails=_config(tmp_path),
                     stereo=replace(app_config.stereo, ffmpeg_path="ffmpeg"))
    bridge_library.scan("movies", "movies", ["Dawny.mkv", "Nowy.mkv", "Bez obrazu.mkv", "Zniknie.mkv", "Tekst.srt"])
    bridge_db.execute("UPDATE media_items SET created_at = DATE_SUB(created_at, INTERVAL id DAY)")
    bridge_db.execute("UPDATE media_items SET created_at = CURRENT_TIMESTAMP(6) WHERE relative_path = 'Nowy.mkv'")
    (config.roots["movies"] / "Zniknie.mkv").unlink()
    asked: list[str] = []

    async def small(item: ResolvedItem, settings: ThumbnailConfig, ffmpeg: str, _semaphore: asyncio.Semaphore) -> ResolvedItem | None:
        asked.append(item.path.name)
        whole, *_rest, missing = thumbnails._cache_names(item, settings)
        name = missing if item.path.name == "Bez obrazu.mkv" else thumbnails.small_name(whole)
        settings.cache_path.joinpath(name).write_text(f"none\n{ffmpeg}", encoding="utf-8")
        return None if name == missing else item

    monkeypatch.setattr(thumbnails, "small_thumbnail", small)
    assert thumbnails.make_thumbnails(config, minutes=0) == {"made": 0, "without": 0, "away": 0, "remaining": 4}
    assert thumbnails.make_thumbnails(config) == {"made": 2, "without": 1, "away": 1, "remaining": 0}
    assert asked[0] == "Nowy.mkv" and sorted(asked) == ["Bez obrazu.mkv", "Dawny.mkv", "Nowy.mkv"]
    # The next night nothing is asked of the disk with the films but the file that was away.
    assert thumbnails.make_thumbnails(config) == {"made": 0, "without": 0, "away": 1, "remaining": 0} and len(asked) == 3


def _colourfulness(picture: Path) -> float:
    pixels = _ffmpeg("-i", str(picture), "-vf", "scale=32:18", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
    return sum(max(pixels[at:at + 3]) - min(pixels[at:at + 3]) for at in range(0, len(pixels), 3)) / (len(pixels) / 3)


def test_a_frame_of_an_hdr_film_keeps_its_colours(tmp_path: Path) -> None:
    if b"zscale" not in _ffmpeg("-filters") or b"libx265" not in _ffmpeg("-encoders"):
        pytest.skip("ten FFmpeg nie umie zrobić filmu HDR")
    config = _config(tmp_path, seek_seconds=0)
    usual, hdr = tmp_path / "usual.mkv", tmp_path / "hdr.mkv"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(usual))
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:d=1", "-vf",
            "zscale=pin=bt709:tin=bt709:min=bt709:rin=tv:p=bt2020:t=smpte2084:m=bt2020nc:r=tv:npl=203,format=yuv420p10le",
            "-c:v", "libx265", "-x265-params", "log-level=none:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc", str(hdr))
    pictures = {name: _made(item_of(film), config, ffmpeg_binary()) for name, film in (("usual", usual), ("hdr", hdr))}
    raw = tmp_path / "raw.jpg"
    _ffmpeg("-i", str(hdr), "-frames:v", "1", "-vf", thumbnails._SMALLER, str(raw))
    ordinary, brought_down, grey = (_colourfulness(path) for path in (pictures["usual"].path, pictures["hdr"].path, raw))
    assert grey < 0.6 * ordinary and brought_down > 0.75 * ordinary, (ordinary, brought_down, grey)


def test_a_replaced_file_does_not_wear_the_old_picture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The picture's name knew only the path: another film under the same name kept the first one's frame."""
    film = tmp_path / "film.mkv"
    film.write_bytes(b"first cut")
    config = _config(tmp_path)
    former = config.cache_path / ("thumb_" + hashlib.sha1(f"{film.resolve()}120".encode()).hexdigest() + ".jpg")
    former.write_bytes(b"old-frame")

    # Made after the file was last touched: still the right picture, and it takes the name of today.
    monkeypatch.setattr(thumbnails.asyncio, "create_subprocess_exec", _FakeFfmpeg(9999))
    found = _made(item_of(film), config)
    assert found is not None and found.path.read_bytes() == b"old-frame" and not former.exists()
    found.path.rename(former)

    # The file is replaced (new size, later time): the old picture is not its picture.
    film.write_bytes(b"the director's cut, longer")
    later = former.stat().st_mtime + 3600
    os.utime(film, (later, later))
    assert _made(item_of(film), config).path.read_bytes() == b"jpeg"

    # And the picture made for it now is found by its size and time.
    current, *_, missing = thumbnails._cache_names(item_of(film), config)
    (config.cache_path / current).write_bytes(b"new-frame")
    found = thumbnails.cached_thumbnail(item_of(film), config)
    assert found is not None and found.path.name == current and current != former.name
    assert missing == current.removesuffix(".jpg") + ".missing"
    # Nothing is looked up by the bare file name any more (two films called "movie.mkv" shared one).
    assert all("simple" not in name for name in thumbnails._cache_names(item_of(film), config))


def test_thumbnail_endpoint_serves_a_picture_cached_under_the_former_name(
    app_config: AppConfig,
    media_root: Path,
    tmp_path: Path,
) -> None:
    """Pictures made before the file's size and time joined the name are not made again."""
    video = media_root / "movie.mp4"
    video.write_bytes(b"not-a-real-video")
    cache = tmp_path / "thumbnails"
    cache.mkdir()
    digest = hashlib.sha1(f"{video.resolve()}120".encode("utf-8")).hexdigest()
    thumbnail = cache / f"thumb_{digest}.jpg"
    thumbnail.write_bytes(b"jpeg-thumbnail")
    config = replace(app_config, thumbnails=ThumbnailConfig(cache_path=cache, seek_seconds=120))
    token = ticket(config, "movie.mp4", purpose="thumb")

    with TestClient(create_app(config)) as client:
        response = client.get(f"/v1/thumbnails/{token}")

    assert response.status_code == 200
    assert response.content == b"jpeg-thumbnail"
    assert response.headers["content-type"].startswith("image/jpeg")
    assert response.headers["cache-control"].startswith("private, max-age=86400")


def test_thumbnail_endpoint_returns_cacheable_204_without_available_thumbnail(
    app_config: AppConfig,
    media_root: Path,
) -> None:
    (media_root / "movie.mp4").write_bytes(b"video")
    token = ticket(app_config, "movie.mp4", purpose="thumb")

    with TestClient(create_app(app_config)) as client:
        response = client.get(f"/v1/thumbnails/{token}")

    assert response.status_code == 204
    assert response.headers["cache-control"].startswith("private, max-age=86400")
