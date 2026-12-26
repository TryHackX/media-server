"""What a group may take away: rights, limits, kinds of file and packages, over HTTP against MySQL.

Every rule is checked from both sides, and next to a refused download the same file is played:
what is refused is the taking, not the file.
"""
from __future__ import annotations

import json
import time
from urllib.parse import unquote

import pytest
from media_tools import opened

SONGS = ["Abel/01 - Money.mp3", "Abel/02 - Waterhen.mp3", "Abel/03 - Lossless.flac"]
LISTENING = {"can_access_music": 1, "can_access_movies": 1, "can_browse_collections": 1}
TAKING = {"can_download_file": 1, "can_download_selection": 1, "can_download_folder": 1, "can_download_library": 1}


@pytest.fixture
def shelf(bridge_http, bridge_db, bridge_library):
    """``shelf(**rights)`` signs in an account whose group has these rights and nothing else."""
    bridge_library.scan("music", "music", SONGS)
    bridge_library.scan("movies", "movies", ["Alder (1979).mkv"])
    bridge_db.setting("stepup_enabled", "0")

    def signed_in(**rights):
        name = f"account{bridge_db.value('SELECT COUNT(*) FROM users')}"
        bridge_db.user(name, group=bridge_db.group(name, **LISTENING, **rights))
        client = bridge_http.client()
        assert client.sign_in(name).status == 200
        return client

    return signed_in


def _ways(database) -> dict[str, tuple[str, dict]]:
    song, folder = database.item_id(SONGS[0]), database.directory_id("Abel", "music")
    owner = database.user("keeper")
    playlist = database.insert("user_collections", user_id=owner, name="Hers", media_kind="music", is_shared=1)
    database.insert("user_collection_items", collection_id=playlist, media_item_id=song, position=1)
    return {
        "file": ("file", {"media_item_id": song, "inline": False}),
        "selection": ("archive", {"media_item_ids": [song]}),
        "folder": ("directory_archive", {"kind": "music", "directory_id": folder}),
        "library": ("directory_archive", {"kind": "music", "directory_id": database.directory_id("", "music")}),
        "search": ("search_archive", {"kind": "music", "directory_id": folder, "query": "money"}),
        "playlist": ("collection_archive", {"collection_id": playlist}),
    }


def test_a_group_takes_away_only_what_it_was_given(shelf, bridge_db) -> None:
    ways = _ways(bridge_db)
    song = bridge_db.item_id(SONGS[0])
    opened_by = {"can_download_file": {"file"}, "can_download_selection": {"selection", "search"},
                 "can_download_folder": {"folder", "playlist"}, "can_download_library": {"library"}}
    for rights, expected in [({}, set()), (TAKING, set(ways)), *(({right: 1}, given) for right, given in opened_by.items())]:
        client = shelf(**rights)
        taken = {name for name, (action, payload) in ways.items() if client.post(action, payload).status == 200}
        assert taken == expected, rights
        assert client.post("file", {"media_item_id": song, "inline": True}).status == 200, "playing is not downloading"


def test_a_group_with_a_list_of_extensions_gets_those_and_hears_what_was_left_out(shelf, bridge_db) -> None:
    client = shelf(**TAKING, download_extensions="mp3")
    songs = [bridge_db.item_id(path) for path in SONGS]
    assert client.post("file", {"media_item_id": songs[2], "inline": False}).status == 403
    assert client.post("file", {"media_item_id": songs[0], "inline": False}).status == 200
    package = client.post("archive", {"media_item_ids": songs}).json["transfer"]
    assert (package["count"], package["skipped"]) == (2, 1)


def test_the_limit_of_downloads_counts_packages_and_files_alike(shelf, bridge_db) -> None:
    song = bridge_db.item_id(SONGS[0])
    taken = {"media_item_id": song, "inline": False}
    limited = shelf(**TAKING, download_limit=2)
    assert limited.post("archive", {"media_item_ids": [song]}).status == 200
    assert [limited.post("file", taken).status for _ in range(2)] == [200, 429]
    assert limited.post("file", {"media_item_id": song, "inline": True}).status == 200
    bridge_db.setting("download_rate_limit", "1")
    everybody = shelf(**TAKING)
    assert [everybody.post("file", taken).status for _ in range(2)] == [200, 429]


