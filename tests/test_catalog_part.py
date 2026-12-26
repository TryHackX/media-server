"""A scan of some folders of a source (catalog.Part): what lies elsewhere is neither read nor taken for gone."""
from __future__ import annotations

import pytest

from media_server.catalog import CatalogError, Part

FILES = ["Album/01.mp3", "Album/02.mp3", "Album/CD2/01.mp3", "Inny/01.mp3", "Inny/02.mp3", "luzem.mp3"]


@pytest.fixture
def library(bridge_db, bridge_library):
    bridge_library.scan("music", "music", FILES)
    return bridge_library


def _shown(database) -> set[str]:
    return {row["relative_path"] for row in database.rows("SELECT relative_path FROM media_items WHERE deleted_at IS NULL")}


def _counts(database) -> dict[str, tuple[int, int]]:
    rows = database.rows("SELECT relative_path, direct_file_count, descendant_file_count FROM media_directories WHERE deleted_at IS NULL")
    return {row["relative_path"]: (int(row["direct_file_count"]), int(row["descendant_file_count"])) for row in rows}


def _change_everywhere(root) -> None:
    (root / "Album" / "02.mp3").unlink()
    (root / "Album" / "03.mp3").write_bytes(b"new in the album")
    (root / "Album" / "CD2" / "02.mp3").write_bytes(b"new on the second disc")
    (root / "Album" / "CD3").mkdir()
    (root / "Album" / "CD3" / "01.mp3").write_bytes(b"new disc")
    (root / "Inny" / "01.mp3").unlink()
    (root / "Inny" / "03.mp3").write_bytes(b"new elsewhere")


def test_a_whole_folder_is_brought_up_to_date_and_the_rest_waits(library, bridge_db) -> None:
    _change_everywhere(library.root_path("music"))
    report = library.scan("music", "music", part=Part(whole=frozenset({"Album"})))
    assert (report["new"], report["missing"], report["discovered"]) == (3, 1, 5)
    assert _shown(bridge_db) == {"Album/01.mp3", "Album/03.mp3", "Album/CD2/01.mp3", "Album/CD2/02.mp3", "Album/CD3/01.mp3", "Inny/01.mp3", "Inny/02.mp3", "luzem.mp3"}
    assert _counts(bridge_db) == {"": (1, 8), "Album": (2, 5), "Album/CD2": (2, 2), "Album/CD3": (1, 1), "Inny": (2, 2)}
    # The whole scan of the night finds the rest, and nothing in the album to do again.
    night = library.scan("music", "music")
    assert (night["new"], night["updated"], night["missing"]) == (1, 0, 1) and _counts(bridge_db)["Inny"] == (2, 2)
    assert [row["part"] for row in bridge_db.rows("SELECT part FROM catalog_scans ORDER BY id")] == [None, "Album", None]


def test_the_files_of_a_folder_alone_leave_its_folders_as_they_are(library, bridge_db) -> None:
    _change_everywhere(library.root_path("music"))
    report = library.scan("music", "music", part=Part(folders=frozenset({"Album"})))
    assert (report["new"], report["missing"]) == (1, 1)
    assert _shown(bridge_db) == {"Album/01.mp3", "Album/03.mp3", "Album/CD2/01.mp3", "Inny/01.mp3", "Inny/02.mp3", "luzem.mp3"}
    assert _counts(bridge_db) == {"": (1, 6), "Album": (2, 3), "Album/CD2": (1, 1), "Inny": (2, 2)}


def test_a_folder_that_is_gone_takes_only_its_own_with_it(library, bridge_db) -> None:
    root = library.root_path("music")
    for name in ("CD2/01.mp3", "01.mp3", "02.mp3"):
        (root / "Album" / name).unlink()
    (root / "Album" / "CD2").rmdir()
    (root / "Album").rmdir()
    assert library.scan("music", "music", part=Part(whole=frozenset({"Album"})))["missing"] == 3
    assert _shown(bridge_db) == {"Inny/01.mp3", "Inny/02.mp3", "luzem.mp3"} and _counts(bridge_db) == {"": (1, 3), "Inny": (2, 2)}


def test_a_file_carried_from_one_folder_to_another_is_the_same_file(library, bridge_db) -> None:
    root = library.root_path("music")
    number = bridge_db.item_id("Inny/02.mp3")
    (root / "Inny" / "02.mp3").rename(root / "Album" / "CD2" / "09.mp3")
    report = library.scan("music", "music", part=Part(folders=frozenset({"Inny", "Album/CD2"})))
    assert (report["moved"], report["new"], report["missing"]) == (1, 0, 0) and bridge_db.item_id("Album/CD2/09.mp3") == number


@pytest.mark.parametrize("folder", ["..", "../obok", "$RECYCLE.BIN/x", "Album/../Inny"])
def test_no_way_leads_past_the_source_or_into_the_systems_folders(library, bridge_db, folder: str) -> None:
    beside = library.root_path("music").parent / "obok"
    for place in (beside, library.root_path("music") / "$RECYCLE.BIN" / "x"):
        place.mkdir(parents=True, exist_ok=True)
        (place / "obcy.mp3").write_bytes(b"not of this library")
    report = library.scan("music", "music", part=Part(whole=frozenset({folder}), folders=frozenset({folder})))
    assert (report["discovered"], report["missing"]) == (0, 0) and _shown(bridge_db) == set(FILES)


def test_the_place_of_a_disk_that_is_away_is_not_a_folder_somebody_emptied(library, bridge_db) -> None:
    root = library.root_path("music")
    root.rename(root.with_name("odlaczony"))
    root.mkdir()
    try:
        with pytest.raises(CatalogError):
            library.scan("music", "music", part=Part(whole=frozenset({"Album"})))
    finally:
        root.rmdir()
        root.with_name("odlaczony").rename(root)
    assert _shown(bridge_db) == set(FILES)
