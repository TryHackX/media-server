"""Words and covers people give to files (CatalogActions::saveMetadata, saveArtwork): they live in the catalogue and never in the file."""
from __future__ import annotations

import base64
import json
import re

import pytest
from test_bridge_accounts import _png

SETUP = r"""
$actions = new CatalogActions($db);
$browser = new LibraryBrowser($db);
$me = identity($db, 'editor');
$shown = static function (int $id) use ($browser, $me, $db): array {
    $kind = $db->query("SELECT media_kind FROM media_items WHERE id = {$id}")->fetchColumn() === 'audio' ? 'music' : 'movies';
    return array_intersect_key($browser->card($me, $kind, $id)['item'], array_flip(['title', 'artist', 'album', 'year', 'genre', 'artwork_revision']));
};
$own = static fn (int $id): array|false => $db->query("SELECT title, artist, album, year, genre FROM media_metadata_overrides WHERE media_item_id = {$id}")->fetch(PDO::FETCH_ASSOC);
"""


@pytest.fixture
def track(bridge_db, bridge_library) -> int:
    bridge_library.scan("music", "music", ["Album/01 - Plik.mp3"])
    bridge_library.scan("movies", "movies", ["Film/Film (2001).mkv", "Film/zz scan.jpg", "Film/poster.jpg"])
    bridge_db.user("editor", role="admin")
    return bridge_db.tag("Album/01 - Plik.mp3", title="Tytuł", artist="Zły artysta", album="Płyta", metadata_json=json.dumps({"audio": {"year": "1999", "genre": "Rock"}}))


def test_only_what_was_changed_is_kept_and_an_empty_field_is_empty(track: int, bridge_db, bridge_php) -> None:
    """A cleared field stays clear, and a corrected title leaves the other fields to the file."""
    result = bridge_php.run(SETUP + r"""
    $save = static fn (array $changes): array => $actions->saveMetadata($me, $changes + ['media_item_id' => ID])['metadata'];
    $steps = [[$save(['title' => 'Dobry tytuł']), $own(ID)], [$save(['artist' => '  ']), $own(ID)], [$save(['title' => '', 'genre' => 'Jazz']), $own(ID)]];
    $db->exec("UPDATE media_items SET album = 'Poprawiona w pliku' WHERE id = ID");
    $steps[] = [$shown(ID), null];
    $steps[] = [$save(['artist' => null]), $own(ID)];
    $steps[] = [$save(['restore' => true]), $own(ID)];
    out([$steps, attempt(fn () => $save([]))['message']]);
    """.replace("ID", str(track)))
    steps, nothing = result
    file = {"title": "Tytuł", "artist": "Zły artysta", "album": "Płyta", "year": "1999", "genre": "Rock"}
    nobody = dict.fromkeys(file)
    assert steps[0] == [{**file, "title": "Dobry tytuł"}, {**nobody, "title": "Dobry tytuł"}]
    assert steps[1] == [{**file, "title": "Dobry tytuł", "artist": None}, {**nobody, "title": "Dobry tytuł", "artist": ""}]
    # A title cannot be empty: it is the file's again.
    assert steps[2] == [{**file, "artist": None, "genre": "Jazz"}, {**nobody, "artist": "", "genre": "Jazz"}]
    # The tags of the file that nobody corrected here are still read from it.
    assert steps[3][0]["album"] == "Poprawiona w pliku" and steps[3][0]["artist"] is None
    assert steps[4][0]["artist"] == "Zły artysta"
    assert steps[5] == [{**file, "album": "Poprawiona w pliku"}, False]
    assert nothing == "Brak zmian do zapisania."


def test_a_film_takes_a_cover_and_its_address_changes_with_it(track: int, bridge_db, bridge_php) -> None:
    film = bridge_db.item_id("Film/Film (2001).mkv")
    pictures = ["data:image/png;base64," + base64.b64encode(_png(width, 64)).decode() for width in (64, 80)]
    result = bridge_php.run(SETUP + r"""
    $answers = [];
    foreach ([FIRST, SECOND, null] as $picture) {
        $answers[] = [$actions->saveArtwork($me, ['media_item_id' => FILM, 'data_url' => $picture])['artwork_revision'], $shown(FILM)['artwork_revision']];
    }
    out($answers);
    """.replace("FILM", str(film)).replace("FIRST", f"'{pictures[0]}'").replace("SECOND", f"'{pictures[1]}'"))
    first, second, none = result
    assert first[0] == first[1] != second[0] == second[1] and none == [None, None]
    assert re.fullmatch("[0-9A-F]{16}", first[0]) and re.fullmatch("[0-9A-F]{16}", second[0])


def test_a_cover_under_its_own_address_is_kept_and_under_another_is_asked_about(track: int, bridge_db, bridge_http) -> None:
    client = bridge_http.client()
    assert client.sign_in("editor").status == 200
    data = "data:image/png;base64," + base64.b64encode(_png()).decode()
    revision = client.post("artwork", {"media_item_id": track, "data_url": data}).json["artwork_revision"]
    kept, asked = client.get("preview", media_item_id=track, revision=revision), client.get("preview", media_item_id=track)
    assert "immutable" in kept.headers["Cache-Control"] and asked.headers["Cache-Control"] == "private, no-cache"
    assert kept.body == asked.body == _png()


def test_the_poster_of_a_film_stands_first_on_its_folder(track: int, bridge_db, bridge_php) -> None:
    candidates = bridge_php.run(SETUP + r"""
    out($browser->browse($me, 'movies', null, '', 1, 48)['directories'][0]['preview_candidates']);
    """)
    assert [candidate["id"] for candidate in candidates] == [bridge_db.item_id(path) for path in ("Film/poster.jpg", "Film/zz scan.jpg", "Film/Film (2001).mkv")]
