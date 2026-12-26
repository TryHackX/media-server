from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from media_tools import item_of

from media_server.paths import ResolvedItem
from media_server.zipstream import MISSING_NOTE_NAME, safe_archive_name, zip_chunks


def test_streamed_zip_is_valid_store_zip64_and_sanitized(tmp_path: Path) -> None:
    first = tmp_path / "one.txt"
    second = tmp_path / "two.txt"
    first.write_bytes(b"one")
    second.write_bytes(b"two")

    archive = b"".join(
        zip_chunks(
            (
                item_of(first, "../../album/track.txt"),
                item_of(second, "../../album/track.txt"),
            ),
            chunk_size=2,
        )
    )

    with zipfile.ZipFile(io.BytesIO(archive)) as opened:
        assert opened.namelist() == ["album/track.txt", "album/track (1).txt"]
        assert opened.read("album/track.txt") == b"one"
        assert opened.read("album/track (1).txt") == b"two"
        assert all(info.compress_type == zipfile.ZIP_STORED for info in opened.infolist())


def test_a_file_that_goes_during_the_download_is_left_out_and_named(tmp_path: Path) -> None:
    """One of three deleted half-way leaves an archive that still opens."""
    files = [tmp_path / name for name in ("one.bin", "two.bin", "three.bin")]
    for file in files:
        file.write_bytes(file.name.encode())
    chunks = zip_chunks(tuple(item_of(file, f"album/{file.name}") for file in files), chunk_size=2, missing=("album/zero.bin",))
    archive = next(chunks)
    files[1].unlink()
    with zipfile.ZipFile(io.BytesIO(archive + b"".join(chunks))) as opened:
        assert opened.testzip() is None and opened.namelist() == ["album/one.bin", "album/three.bin", MISSING_NOTE_NAME]
        note = opened.read(MISSING_NOTE_NAME).decode()
        assert "Brakujące pliki: 2" in note and "- album/zero.bin" in note and "- album/two.bin" in note


def test_an_archive_with_everything_in_it_has_no_note(tmp_path: Path) -> None:
    (tmp_path / "one.bin").write_bytes(b"one")
    with zipfile.ZipFile(io.BytesIO(b"".join(zip_chunks((item_of(tmp_path / "one.bin", "one.bin"),))))) as opened:
        assert opened.namelist() == ["one.bin"]


@pytest.mark.parametrize(("raw", "name"), [
    ("What If .../01.mp3", "What If/01.mp3"), ("...Baby One More Time/01.mp3", "...Baby One More Time/01.mp3"), ("CON/aux.mp3", "_CON/_aux.mp3"),
    ("com1", "_com1"), ("Console.mp3", "Console.mp3"), ("Lpt9.tar.gz", "_Lpt9.tar.gz"), (" . /x", "file/x"), ("AB\\CD/a:b?.txt", "AB/CD/ab.txt"),
])
def test_names_in_an_archive_unpack_on_windows(raw: str, name: str) -> None:
    assert safe_archive_name(raw, {}) == name


def test_files_of_one_name_all_stand_in_the_archive() -> None:
    seen: dict[str, int] = {}
    names = [safe_archive_name(raw, seen) for raw in ("a (2).txt", "a.txt", "a.txt", "a.txt", "a.txt")]
    assert names == ["a (2).txt", "a.txt", "a (1).txt", "a (3).txt", "a (4).txt"]


def test_single_large_entry_forces_zip64_without_buffering(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    large = tmp_path / "large.bin"
    large.write_bytes(b"0123456789")
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 5)

    archive = b"".join(zip_chunks((item_of(large, "duży/plik.bin"),), chunk_size=3))

    assert b"PK\x06\x06" in archive
    with zipfile.ZipFile(io.BytesIO(archive)) as opened:
        assert opened.read("duży/plik.bin") == b"0123456789"


@pytest.mark.parametrize(("seconds", "year"), [(-2_000_000_000, 1980), (5_000_000_000, 2107), (40_000_000_000, 2107)])
def test_a_file_with_an_impossible_date_does_not_abort_the_archive(tmp_path: Path, seconds: int, year: int) -> None:
    # Windows cannot convert a time before 1970, and ZIP has no year past 2107.
    old = tmp_path / "old.txt"
    old.write_bytes(b"old")
    entry = ResolvedItem(path=old, archive_name="old.txt", size=3, mtime_ns=seconds * 1_000_000_000)

    archive = b"".join(zip_chunks((entry,)))

    with zipfile.ZipFile(io.BytesIO(archive)) as opened:
        info = opened.getinfo("old.txt")
        assert info.date_time[0] == year
        assert opened.read("old.txt") == b"old"
