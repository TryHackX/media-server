"""Identifiers of media folders."""
from __future__ import annotations

from pathlib import Path

import pytest

from installer.setup_helper import cli as helper_cli
from installer.setup_helper import naming

# -- folder identifiers ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "kind", "expected"),
    [
        (r"E:\Muzyka", "music", "muzyka"),
        (r"E:\Filmy Video", "movies", "filmy_video"),
        (r"D:\Zażółć gęślą jaźń", "mixed", "zazolc_gesla_jazn"),
        ("E:\\", "music", "music"),
        (r"D:\2024 Filmy", "movies", "movies_2024_filmy"),
        (r"D:\映画", "movies", "movies"),
        (r"\\nas\share\Media-Library (new)", "mixed", "media_library_new"),
        # Cut to fit the identifier's length, never ending in a separator.
        ("D:\\" + "bardzo długa nazwa katalogu z muzyką klasyczną", "music", "bardzo_dluga_nazwa_katalogu"),
    ],
)
def test_a_folder_gets_a_readable_legal_identifier(path: str, kind: str, expected: str) -> None:
    chosen = naming.root_id_for(path, kind, set())
    assert chosen == expected and naming.ROOT_ID.fullmatch(chosen)


def test_identifiers_are_unique_and_an_existing_library_keeps_its_own() -> None:
    existing = [{"id": "music", "path": "E:/Muzyka"}, {"id": "movies", "path": r"E:\Filmy Video"}]
    assigned = naming.assign_root_ids(
        [
            {"path": r"e:\muzyka" + "\\", "kind": "music"},          # the same folder, written differently
            {"path": r"F:\Filmy Video", "kind": "movies", "id": "movies"},  # moved with "change path": keeps its id
            {"path": r"G:\Muzyka", "kind": "music"},                 # a second folder with the same name
            {"path": r"H:\Movies", "kind": "movies"},
        ],
        existing,
    )
    assert [entry["id"] for entry in assigned] == ["music", "movies", "muzyka", "movies2"]


def test_a_new_folder_never_inherits_the_catalogue_of_a_removed_one() -> None:
    existing = [{"id": "muzyka", "path": r"E:\Muzyka"}]
    assigned = naming.assign_root_ids([{"path": r"F:\Muzyka", "kind": "music"}], existing)
    assert assigned == [{"id": "muzyka2", "path": r"F:\Muzyka", "kind": "music"}]
    with pytest.raises(ValueError, match="rodzaj"):
        naming.assign_root_ids([{"path": "E:\\x", "kind": "audio"}])


def test_a_library_removed_in_an_earlier_run_keeps_its_identifier_out_of_reach() -> None:
    # "filmy" left the configuration a run ago; the catalogue still has its rows (switched off).
    recorded = [{"id": "filmy", "path": r"E:\Filmy"}]
    assigned = naming.assign_root_ids([{"path": r"F:\Nowe\Filmy", "kind": "movies"}], [], recorded=recorded)
    assert assigned == [{"id": "filmy2", "path": r"F:\Nowe\Filmy", "kind": "movies"}]
    answer = helper_cli.assign_ids({"folders": [{"path": r"F:\Nowe\Filmy", "kind": "movies"}], "existing": [], "recorded": recorded})
    assert [entry["id"] for entry in answer["roots"]] == ["filmy2"]


def test_a_library_added_again_from_the_same_folder_gets_its_identifier_back() -> None:
    """It came back as "muzyka2", an empty library: its ratings stayed with the "muzyka" nobody saw any more."""
    recorded = [{"id": "muzyka", "path": r"E:\Muzyka"}, {"id": "filmy", "path": r"E:\Filmy"}, {"id": "stare", "path": ""}]

    def given(path: str, **options: object) -> str:
        return naming.assign_root_ids([{"path": path, "kind": "music"}], options.pop("existing", []), recorded=recorded, **options)[0]["id"]  # type: ignore[arg-type]

    assert given("e:/muzyka/") == "muzyka"
    assert given(r"F:\Muzyka") == "muzyka2", "another folder of the same name is another library"
    assert given("e:/muzyka", case_sensitive=True) == "muzyka2"
    assert given(r"E:\Muzyka", existing=[{"id": "muzyka", "path": r"G:\Muzyka"}]) == "muzyka2", "the library has moved and lives elsewhere"
    recorded.append({"id": "muzyka2", "path": r"E:\Muzyka"})
    assert given(r"E:\Muzyka") == "muzyka2", "the one used last"


def test_a_link_is_recognised_by_the_folder_it_leads_to(tmp_path: Path) -> None:
    (tmp_path / "disk" / "Muzyka").mkdir(parents=True)
    try:
        (tmp_path / "Muzyka").symlink_to(tmp_path / "disk" / "Muzyka", target_is_directory=True)
    except OSError:
        pytest.skip("Links cannot be made here")
    answer = helper_cli.assign_ids({"folders": [{"path": str(tmp_path / "Muzyka"), "kind": "music"}], "case_sensitive": True,
                                    "recorded": [{"id": "stara", "path": str((tmp_path / "disk" / "Muzyka").resolve())}]})
    assert [entry["id"] for entry in answer["roots"]] == ["stara"]
    assert answer["roots"][0]["path"] == str(tmp_path / "Muzyka")
