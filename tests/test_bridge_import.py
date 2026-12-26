"""Playlists and ratings written to a file and read back, on this server and on another one.

A file from elsewhere names things this library may not have. What it says for certain is taken, what could mean
several titles is asked about, and a number that belongs to somebody else's catalogue means nothing.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import unicodedata

import pytest

SONGS = ["Abba/Arrival/01 - Intro.mp3", "Abba/Arrival/02 - Money.mp3", "Queen/01 - Intro.mp3", "Queen/02 - Radio.mp3", "Loose.mp3"]
MAC = unicodedata.normalize("NFD", "Queen/Łąka, Beyoncé & Žižka.mp3")
SETUP = r"""
$actions = new CatalogActions($db);
$importer = new PlaylistImporter($db, $actions);
$me = identity($db, 'author');
$read = static fn (string $file, string $name = 'plik'): array => $importer->start($me, $file, $name, 'music');
$found = static fn (array $import): array => array_map(static fn (array $e): array => [$e['label'], $e['media_item_id'], $e['matched_by'], $e['state']], $import['entries']);
"""


@pytest.fixture
def library(bridge_db, bridge_library):
    bridge_library.scan("music", "music", [*SONGS, MAC])
    bridge_db.user("author")
    bridge_db.tag("Abba/Arrival/01 - Intro.mp3", title="Intro", artist="Abba")
    bridge_db.tag("Abba/Arrival/02 - Money.mp3", title="Zły\x0btytuł; <b>", artist="Abba")
    bridge_db.tag("Queen/01 - Intro.mp3", title="Intro", artist="Queen")
    bridge_db.tag("Queen/02 - Radio.mp3", title="Radio", artist="Queen")
    bridge_db.execute("UPDATE media_items SET content_fingerprint = IF(relative_path = 'Loose.mp3', NULL, MD5(relative_path))")
    return bridge_db


def _list(bridge_db, *paths: str) -> int:
    owner = bridge_db.value("SELECT id FROM users WHERE username = 'author'")
    made = bridge_db.insert("user_collections", user_id=owner, name="Lista", media_kind="music")
    for place, path in enumerate(paths):
        bridge_db.insert("user_collection_items", collection_id=made, media_item_id=bridge_db.item_id(path), position=place + 1)
    return made


@pytest.mark.parametrize("kind", ["m3u", "xspf"])
def test_a_list_written_here_comes_back_whole_also_after_its_tags_changed(library, bridge_php, kind: str) -> None:
    paths = ["Queen/02 - Radio.mp3", "Loose.mp3", "Abba/Arrival/02 - Money.mp3", "Abba/Arrival/01 - Intro.mp3"]
    made = _list(library, *paths)
    result = bridge_php.run(SETUP + f"""
    $file = $actions->exportCollection($me, {made}, '{kind}')['body'];
    $db->exec("UPDATE media_items SET content_fingerprint = REPEAT('a', 32), title = 'Changed' WHERE relative_path LIKE '%Money.mp3'");
    $import = $read($file);
    out([$found($import), $importer->apply($me, $import['import_id'], ['name' => 'Z powrotem']),
         array_column($db->query("SELECT mi.relative_path FROM user_collection_items uci JOIN media_items mi ON mi.id = uci.media_item_id
                                  WHERE uci.collection_id <> {made} ORDER BY uci.position")->fetchAll(), 'relative_path')]);
    """)
    entries, applied, back = result
    assert sorted(entry[2] for entry in entries) == ["fingerprint", "fingerprint", "item_id", "item_id"]
    assert (applied["written"], applied["duplicates"]) == (4, 0) and back == paths


@pytest.mark.parametrize("mark", ["#TRYHACKX-SOURCE:ms-another\n", ""])
def test_a_number_from_another_catalogue_means_nothing_here(library, bridge_php, mark: str) -> None:
    """A friend's list played whatever had those numbers here, and said that every track had been matched."""
    ids = [library.item_id(path) for path in SONGS]
    lines = [("Queen - Radio", ids[0]), ("Obcy - Nieznany", ids[1]), ("Intro", ids[3]), ("Loose", ids[2])]
    file = "#EXTM3U\n" + mark + "".join(f"#EXTINF:9,{label}\n#TRYHACKX-FINGERPRINT:{'f' * 32}\ntryhackx:item:{number}\n" for label, number in lines)
    result = bridge_php.run(SETUP + f"$import = $read({json.dumps(file)}); out([$found($import), $import['counts']]);")
    found = {label: rest for label, *rest in result[0]}
    assert found == {
        "Queen - Radio": [library.item_id("Queen/02 - Radio.mp3"), "title", "matched"], "Obcy - Nieznany": [None, None, "missing"],
        # Two artists have an "Intro", and the file does not say whose it is.
        "Intro": [None, None, "ambiguous"], "Loose": [library.item_id("Loose.mp3"), "title", "matched"],
    }
    assert result[1] == {"matched": 2, "ambiguous": 1, "missing": 1, "skipped": 0}


def test_a_title_alone_is_a_question_even_when_only_one_artist_has_it(library, bridge_php) -> None:
    result = bridge_php.run(SETUP + r"""$e = $read("#EXTM3U\n#EXTINF:9,Radio\nnie/ma.mp3\n")['entries'][0]; out([$e['state'], array_column($e['candidates'], 'artist')]);""")
    assert result == ["ambiguous", ["Queen"]]


def test_the_tags_tell_two_files_of_one_name_apart(library, bridge_php) -> None:
    file = "#EXTM3U\n#EXTINF:9,Queen - Intro\nC:\\Muzyka\\01 - Intro.mp3\n01 - Intro.mp3\n" + unicodedata.normalize("NFC", MAC) + "\n"
    result = bridge_php.run(SETUP + f"out($found($read({json.dumps(file, ensure_ascii=False)})));")
    assert sorted(result) == sorted([
        ["Queen - Intro", library.item_id("Queen/01 - Intro.mp3"), "file_name", "matched"], ["01 - Intro.mp3", None, None, "ambiguous"],
        ["Łąka, Beyoncé & Žižka.mp3", library.item_id(MAC), "file_name", "matched"],
    ])


def test_a_title_named_twice_is_written_once_and_said(library, bridge_php) -> None:
    result = bridge_php.run(SETUP + r"""
    $import = $read("#EXTM3U\nLoose.mp3\n02 - Radio.mp3\nLoose.mp3\n");
    $answers = [$importer->apply($me, $import['import_id'], []), $importer->apply($me, $import['import_id'], [])];
    out([array_map(static fn (array $a): array => [$a['written'], $a['duplicates']], $answers), $actions->collectionPage($me, $answers[0]['collection_id'])['total']]);
    """)
    assert result == [[[2, 1], [2, 1]], 2]


RATED = {"Abba/Arrival/01 - Intro.mp3": (4.5, 0), "Abba/Arrival/02 - Money.mp3": (None, 1), "Queen/02 - Radio.mp3": (0.5, 1), "Loose.mp3": (3.0, 0)}


@pytest.mark.parametrize(("kind", "separator"), [("csv", "semicolon"), ("csv", "comma"), ("json", "comma")])
def test_ratings_come_back_to_the_same_titles(library, bridge_php, kind: str, separator: str) -> None:
    author = library.value("SELECT id FROM users WHERE username = 'author'")
    for path, (rating, favourite) in RATED.items():
        library.insert("user_ratings", user_id=author, media_item_id=library.item_id(path), rating=rating, favorite=favourite)
    file, counts, foreign = bridge_php.run(SETUP + f"""
    $file = $actions->exportRatings($me, '{kind}', '{separator}')['body'];
    $db->exec('DELETE FROM user_ratings');
    // Its tags were corrected since: only the number still names it.
    $db->exec("UPDATE media_items SET content_fingerprint = REPEAT('b', 32), title = 'Changed' WHERE relative_path LIKE '%Money.mp3'");
    $import = $read($file);
    $importer->apply($me, $import['import_id'], []);
    $elsewhere = $read(str_replace([$actions->installation(), 'Radio'], ['ms-another', 'Obcy'], preg_replace('/[0-9a-f]{{32}}(?=")/', str_repeat('f', 32), $file)));
    out([$file, $import['counts'], array_count_values(array_filter(array_column($elsewhere['entries'], 'matched_by')))]);
    """)
    rows = library.rows("SELECT mi.relative_path, ur.rating, ur.favorite FROM user_ratings ur JOIN media_items mi ON mi.id = ur.media_item_id")
    assert {row["relative_path"]: (row["rating"] and float(row["rating"]), row["favorite"]) for row in rows} == RATED
    assert counts == {"matched": 4, "ambiguous": 0, "missing": 0, "skipped": 0}
    assert foreign == {"title": 2}
    if kind == "csv":
        first, row = file.lstrip("\ufeff").split("\r\n")[:2]
        assert first.count(";" if separator == "semicolon" else ",") == 7 and row.startswith('"')
        assert ('"4,5"' if separator == "semicolon" else '"4.5"') in file


def test_a_long_list_comes_back_whole(library, bridge_php) -> None:
    """Fifty thousand could be written and five thousand read."""
    root = library.value("SELECT id FROM media_roots LIMIT 1")
    paths = [f"Long/{number:05}.mp3" for number in range(6000)]
    with library.connection.cursor() as cursor:
        cursor.executemany("INSERT INTO media_items (root_id, relative_path, path_hash, media_kind, mime_type, title, size_bytes, catalog_status) VALUES (%s, %s, %s, 'audio', 'audio/mpeg', %s, 1, 'ready')",
                           [(root, path, hashlib.sha256(path.encode()).digest(), path[5:10]) for path in paths])
    made = _list(library)
    library.execute("INSERT INTO user_collection_items (collection_id, media_item_id, position) SELECT %s, id, id FROM media_items WHERE relative_path LIKE 'Long/%%'", (made,))
    result = bridge_php.run(SETUP + f"""
    $import = $read($actions->exportCollection($me, {made}, 'm3u')['body']);
    $applied = $importer->apply($me, $import['import_id'], ['name' => 'Długa']);
    out([$import['truncated'], $applied['written'], $actions->collectionPage($me, $applied['collection_id'], 60)['items'][99]['relative_path']]);
    """)
    assert result == [False, 6000, paths[-1]]


def test_a_file_is_sent_packed_and_waits_on_a_list_until_it_is_decided(library, bridge_http) -> None:
    client = bridge_http.client()
    assert client.sign_in("author").status == 200

    def send(body: bytes, **more: object) -> object:
        return client.post("import_start", {"content": base64.b64encode(body).decode(), "source_name": "Wieczór.m3u", "media_kind": "music", **more})

    file = "#EXTM3U\n" + "Loose.mp3\n" * 40000
    sent = send(gzip.compress(file.encode()), packed=True)
    assert sent.status == 200, bridge_http.errors()[-600:]
    assert sent.json["import"]["counts"]["matched"] == 40000
    assert send(gzip.compress(bytes(300 * 1024 * 1024), 1), packed=True).status == 422 and send(b"not packed", packed=True).status == 422
    waiting = client.get("imports").json["imports"]
    assert [(row["source_name"], row["total_entries"]) for row in waiting["pending"]] == [("Wieczór.m3u", 40000)] and waiting["max_bytes"] == 20 * 1024 * 1024
    again = client.get("imports", import_id=waiting["pending"][0]["id"]).json["imports"]
    assert again["counts"]["matched"] == 40000 and len(again["entries"]) == 500
