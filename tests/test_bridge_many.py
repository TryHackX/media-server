"""One thing done to many files at once: a playlist, hearts, a genre. Each says what it really changed, so it can be taken back."""
from __future__ import annotations

import json

import pytest

SONGS = [f"Zespół/Album/{number:02} - Utwór.mp3" for number in range(1, 7)]
FILM = "Film (2001).mkv"


@pytest.fixture
def house(bridge_db, bridge_library, bridge_http):
    bridge_library.scan("music", "music", SONGS)
    bridge_library.scan("movies", "movies", [FILM])
    bridge_db.user("ola", role="admin")
    client = bridge_http.client()
    client.sign_in("ola")
    client.songs = [bridge_db.item_id(path) for path in SONGS]
    client.playlist = client.post("collection_create", {"name": "Wieczór", "media_kind": "music"}).json["id"]
    return client


def _on_list(database, playlist: int) -> list[int]:
    return [row["media_item_id"] for row in database.rows("SELECT media_item_id FROM user_collection_items WHERE collection_id = %s ORDER BY position", (playlist,))]


def _change(client, ids: list[int], included: bool = True) -> list[int]:
    answer = client.post("collection_item", {"collection_id": client.playlist, "media_item_ids": ids, "included": included})
    assert answer.status == 200, answer.json
    return answer.json["changed"]


def test_many_tracks_join_a_list_in_their_order_and_only_what_came_is_taken_back(house, bridge_db) -> None:
    one, two, three, four, five, _six = house.songs
    assert _change(house, [three]) == [three]
    # One is on the list already, one is named twice: neither moves nor comes again.
    assert _change(house, [five, three, one, five, two]) == [five, one, two]
    assert _on_list(bridge_db, house.playlist) == [three, five, one, two]
    assert _change(house, [five, one, two, four], included=False) == [five, one, two]
    assert _on_list(bridge_db, house.playlist) == [three]
    assert _change(house, [three]) == []


def test_what_went_away_since_the_page_was_drawn_is_left_out(house, bridge_db) -> None:
    gone, film = house.songs[1], bridge_db.item_id(FILM)
    bridge_db.execute("UPDATE media_items SET deleted_at = CURRENT_TIMESTAMP(6) WHERE id = %s", (gone,))
    assert _change(house, [*house.songs[:3], film]) == [house.songs[0], house.songs[2]]
    refused = house.post("collection_item", {"collection_id": house.playlist, "media_item_ids": [gone, film]})
    assert (refused.status, refused.json["message"]) == (404, "Plik jest niedostępny.")
    # Off a list goes also what nobody can reach any more.
    bridge_db.insert("user_collection_items", collection_id=house.playlist, media_item_id=gone, position=9)
    assert _change(house, [gone], included=False) == [gone]


def test_a_whole_folder_joins_a_list(house, bridge_db) -> None:
    folder = bridge_db.directory_id("Zespół", "music")
    answer = house.post("collection_item", {"collection_id": house.playlist, "kind": "music", "directory_id": folder})
    assert answer.json["changed"] == house.songs == _on_list(bridge_db, house.playlist)


def test_hearts_are_given_to_many_and_taken_back_from_those_that_got_them(house, bridge_db) -> None:
    loved = house.songs[0]
    assert house.post("rating", {"media_item_id": loved, "rating": 4, "favorite": True}).status == 200
    answer = house.post("favorites", {"media_item_ids": house.songs, "favorite": True})
    assert answer.json["changed"] == house.songs[1:]
    assert house.post("favorites", {"media_item_ids": answer.json["changed"], "favorite": False}).json["changed"] == house.songs[1:]
    assert bridge_db.rows("SELECT media_item_id, rating FROM user_ratings WHERE favorite = 1") == [{"media_item_id": loved, "rating": 4}]


def test_a_genre_is_given_to_many_and_the_other_corrections_stay(house, bridge_db) -> None:
    first, second, third = house.songs[:3]
    assert house.post("metadata", {"media_item_id": first, "title": "Własny tytuł", "genre": "Pop"}).status == 200
    given = house.post("corrections", {"changes": [{"genre": "Rock", "media_item_ids": [first, second, third]}]})
    kept = "SELECT media_item_id AS id, title, genre FROM media_metadata_overrides ORDER BY media_item_id"
    assert [(row["title"], row["genre"]) for row in bridge_db.rows(kept)] == [("Własny tytuł", "Rock"), (None, "Rock"), (None, "Rock")]
    assert given.json["before"] == [{"genre": "Pop", "media_item_ids": [first]}, {"genre": None, "media_item_ids": [second, third]}]
    assert house.post("corrections", {"changes": given.json["before"]}).json["before"] == [{"genre": "Rock", "media_item_ids": [first, second, third]}]
    assert [(row["title"], row["genre"]) for row in bridge_db.rows(kept)] == [("Własny tytuł", "Pop"), (None, None), (None, None)]
    detail = json.loads(bridge_db.value("SELECT details_json FROM audit_log WHERE action = 'media.genre' ORDER BY id LIMIT 1"))
    assert detail == {"items": 3, "genre": "Rock"}


@pytest.mark.parametrize("wrong", [[], ["1"], [0], list(range(1, 1002)), None])
def test_a_list_of_files_that_is_none_is_refused(house, wrong) -> None:
    for action, more in (("favorites", {"favorite": True}), ("collection_item", {"collection_id": house.playlist})):
        assert house.post(action, {"media_item_ids": wrong, **more}).status == 422
    assert house.post("corrections", {"changes": [{"genre": "Rock", "media_item_ids": wrong}]}).status == 422


def test_an_album_is_corrected_at_once_and_put_back_as_it_was(house, bridge_db) -> None:
    """Twelve tracks with the same mistake were twelve forms to fill in."""
    ids = [row["id"] for row in bridge_db.rows("SELECT id FROM media_items WHERE media_kind = 'audio' ORDER BY id LIMIT 3")]
    first, second, third = ids
    own = {"media_item_id": first, "title": "Mój tytuł", "artist": "Kto inny"}
    assert house.post("metadata", own).status == 200

    def words() -> dict[int, tuple]:
        return {row["media_item_id"]: (row["title"], row["artist"], row["album"], row["year"], row["genre"]) for row in bridge_db.rows("SELECT * FROM media_metadata_overrides")}

    given = house.post("corrections", {"changes": [{"artist": "Quill", "year": "1981", "album": "", "media_item_ids": ids}]})
    assert given.status == 200
    assert words() == {first: ("Mój tytuł", "Quill", "", "1981", None), second: (None, "Quill", "", "1981", None), third: (None, "Quill", "", "1981", None)}
    assert sorted((change["artist"] or "", change["media_item_ids"]) for change in given.json["before"]) == [("", [second, third]), ("Kto inny", [first])]
    assert bridge_db.value("SELECT COUNT(*) FROM audit_log WHERE action = 'media.corrections'") == 1

    assert house.post("corrections", {"changes": given.json["before"]}).status == 200
    assert words() == {first: ("Mój tytuł", "Kto inny", None, None, None), second: (None,) * 5, third: (None,) * 5}
    assert [house.post("corrections", {"changes": wrong}).status for wrong in ([{"media_item_ids": ids}], [{"title": "x", "media_item_ids": ids}], [])] == [422] * 3
