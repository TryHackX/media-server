"""A file or a folder under a new name keeps everything people left on it, and a scan that goes wrong hides nothing and says why."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from media_server import catalog
from media_server.catalog import CatalogError
from media_server.moved import join_earlier_moves, moved_folders

ALBUM = ["Album/01 - One.mp3", "Album/02 - Two.mp3", "Other/Keep.mp3"]


def _leave_everything(bridge_db: Any, item: int, user: int) -> None:
    bridge_db.insert("user_ratings", user_id=user, media_item_id=item, rating=5, favorite=1)
    bridge_db.insert("playback_stats", user_id=user, media_item_id=item, play_count=7, last_position_ms=61_000)
    bridge_db.insert("media_metadata_overrides", media_item_id=item, title="The right title", updated_by=user)
    playlist = bridge_db.insert("user_collections", user_id=user, name=f"Mine {item}", media_kind="music", is_shared=0)
    bridge_db.insert("user_collection_items", collection_id=playlist, media_item_id=item, position=1)


def _left_on(bridge_db: Any, item: int) -> list[int]:
    return [bridge_db.value(f"SELECT COUNT(*) FROM {table} WHERE media_item_id = %s", (item,))
            for table in ("user_ratings", "playback_stats", "media_metadata_overrides", "user_collection_items")]


def _last_scan(bridge_db: Any) -> dict[str, Any]:
    return bridge_db.rows("SELECT * FROM catalog_scans ORDER BY id DESC LIMIT 1")[0]


def test_a_renamed_folder_keeps_its_ratings_its_places_and_its_guest_link(bridge_http, bridge_db, bridge_library) -> None:
    user = bridge_db.user("ola")
    bridge_db.setting("guest_links_enabled", "1")
    bridge_library.scan("music", "music", ["Band/Album/CD1/01 - One.mp3", "Band/Album/CD2/01 - Three.mp3", "Band/Album/cover.jpg", "Other/Keep.mp3"])
    item, folder = bridge_db.item_id("Band/Album/CD1/01 - One.mp3"), bridge_db.directory_id("Band/Album", "music")
    _leave_everything(bridge_db, item, user)
    client = bridge_http.client()
    client.sign_in("ola")
    link = client.post("guest_link_create", {"target_kind": "directory", "target_id": folder}).json["link"]["url"]

    root = bridge_library.root_path("music")
    (root / "Band" / "Album").rename(root / "Band" / "Album (1999)")
    (root / "Band" / "Album (1999)" / "CD1" / "01 - One.mp3").rename(root / "Band" / "Album (1999)" / "CD1" / "01 One.mp3")
    report = bridge_library.scan("music", "music")

    assert (report["moved"], report["missing"], report["new"]) == (2, 1, 1), "the picture has no content of its own to go by"
    assert bridge_db.item_id("Band/Album (1999)/CD1/01 One.mp3") == item
    assert _left_on(bridge_db, item) == [1, 1, 1, 1]
    assert bridge_db.directory_id("Band/Album (1999)", "music") == folder
    seen = bridge_http.client().post("guest", {"token": link.partition("#")[2]})
    assert seen.status == 200 and len(seen.json["guest"]["items"]) == 2
    assert _last_scan(bridge_db)["error_text"] == "Rozpoznane pod nową nazwą\t2"
    names = [row["relative_path"] for row in bridge_db.rows("SELECT relative_path FROM media_directories WHERE deleted_at IS NULL ORDER BY relative_path")]
    assert names == ["", "Band", "Band/Album (1999)", "Band/Album (1999)/CD1", "Band/Album (1999)/CD2", "Other"]


def test_a_dry_run_says_what_would_move_and_moves_nothing(bridge_db, bridge_library) -> None:
    bridge_library.scan("music", "music", ALBUM)
    root = bridge_library.root_path("music")
    (root / "Album").rename(root / "Album (1999)")
    report = bridge_library.scan("music", "music", apply=False)
    assert (report["moved"], report["new"], report["missing"]) == (2, 0, 0)
    assert report["moved_examples"][0] == "Album/01 - One.mp3 -> Album (1999)/01 - One.mp3"
    assert bridge_db.value("SELECT COUNT(*) FROM media_items WHERE relative_path LIKE 'Album/%%'") == 2


def test_one_of_two_copies_renamed_keeps_its_own_row_and_two_renamed_at_once_are_left_alone(bridge_db, bridge_library) -> None:
    root = bridge_library.root_path("music")
    (root / "A").mkdir(parents=True)
    for name in ("copy 1.mp3", "copy 2.mp3"):
        (root / "A" / name).write_bytes(b"the same song")
    bridge_library.scan("music", "music")
    first, second = bridge_db.item_id("A/copy 1.mp3"), bridge_db.item_id("A/copy 2.mp3")

    (root / "A" / "copy 1.mp3").rename(root / "A" / "one.mp3")
    assert bridge_library.scan("music", "music")["moved"] == 1
    assert (bridge_db.item_id("A/one.mp3"), bridge_db.item_id("A/copy 2.mp3")) == (first, second)

    (root / "A").rename(root / "B")
    report = bridge_library.scan("music", "music", ["Keep.mp3"], allow_mass_missing=True)
    assert (report["moved"], report["unclear"], report["missing"]) == (0, 2, 2)
    assert {bridge_db.item_id("B/one.mp3"), bridge_db.item_id("B/copy 2.mp3")}.isdisjoint({first, second})
    assert _last_scan(bridge_db)["error_text"].startswith("Ta sama zawartość w kilku plikach, więc oceny zostają przy dawnym wpisie\tB/")


def test_most_of_a_library_moved_at_once_goes_through_in_one_scan(bridge_db, bridge_library) -> None:
    """It was refused as a lost disk, and until the next night every song stood there twice."""
    bridge_library.scan("music", "music", [f"Old/{number:03}.mp3" for number in range(150)] + [f"Stays/{number}.mp3" for number in range(8)])
    root = bridge_library.root_path("music")
    (root / "Old").rename(root / "New")
    report = bridge_library.scan("music", "music", fingerprint_limit=0)
    assert (report["moved"], report["missing"], report["new"]) == (150, 0, 0)
    assert bridge_db.value("SELECT COUNT(*) FROM media_items") == 158


def test_the_title_follows_the_file_only_where_it_came_from_it(bridge_db, bridge_library) -> None:
    bridge_library.scan("films", "mixed", ["film.mkv", "Song.mp3", "Tagged.mp3"])
    bridge_db.tag("Tagged.mp3", title="Dancing Queen", artist="Abba")
    root = bridge_library.root_path("films")
    for old, new in (("film.mkv", "Matrix (1999).mkv"), ("Song.mp3", "02 Song.mp3"), ("Tagged.mp3", "03 Tagged.mp3")):
        (root / old).rename(root / new)
    report = bridge_library.scan("films", "mixed", metadata_enabled=True)
    titles = {row["relative_path"]: row["title"] for row in bridge_db.rows("SELECT relative_path, title FROM media_items")}
    assert report["moved"] == 3
    assert titles == {"Matrix (1999).mkv": "Matrix (1999)", "02 Song.mp3": "02 Song", "03 Tagged.mp3": "Dancing Queen"}
    assert bridge_db.value("SELECT release_year FROM media_items WHERE media_kind = 'video'") == 1999


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ([("A/1", "B/1"), ("A/2", "B/2")], {"A": "B"}),
        ([("A/1", "B/1"), ("A/2", None)], {}),
        ([("A/1", "B/1"), ("A/2", "C/2")], {}),
        ([("X/A/CD1/1", "X/B/CD1/one"), ("X/A/CD2/1", "X/B/CD2/1")], {"X/A": "X/B", "X/A/CD1": "X/B/CD1", "X/A/CD2": "X/B/CD2"}),
        ([("A/1", "C/1"), ("B/1", "C/2")], {}),
        ([("A/1", "1")], {}),
        ([("A/CD1/1", "CD1/1")], {"A/CD1": "CD1"}),
    ],
)
def test_a_folder_moved_only_when_everything_in_it_went_to_one_place(files: list[tuple[str, str | None]], expected: dict[str, str]) -> None:
    moves = moved_folders(files)
    assert {old: new for old, new in moves.items() if old != new and not (old == "X" and new == "X")} == expected


def test_a_folder_that_cannot_be_opened_keeps_what_the_catalogue_knows_of_it(bridge_db, bridge_library, monkeypatch) -> None:
    bridge_library.scan("music", "music", ["Locked/CD1/a.mp3", "Locked/b.mp3", "Open/c.mp3"])
    folder = bridge_db.directory_id("Locked", "music")
    real_scandir = os.scandir

    def refusing(path: Any) -> Any:
        if str(path).endswith("Locked"):
            raise PermissionError(13, "Permission denied", str(path))
        return real_scandir(path)

    monkeypatch.setattr(catalog.os, "scandir", refusing)
    report = bridge_library.scan("music", "music", ["Open/new.mp3"])
    assert (report["status"], report["missing"], report["new"], report["skipped"]) == ("completed", 0, 1, 1)
    assert bridge_db.value("SELECT COUNT(*) FROM media_items WHERE deleted_at IS NULL") == 4
    [kept] = bridge_db.rows("SELECT * FROM media_directories WHERE id = %s", (folder,))
    assert kept["deleted_at"] is None and (kept["direct_file_count"], kept["descendant_file_count"]) == (1, 2)
    assert bridge_db.value("SELECT descendant_file_count FROM media_directories WHERE relative_path = ''") == 4
    scan = _last_scan(bridge_db)
    assert scan["status"] == "completed" and scan["error_count"] == 1
    assert scan["error_text"].startswith("Nie można otworzyć folderu, więc jego pliki zostają bez zmian\t") and "Locked" in scan["error_text"]


def test_a_disk_that_is_away_is_said_in_the_list_of_scans(bridge_http, bridge_db, bridge_library) -> None:
    """The panel said that a scan had started, and nothing ever came of it."""
    bridge_db.user("boss", role="admin")
    bridge_library.scan("music", "music", ALBUM)
    root = bridge_library.root_path("music")
    root.rename(root.with_name("away"))
    with pytest.raises(CatalogError):
        catalog.scan_catalog(database=bridge_db.config, root_slug="music", root_path=root, root_kind="music", apply=True)
    scan = _last_scan(bridge_db)
    assert scan["status"] == "failed" and scan["finished_at"] is not None
    client = bridge_http.client()
    client.sign_in("boss")
    shown = client.get("admin_indexing_status").json["indexing"]["scans"][0]
    assert (shown["status"], shown["notes"]) == ("failed", [{"text": "Nie ma folderu tej biblioteki. Podłącz dysk i uruchom skan jeszcze raz.", "detail": str(root)}])
    assert bridge_db.value("SELECT COUNT(*) FROM media_items WHERE deleted_at IS NULL") == 3


def test_an_emptied_library_is_hidden_only_on_purpose(bridge_db, bridge_library) -> None:
    files = [f"Album/{number}.mp3" for number in range(5)]
    bridge_library.scan("music", "music", files)
    root = bridge_library.root_path("music")
    for path in files:
        (root / path).unlink()
    with pytest.raises(CatalogError):
        bridge_library.scan("music", "music")
    assert bridge_db.value("SELECT COUNT(*) FROM media_items WHERE deleted_at IS NULL") == 5
    scan = _last_scan(bridge_db)
    assert scan["status"] == "failed" and scan["error_text"].endswith("\t5 / 5")
    assert bridge_library.scan("music", "music", allow_mass_missing=True)["missing"] == 5


def test_a_scan_cut_off_with_its_process_is_closed_by_the_next_one(bridge_db, bridge_library) -> None:
    bridge_library.scan("music", "music", ALBUM)
    lost = bridge_db.insert("catalog_scans", root_id=bridge_db.value("SELECT id FROM media_roots"), status="running")
    bridge_library.scan("music", "music")
    [closed] = bridge_db.rows("SELECT * FROM catalog_scans WHERE id = %s", (lost,))
    assert closed["status"] == "cancelled" and closed["finished_at"] is not None
    assert bridge_db.value("SELECT COUNT(*) FROM catalog_scans WHERE status = 'running'") == 0


def test_a_scan_queues_the_reading_of_tags_for_what_is_new(bridge_db, bridge_library) -> None:
    bridge_library.scan("music", "music", ALBUM, metadata_enabled=True)
    assert bridge_db.value("SELECT COUNT(*) FROM background_jobs WHERE job_type = 'metadata' AND status = 'queued'") == 3


def test_a_file_with_a_date_from_before_1970_does_not_stop_the_scan(bridge_db, bridge_library) -> None:
    root = bridge_library.root_path("music")
    root.mkdir(parents=True)
    (root / "old.mp3").write_bytes(b"old")
    os.utime(root / "old.mp3", (-86400 * 365, -86400 * 365))
    assert bridge_library.scan("music", "music", ["new.mp3"])["new"] == 2
    assert bridge_library.scan("music", "music")["unchanged"] == 2


@pytest.mark.skipif(os.name == "nt", reason="Windows takes a backslash for a folder")
def test_a_file_under_a_name_with_a_backslash_is_known_by_its_content(bridge_db, bridge_library) -> None:
    bridge_library.scan("music", "music", ["AC\\DC/Live/song.mp3"])
    assert bridge_db.value("SELECT content_fingerprint FROM media_items") is not None


# -- what earlier changes of names left behind -------------------------------------------------


def _earlier_rename(bridge_db: Any, library: Any, old: str, new: str) -> tuple[int, int]:
    """Two rows for one file, as scans left them before they recognised it."""
    root: Path = library.root_path("music")
    before = bridge_db.item_id(old)
    fingerprint = bridge_db.value("SELECT content_fingerprint FROM media_items WHERE id = %s", (before,))
    bridge_db.execute("UPDATE media_items SET content_fingerprint = NULL WHERE id = %s", (before,))
    (root / new).parent.mkdir(parents=True, exist_ok=True)
    (root / old).rename(root / new)
    library.scan("music", "music")
    bridge_db.execute("UPDATE media_items SET content_fingerprint = %s WHERE id = %s", (fingerprint, before))
    return before, bridge_db.item_id(new)


def test_what_an_earlier_rename_left_behind_is_listed_first_and_joined_on_demand(bridge_db, bridge_library) -> None:
    user = bridge_db.user("ola")
    bridge_library.scan("music", "music", [*ALBUM, "Album/03 - Three.mp3"])
    for path in ALBUM[:2]:
        _leave_everything(bridge_db, bridge_db.item_id(path), user)
    first, first_now = _earlier_rename(bridge_db, bridge_library, ALBUM[0], "Tidy/01 - One.mp3")
    second, second_now = _earlier_rename(bridge_db, bridge_library, ALBUM[1], "Tidy/02 - Two.mp3")
    _earlier_rename(bridge_db, bridge_library, "Album/03 - Three.mp3", "Tidy/03 - Three.mp3")
    bridge_db.insert("playback_stats", user_id=user, media_item_id=second_now, play_count=1, last_position_ms=0)

    expected = {"joined": 1, "folders": [{"from": "music/Album", "to": "music/Tidy", "files": 1}],
                "left_alone": [{"file": "music/Tidy/02 - Two.mp3", "why": "nowy wpis ma już własne oceny, odtworzenia albo poprawki"}]}
    assert join_earlier_moves(database=bridge_db.config) == {"mode": "dry-run", **expected}
    assert bridge_db.item_id("Tidy/01 - One.mp3") == first_now
    assert join_earlier_moves(database=bridge_db.config, apply=True) == {"mode": "apply", **expected}

    assert bridge_db.item_id("Tidy/01 - One.mp3") == first and _left_on(bridge_db, first) == [1, 1, 1, 1]
    assert bridge_db.item_id("Tidy/02 - Two.mp3") == second_now and _left_on(bridge_db, second)[0] == 1
    assert bridge_library.scan("music", "music")["unchanged"] == 4
    assert join_earlier_moves(database=bridge_db.config)["joined"] == 0


def test_a_library_added_again_under_another_name_gets_its_ratings_back(bridge_db, bridge_library) -> None:
    user = bridge_db.user("ola")
    bridge_library.scan("music", "music", ALBUM)
    item = bridge_db.item_id(ALBUM[0])
    _leave_everything(bridge_db, item, user)
    bridge_db.execute("UPDATE media_roots SET is_enabled = 0")
    bridge_library.root_path("music").rename(bridge_library.root_path("music2"))
    bridge_library.scan("music2", "music")
    assert join_earlier_moves(database=bridge_db.config, apply=True)["joined"] == 1
    assert bridge_db.item_id(ALBUM[0], "music2") == item and _left_on(bridge_db, item) == [1, 1, 1, 1]