def test_compatibility_mode_is_a_right_and_only_for_films(shelf, bridge_db) -> None:
    film, song = bridge_db.item_id("Alder (1979).mkv"), bridge_db.item_id(SONGS[0])
    assert shelf().post("stereo", {"media_item_id": film}).status == 403
    client = shelf(can_stream_compat=1)
    assert client.post("stereo", {"media_item_id": film}).status == 200
    assert client.post("stereo", {"media_item_id": song}).status == 422


def test_the_list_of_a_large_package_waits_in_the_database(shelf, bridge_db, bridge_library) -> None:
    """Three hundred short names still fit in the address; long ones do not, and the address must stay short."""
    names = [f"Zbiór/{number:03} - {'bardzo długi tytuł ' * 4}.mp3" for number in range(300)]
    bridge_library.scan("music", "music", names)
    client = shelf(**TAKING)
    folder = bridge_db.directory_id("Zbiór", "music")
    package = client.post("directory_archive", {"kind": "music", "directory_id": folder}).json["transfer"]
    assert package["count"] == 300 and len(package["form"]["token"]) < 1024
    stored = bridge_db.rows("SELECT item_count, items_json FROM archive_manifests")
    assert [row["item_count"] for row in stored] == [300] and len(json.loads(stored[0]["items_json"])) == 300


def test_two_downloads_at_the_same_moment_do_not_share_the_last_place(shelf, bridge_db, bridge_php) -> None:
    shelf(**TAKING, download_limit=1)
    name = bridge_db.value("SELECT username FROM users")
    answers = bridge_php.at_once(
        "SELECT id FROM users WHERE username = %s FOR UPDATE", (name,),
        "$gateway = new CatalogTransferGateway($db, $transferKey);"
        "out(attempt(fn () => $gateway->file(identity($db, '%s'), %d, false)['name']));" % (name, bridge_db.item_id(SONGS[0])),
    )
    assert sorted(answer["ok"] for answer in answers) == [False, True]
    assert next(answer["error"] for answer in answers if not answer["ok"]) == "BridgeRateLimitException"
    assert bridge_db.value("SELECT COUNT(*) FROM download_events") == 1


def test_a_backslash_in_a_name_is_part_of_it_and_never_of_the_saved_file(bridge_php) -> None:
    """On Linux "AB\\CD.mp3" is one file, and Windows allows no such character in a name."""
    names = bridge_php.run(r"""
        $name = (new ReflectionMethod(CatalogTransferGateway::class, 'fileName'))->invoke(...);
        out(array_map(static fn (string $path): string => $name(null, $path), ['Rock/AB\CD.mp3', 'Rock/Żółw i ąę.mp3', 'a.mp3', '']));
    """)
    assert names == ["AB_CD.mp3", "Żółw i ąę.mp3", "a.mp3", "media.bin"]


def test_a_ticket_for_a_long_recording_outlives_it(shelf, bridge_db, bridge_php) -> None:
    client, song = shelf(can_download_file=1), bridge_db.item_id(SONGS[0])

    def lasts(inline: bool) -> int:
        now = int(time.time())
        token = unquote(client.post("file", {"media_item_id": song, "inline": inline}).json["transfer"]["url"].rpartition("/")[2])
        return round((opened(token, bridge_php.transfer_key, now, 30).expires_at - now) / 10) * 10

    for minutes, seconds in ((None, 900), (4, 900 + 480), (180, 900 + 21600), (60, 900 + 7200)):
        bridge_db.execute("UPDATE media_items SET duration_ms = %s WHERE id = %s", (minutes and minutes * 60_000, song))
        assert lasts(inline=True) == min(seconds, 21600), minutes
    assert lasts(inline=False) == 300
