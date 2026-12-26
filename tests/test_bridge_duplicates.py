"""Files that lie in the library twice (IndexingStatus::duplicates)."""
from __future__ import annotations


def test_the_same_file_in_two_places_is_named_with_the_room_it_takes(bridge_http, bridge_db, bridge_library) -> None:
    big, small = b"film" * 5000, b"song" * 100
    for root, path, content in (
        ("movies", "Alfa.mkv", big), ("movies", "Stare/Alfa kopia.mkv", big), ("movies", "Zdjete/Alfa.mkv", big), ("movies", "Inny.mkv", big[:-1] + b"x"),
        ("movies", "okladka.jpg", small), ("music", "a.mp3", small), ("music", "b/a.mp3", small), ("music", "c/a.mp3", small),
    ):
        target = bridge_library.root_path(root).joinpath(*path.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    bridge_library.scan("movies", "movies")
    bridge_library.scan("music", "music")
    bridge_db.execute("UPDATE media_items SET deleted_at = CURRENT_TIMESTAMP(6) WHERE relative_path = 'Zdjete/Alfa.mkv'")
    bridge_db.user("owner", role="super_admin")
    client = bridge_http.client()
    assert client.sign_in("owner").status == 200

    found = client.get("admin_duplicates").json["duplicates"]
    assert [(group["size_bytes"], [file["path"] for file in group["files"]]) for group in found["groups"]] == [
        (len(big), ["Alfa.mkv", "Stare/Alfa kopia.mkv"]), (len(small), ["a.mp3", "b/a.mp3", "c/a.mp3"]),
    ]
    assert (found["total"], found["spare_bytes"], found["has_more"]) == (2, len(big) + 2 * len(small), False)
    first = client.get("admin_duplicates", limit=1).json["duplicates"]
    assert first["has_more"] is True and [group["size_bytes"] for group in client.get("admin_duplicates", limit=1, page=2).json["duplicates"]["groups"]] == [len(small)]
