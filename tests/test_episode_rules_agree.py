"""One reading of an episode number, written twice, in ``EpisodeOrder.php`` and ``naming.py``: the same names are put to both."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from media_server.naming import _bare_number, bare_episode_folders, episode_marker

EPISODE_ORDER = Path(__file__).resolve().parents[1] / "integrations" / "php" / "EpisodeOrder.php"

# A file name, the (season, episode) it spells out or None, and the bare number left once the technical description is struck out.
NAMES: list[tuple[str, tuple[int, int] | None, int | None]] = [
    ("Dr.Wolny.S01E02 1080p.AVC.DTS.Lektor PL", (1, 2), None),
    ("1685 [S03E05] - Dar dla Tatarow", (3, 5), None),
    ("The Z-Notes [S03E03]", (3, 3), None),
    ("Show s1.e2", (1, 2), None),
    ("Show S01 E02", (1, 2), None),
    ("Show S01-E02", (1, 2), None),
    ("Show S01_E02", (1, 2), None),
    ("Firefly - 1x02 - The Train Job", (1, 2), None),
    ("Bartek i Tosia - 3x09 - Doktor Bartek", (3, 9), None),
    ("Show 12X103 finale", (12, 103), None),
    ("E01 - Mr Pear [DD 2.0] 10Bit", (0, 1), None),
    ("Pip n Paul Garden Rangers.E30.Hear No Weevil..PL.1080p", (0, 30), None),
    ("Serial.E07.Tytul", (0, 7), None),
    ("Serial Ep 12", (0, 12), None),
    ("Serial Ep.12", (0, 12), None),
    ("Serial Episode 5", (0, 5), None),
    ("Serial Episode  5", (0, 5), None),
    ("Serial E   5", (0, 5), None),
    ("Serial episode-105", (0, 105), None),
    ("Krasnale odc01", (0, 1), None),
    ("Krasnale odc.01", (0, 1), None),
    ("Klan odc. 3021", (0, 3021), None),
    ("Klan odc. 2015", (0, 2015), None),
    ("Odcinek12 - Finał", (0, 12), None),
    ("Odcinek 7 - Powrot", (0, 7), None),
    ("Show S01E1015", (1, 1015), None),
    ("One Piece Ep 1015", (0, 1015), None),
    # Not episodes: a resolution, a codec, a title with a capital E beside digits.
    ("HALL-E 2008 1080p", None, None),
    ("Koncert EP 2019", None, None),
    ("Kodc01", None, None),
    ("Film 1920x1080", None, None),
    ("Film x264 1080p", None, None),
    ("BOLT-E (2008)", None, None),
    ("Ni9ht 1995 1080p", None, None),
    ("Ice Edge (2002)", None, None),
    ("Blue Amber (2006) [1080p] [AVC]", None, None),
    ("Movie S1234E01", None, None),
    # A bare number: read only after years, brackets and the release's own numbers are gone.
    ("03 - Jurodiwyj", None, 3),
    ("305 - Astrokrasnal", None, 305),
    ("Tin Story 2 (1999)", None, 2),
    ("Escape Route 2 Harbor (2018)", None, 2),
    ("1 - Nasze wspolne marzenie (1949)", None, 1),
    ("Film 2019 720p x265 10bit 5.1 640kbps", None, None),
    ("Koncert 2007 [1080p 8 bits] [AVC 10.6 Mbs]", None, None),
    ("12 Angry Men 1957", None, 12),
    ("One Piece - 1015", None, 1015),
    ("Klan 3021", None, 3021),
    ("Serial 1280x720 - 05", None, 5),
    ("Film 1920 x 1080", None, None),
    ("Film 1080 HEVC", None, None),
    ("Tytul bez liczb", None, None),
]


# What a folder holds, and whether its bare numbers are those of episodes.
FOLDERS: dict[str, tuple[list[str], bool]] = {
    "sequels": (["Tin Harbour (1995)", "Tin Harbour 2 (1999)", "Tin Harbour 3 (2010)", "Tin Harbour 4 (2019)"], False),
    "sequels without brackets": (["Szczęki 1975 1080p", "Szczęki 2 1978 1080p", "Szczęki 3 1983 1080p", "Szczęki 4 1987 1080p"], False),
    "an anthology of shorts": ([f"{number} - Krótki film ({1940 + number})" for number in range(1, 9)], False),
    "a cartoon": ([f"{number:02} - Smerfny odcinek" for number in range(1, 9)], True),
    "a cartoon with one dated name": ([*(f"{number:02} - Bajka" for number in range(1, 9)), "09 - Rok 1984"], True),
    "a show that names its years": ([f"Show 2005-2012 - {number}" for number in range(1, 6)], True),
    "a show with its year": ([f"Show (2012) - {number:02}" for number in range(1, 6)], True),
    "a show named with a year": ([f"2012 - {number}" for number in range(1, 6)], True),
    "four digits": ([f"One Piece - {number}" for number in range(1015, 1020)], True),
    "resolutions": (["Film 1280x720", "Inny 1920x1080", "Trzeci 1080", "Czwarty 2160"], False),
    "two numbers": (["Film 1", "Film 2"], False),
    "one episode in two versions": (["Show S01E01 720p", "Show S01E01 1080p", "01 - Show", "02 - Show", "03 - Show"], True),
    "marked episodes": ([f"Krasnale odc{number:02}" for number in range(1, 9)], False),
}


def _php_scheme(folders: list[list[str]]) -> list[str | None]:
    return _php("EpisodeOrder::scheme", folders)


def _php_reading(names: list[str]) -> list[dict[str, object] | None]:
    return _php("EpisodeOrder::parse", names)


def _php(function: str, arguments: list) -> list:
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP nie jest dostępne w PATH")
    environment = os.environ.copy()
    environment["MEDIA_EPISODE_ORDER"] = str(EPISODE_ORDER)
    environment["MEDIA_EPISODE_NAMES"] = json.dumps(arguments)
    result = subprocess.run(
        [
            php, "-r",
            "require getenv('MEDIA_EPISODE_ORDER');"
            f"echo json_encode(array_map(TryHackX\\Media\\Integration\\{function}(...), json_decode(getenv('MEDIA_EPISODE_NAMES'), true)));",
        ],
        capture_output=True, text=True, encoding="utf-8", env=environment, check=True, timeout=60,
    )
    return json.loads(result.stdout)


def test_the_player_and_the_title_queue_read_a_name_the_same_way() -> None:
    # The player is handed the file's name, the queue its stem: the extension must not matter.
    from_php = _php_reading([f"{name}.mkv" for name, _, _ in NAMES])
    for (name, explicit, bare), php in zip(NAMES, from_php, strict=True):
        assert episode_marker(name) == explicit, name
        if explicit is not None:
            assert php == {"season": explicit[0], "episode": explicit[1], "scheme": "explicit"}, name
            continue
        assert _bare_number(name) == bare, name
        if bare is None:
            assert php is None, name
        else:
            assert php == {"season": 0, "episode": bare, "scheme": "bare"}, name


def test_the_player_and_the_title_queue_take_the_same_folders_for_series() -> None:
    from_php = _php_scheme([[f"{name}.mkv" for name in names] for names, _ in FOLDERS.values()])
    for (what, (names, bare)), php in zip(FOLDERS.items(), from_php, strict=True):
        assert bool(bare_episode_folders(f"Folder/{name}.mkv" for name in names)) is bare, what
        assert (php == "bare") is bare, what
    assert from_php[list(FOLDERS).index("marked episodes")] == "explicit"


def test_the_last_of_a_long_season_comes_before_the_next_season() -> None:
    last, first = _php("EpisodeOrder::rank", _php_reading(["Show S01E1015.mkv", "Show S02E01.mkv"]))
    assert last < first


def test_an_extension_that_looks_like_a_number_is_not_one() -> None:
    """`.3gp` and `.m2ts` carry digits; the player strips the extension before it reads a number."""
    names = ["Wakacje.3gp", "Koncert.m2ts", "Bajka 4.3gp"]
    assert _php_reading(names) == [None, None, {"season": 0, "episode": 4, "scheme": "bare"}]
    assert [_bare_number(Path(name).stem) for name in names] == [None, None, 4]
