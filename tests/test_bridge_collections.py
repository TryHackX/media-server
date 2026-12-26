"""Playlists (CatalogActions) against MySQL: hand-made and rule-based lists, and who may read them.

A rule-based list is one SQL filter read five ways — its page, its count, its
statistics, its cover candidates and its archive — and all five must agree for
every kind of rule. The joins behind them come and go with what the rule
mentions, so each rule is checked through all five.
"""
from __future__ import annotations

import base64
import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_bridge_accounts import _png

MUSIC = [
    "Abba/Arrival/01 - Dancing Queen.mp3",
    "Abba/Arrival/02 - Money.mp3",
    "Abba/Gold/01 - Waterloo.mp3",
    "Cafe/01 - Plain.mp3",
    "Queen/01 - Bohemian.mp3",
    "Queen/02 - Radio Ga Ga.mp3",
]
MOVIES = ["Dune (2021)/Dune (2021).mkv", "Alien (1979).mkv", "Heat (1995).mkv"]

SETUP = r"""
$actions = new CatalogActions($db);
$me = identity($db, 'listener');
$other = identity($db, 'other');
/** One smart list read every way the bridge reads it; all five must describe the same files. */
function readings(CatalogActions $actions, LegacyIdentity $who, int $id): array {
    $page = $actions->collectionPage($who, $id, 1, 100);
    $listed = null;
    foreach ($actions->collections($who, null, 'all', 'all', false) as $row) {
        if ($row['id'] === $id) { $listed = $row; }
    }
    $archive = attempt(fn () => $actions->archiveCollectionItemIds($who, $id));
    return [
        'paths' => array_map(static fn (array $i): string => $i['relative_path'], $page['items']),
        'total' => $page['total'],
        'listed_count' => $listed['item_count'] ?? null,
        'plays' => $listed['total_play_count'] ?? null,
        'items_rating' => [$listed['items_avg_rating'] ?? null, $listed['items_rating_count'] ?? null],
        'covers' => array_column($listed['preview_candidates'] ?? [], 'id'),
        'archive' => $archive['ok'] ? $archive['value'] : [],
        'guest_total' => $actions->guestCollection($who, $id, 500)['total'],
    ];
}
"""


@pytest.fixture
def catalogue(bridge_db, bridge_library):
    bridge_library.scan("music", "music", MUSIC)
    bridge_library.scan("movies", "movies", MOVIES)
    listener = bridge_db.user("listener")
    other = bridge_db.user("other")
    item = bridge_db.item_id
    # listener: two favourites, three ratings; other: one rating, one favourite.
    for path, rating, favourite in (
        ("Abba/Arrival/01 - Dancing Queen.mp3", 5.0, 1),
        ("Abba/Gold/01 - Waterloo.mp3", 3.0, 0),
        ("Queen/01 - Bohemian.mp3", None, 1),
        ("Cafe/01 - Plain.mp3", 1.5, 0),
    ):
        bridge_db.insert("user_ratings", user_id=listener, media_item_id=item(path), rating=rating, favorite=favourite)
    bridge_db.insert("user_ratings", user_id=other, media_item_id=item("Abba/Arrival/01 - Dancing Queen.mp3"),
                     rating=4.0, favorite=0)
    bridge_db.insert("user_ratings", user_id=other, media_item_id=item("Queen/02 - Radio Ga Ga.mp3"),
                     rating=None, favorite=1)
    # plays: listener 3 x Dancing Queen, 1 x Money; other 2 x Money, 5 x Radio Ga Ga (last week).
    for user, path, plays, when in (
        (listener, "Abba/Arrival/01 - Dancing Queen.mp3", 3, "2026-10-01 12:00:00"),
        (listener, "Abba/Arrival/02 - Money.mp3", 1, "2026-10-02 12:00:00"),
        (other, "Abba/Arrival/02 - Money.mp3", 2, "2026-11-05 12:00:00"),
        (other, "Queen/02 - Radio Ga Ga.mp3", 5, "2026-11-06 12:00:00"),
    ):
        bridge_db.insert("playback_stats", user_id=user, media_item_id=item(path), play_count=plays, last_played_at=when)
    for path, plays, when in (
        ("Abba/Arrival/01 - Dancing Queen.mp3", 3, "2026-10-01 12:00:00"),
        ("Abba/Arrival/02 - Money.mp3", 3, "2026-11-05 12:00:00"),
        ("Queen/02 - Radio Ga Ga.mp3", 5, "2026-11-06 12:00:00"),
    ):
        bridge_db.insert("media_play_totals", media_item_id=item(path), play_count=plays, last_played_at=when)
    bridge_db.tag("Abba/Arrival/01 - Dancing Queen.mp3", artist="ABBA", album="Arrival")
    bridge_db.execute("UPDATE media_items SET release_year = 1979 WHERE relative_path = 'Alien (1979).mkv'")
    return bridge_db


RULES = {
    "everything": ({}, MUSIC),
    "favourites": ({"favorite": "yes"}, ["Abba/Arrival/01 - Dancing Queen.mp3", "Queen/01 - Bohemian.mp3"]),
    "not favourites": ({"favorite": "no"}, [
        "Abba/Arrival/02 - Money.mp3", "Abba/Gold/01 - Waterloo.mp3", "Cafe/01 - Plain.mp3", "Queen/02 - Radio Ga Ga.mp3",
    ]),
    "rated": ({"rating_status": "rated"}, [
        "Abba/Arrival/01 - Dancing Queen.mp3", "Abba/Gold/01 - Waterloo.mp3", "Cafe/01 - Plain.mp3",
    ]),
    "unrated": ({"rating_status": "unrated"}, [
        "Abba/Arrival/02 - Money.mp3", "Queen/01 - Bohemian.mp3", "Queen/02 - Radio Ga Ga.mp3",
    ]),
    "own rating from 3": ({"rating_scope": "own", "min_user_rating": 3}, [
        "Abba/Arrival/01 - Dancing Queen.mp3", "Abba/Gold/01 - Waterloo.mp3",
    ]),
    "own rating up to 2 (unrated count as none)": ({"rating_scope": "own", "max_user_rating": 2}, [
        "Abba/Arrival/02 - Money.mp3", "Cafe/01 - Plain.mp3", "Queen/01 - Bohemian.mp3", "Queen/02 - Radio Ga Ga.mp3",
    ]),
    "average from 4": ({"rating_scope": "community", "min_rating": 4}, ["Abba/Arrival/01 - Dancing Queen.mp3"]),
    "average up to 2": ({"rating_scope": "community", "max_rating": 2}, [
        "Abba/Arrival/02 - Money.mp3", "Cafe/01 - Plain.mp3", "Queen/01 - Bohemian.mp3", "Queen/02 - Radio Ga Ga.mp3",
    ]),
    "both ratings": ({"rating_scope": "both", "min_user_rating": 3, "min_rating": 4}, [
        "Abba/Arrival/01 - Dancing Queen.mp3",
    ]),
    "rated by two": ({"min_rating_count": 2}, ["Abba/Arrival/01 - Dancing Queen.mp3"]),
    "rated by at most one": ({"max_rating_count": 1}, [path for path in MUSIC if "Dancing" not in path]),
    "played at all": ({"play_scope": "total", "min_plays": 1}, [
        "Abba/Arrival/01 - Dancing Queen.mp3", "Abba/Arrival/02 - Money.mp3", "Queen/02 - Radio Ga Ga.mp3",
    ]),
    "played at most 3 times": ({"play_scope": "total", "max_plays": 3}, [path for path in MUSIC if "Radio" not in path]),
    "played by me twice": ({"play_scope": "own", "min_plays": 2}, ["Abba/Arrival/01 - Dancing Queen.mp3"]),
    "never played by me": ({"play_scope": "unplayed"}, [
        "Abba/Gold/01 - Waterloo.mp3", "Cafe/01 - Plain.mp3", "Queen/01 - Bohemian.mp3", "Queen/02 - Radio Ga Ga.mp3",
    ]),
    "played by others": ({"play_scope": "others", "min_plays": 1}, [
        "Abba/Arrival/02 - Money.mp3", "Queen/02 - Radio Ga Ga.mp3",
    ]),
    "played by others in November": ({"date_scope": "others", "played_from": "2026-11-01", "played_to": "2026-11-05"}, [
        "Abba/Arrival/02 - Money.mp3",
    ]),
    "played by me in October": ({"date_scope": "own", "played_from": "2026-10-01", "played_to": "2026-10-01"}, [
        "Abba/Arrival/01 - Dancing Queen.mp3",
    ]),
    "played by anyone since November": ({"date_scope": "total", "played_from": "2026-11-01"}, [
        "Abba/Arrival/02 - Money.mp3", "Queen/02 - Radio Ga Ga.mp3",
    ]),
    "by name": ({"query": "abba arrival"}, ["Abba/Arrival/01 - Dancing Queen.mp3", "Abba/Arrival/02 - Money.mp3"]),
    "favourite and played": ({"favorite": "yes", "play_scope": "total", "min_plays": 1}, [
        "Abba/Arrival/01 - Dancing Queen.mp3",
    ]),
}


@pytest.mark.parametrize("name", list(RULES))
def test_a_rule_reads_the_same_through_every_door(catalogue, bridge_php, name: str) -> None:
    rules, expected = RULES[name]
    result = bridge_php.run(SETUP + r"""
    $rules = json_decode('RULES', true) ?: ['favorite' => 'any'];
    $created = $actions->createCollection($me, ['name' => 'Smart', 'media_kind' => 'music', 'rules' => $rules]);
    $changed = $actions->createCollection($me, ['name' => 'Changed', 'media_kind' => 'music', 'rules' => ['query' => 'nothing like it']])['id'];
    $actions->updateCollection($me, ['collection_id' => $changed, 'rules' => $rules]);
    out(readings($actions, $me, $created['id']) + [
        'counted' => $actions->countByRules($me, ['media_kind' => 'music', 'rules' => $rules]), 'changed' => readings($actions, $me, $changed)['paths'],
    ]);
    """.replace("RULES", json.dumps(rules)))
    assert sorted(result["paths"]) == sorted(expected)
    assert result["total"] == len(expected)
    assert result["counted"] == {"count": len(expected)} and result["changed"] == result["paths"]
    assert result["listed_count"] == len(expected)
    assert result["guest_total"] == len(expected)
    expected_ids = sorted(catalogue.item_id(path) for path in expected)
    assert sorted(result["archive"]) == expected_ids
    assert sorted(result["covers"]) == expected_ids[:16]
    plays = {"Abba/Arrival/01 - Dancing Queen.mp3": 3, "Abba/Arrival/02 - Money.mp3": 3, "Queen/02 - Radio Ga Ga.mp3": 5}
    assert result["plays"] == sum(plays.get(path, 0) for path in expected)


def test_rules_are_changed_as_strictly_as_they_are_made(catalogue, bridge_php) -> None:
    result = bridge_php.run(SETUP + r"""
    $make = static fn (LegacyIdentity $who, string $name, ?array $rules): int => $actions->createCollection($who, ['name' => $name, 'media_kind' => 'music', 'rules' => $rules])['id'];
    $change = static fn (int $list, mixed $rules): string => attempt(fn () => $actions->updateCollection($me, ['collection_id' => $list, 'rules' => $rules]))['message'];
    $smart = $make($me, 'Smart', ['favorite' => 'yes']);
    out([
        'backwards' => $change($smart, ['min_rating' => 4, 'max_rating' => 2]),
        'none' => $change($smart, null),
        'by hand' => $change($make($me, 'Picked', null), ['favorite' => 'yes']),
        'of others' => $change($make($other, 'Hers', ['favorite' => 'yes']), ['favorite' => 'no']),
        'kept' => array_column($actions->collections($me, 'music'), 'rules', 'name')['Smart']['favorite'],
    ]);
    """)
    assert result == {
        "backwards": "Minimalna wartość nie może przekraczać maksymalnej.", "none": "Nieprawidłowe reguły playlisty.",
        "by hand": "Nieprawidłowe reguły playlisty.", "of others": "Kolekcja nie istnieje.", "kept": "yes",
    }


def test_film_rules_by_year_and_genre(catalogue, bridge_php) -> None:
    genre = catalogue.value("SELECT id FROM media_genres ORDER BY id LIMIT 1")
    catalogue.insert("media_item_genres", media_item_id=catalogue.item_id("Heat (1995).mkv"), genre_id=genre)
    result = bridge_php.run(SETUP + r"""
    $make = fn (array $rules) => readings($actions, $me, $actions->createCollection($me,
        ['name' => 'Films ' . json_encode($rules), 'media_kind' => 'movies', 'rules' => $rules])['id'])['paths'];
    out(['seventies' => $make(['min_year' => 1970, 'max_year' => 1979]),
         'genre' => $make(['genres' => [GENRE]]),
         'all' => $make(['favorite' => 'any'])]);
    """.replace("GENRE", str(genre)))
    assert result["seventies"] == ["Alien (1979).mkv"]
    assert result["genre"] == ["Heat (1995).mkv"]
    assert sorted(result["all"]) == sorted(MOVIES)


def test_a_hand_made_list_keeps_its_order_and_its_statistics(catalogue, bridge_php) -> None:
    ids = [catalogue.item_id(path) for path in ("Queen/02 - Radio Ga Ga.mp3", "Abba/Arrival/01 - Dancing Queen.mp3",
                                                "Cafe/01 - Plain.mp3")]
    result = bridge_php.run(SETUP + r"""
    $id = $actions->createCollection($me, ['name' => 'Mine', 'media_kind' => 'music'])['id'];
    foreach (IDS as $item) { $actions->setCollectionItems($me, ['collection_id' => $id, 'media_item_id' => $item]); }
    $first = readings($actions, $me, $id);
    $actions->setCollectionItems($me, ['collection_id' => $id, 'media_item_id' => IDS[1], 'included' => false]);
    $by_added = array_column($actions->collectionPage($me, $id, 1, 100, '', 0, 'added_desc')['items'], 'id');
    out(['first' => $first, 'after_removal' => readings($actions, $me, $id)['paths'], 'by_added' => $by_added,
         'film_refused' => attempt(fn () => $actions->setCollectionItems($me, ['collection_id' => $id, 'media_item_id' => FILM])),
         'smart_refused' => attempt(fn () => $actions->setCollectionItems($me, [
             'collection_id' => $actions->createCollection($me, ['name' => 'S', 'media_kind' => 'music', 'rules' => ['favorite' => 'yes']])['id'],
             'media_item_id' => IDS[0]]))]);
    """.replace("IDS", json.dumps(ids)).replace("FILM", str(catalogue.item_id("Alien (1979).mkv"))))
    first = result["first"]
    assert first["paths"] == ["Queen/02 - Radio Ga Ga.mp3", "Abba/Arrival/01 - Dancing Queen.mp3", "Cafe/01 - Plain.mp3"]
    assert first["total"] == 3 and first["listed_count"] == 3 and first["guest_total"] == 3
    assert first["plays"] == 8
    # Three ratings on its tracks: 5 and 4 for one, 1.5 for another.
    assert first["items_rating"] == [3.5, 3]
    assert first["covers"] == ids and first["archive"] == ids
    assert result["after_removal"] == ["Queen/02 - Radio Ga Ga.mp3", "Cafe/01 - Plain.mp3"]
    assert result["by_added"] == [ids[2], ids[0]]
    assert result["film_refused"]["ok"] is False
    assert result["smart_refused"]["error"] == "BridgeRequestException"


def test_added_order_of_a_rule_based_list_is_when_the_file_entered_the_catalogue(catalogue, bridge_php) -> None:
    """Not when it was last scanned: every scan rewrites indexed_at for every file (C-01)."""
    catalogue.execute("UPDATE media_items SET created_at = '2026-01-01 00:00:00', indexed_at = CURRENT_TIMESTAMP(6)")
    newest = catalogue.item_id("Cafe/01 - Plain.mp3")
    newer = catalogue.item_id("Queen/01 - Bohemian.mp3")
    catalogue.execute("UPDATE media_items SET created_at = '2026-11-10 00:00:00' WHERE id = %s", (newest,))
    catalogue.execute("UPDATE media_items SET created_at = '2026-11-01 00:00:00', indexed_at = '2027-01-01' WHERE id = %s", (newer,))
    result = bridge_php.run(SETUP + r"""
    $id = $actions->createCollection($me, ['name' => 'All', 'media_kind' => 'music', 'rules' => ['favorite' => 'any']])['id'];
    out(array_slice(array_column($actions->collectionPage($me, $id, 1, 100, '', 0, 'added_desc')['items'], 'id'), 0, 2));
    """)
    assert result == [newest, newer]


def test_who_may_read_and_change_a_list(catalogue, bridge_php) -> None:
    catalogue.user("nolists", group=catalogue.group("nolists", can_access_music=1))
    catalogue.user("musiconly", group=catalogue.group("musiconly", can_access_music=1, can_create_collections=1,
                                                      can_browse_collections=1))
    result = bridge_php.run(SETUP + r"""
    $private = $actions->createCollection($me, ['name' => 'Private', 'media_kind' => 'music'])['id'];
    $shared = $actions->createCollection($me, ['name' => 'Shared', 'media_kind' => 'music'])['id'];
    $films = $actions->createCollection($me, ['name' => 'Films', 'media_kind' => 'movies'])['id'];
    $actions->setCollectionShared($me, ['collection_id' => $shared, 'shared' => true]);
    $actions->setCollectionShared($me, ['collection_id' => $films, 'shared' => true]);
    $nolists = identity($db, 'nolists');
    $musiconly = identity($db, 'musiconly');
    $names = static fn (array $rows): array => array_column($rows, 'name');
    out([
        'other_reads_private' => attempt(fn () => $actions->collectionPage($other, $private)),
        'other_reads_shared' => attempt(fn () => $actions->collectionPage($other, $shared)['collection']['is_owned']),
        'other_lists_others' => $names($actions->collections($other, null, 'others')),
        'other_lists_mine' => $names($actions->collections($other, null, 'mine')),
        'other_changes_shared' => attempt(fn () => $actions->updateCollection($other, ['collection_id' => $shared, 'name' => 'Stolen'])),
        'other_adds_to_shared' => attempt(fn () => $actions->setCollectionItems($other, ['collection_id' => $shared, 'media_item_id' => ITEM])),
        'other_deletes_shared' => attempt(fn () => $actions->deleteCollection($other, ['collection_id' => $shared])),
        'nolists_creates' => attempt(fn () => $actions->createCollection($nolists, ['name' => 'Nope', 'media_kind' => 'music'])),
        'nolists_browses_others' => attempt(fn () => $actions->collections($nolists, null, 'others')),
        'musiconly_lists_others' => $names($actions->collections($musiconly, null, 'others')),
        'musiconly_reads_films' => attempt(fn () => $actions->collectionPage($musiconly, $films)),
        'musiconly_film_archive' => attempt(fn () => $actions->archiveCollectionItemIds($musiconly, $films)),
        'musiconly_makes_film_list' => attempt(fn () => $actions->createCollection($musiconly, ['name' => 'Filmy', 'media_kind' => 'movies'])),
        'owner_lists' => $names($actions->collections($me, null, 'mine', 'all', true, 'name_asc')),
    ]);
    """.replace("ITEM", str(catalogue.item_id("Cafe/01 - Plain.mp3"))))
    assert result["other_reads_private"]["error"] == "CatalogItemNotFoundException"
    assert result["other_reads_shared"] == {"ok": True, "value": False}
    assert sorted(result["other_lists_others"]) == ["Films", "Shared"]
    assert result["other_lists_mine"] == []
    for key in ("other_changes_shared", "other_adds_to_shared", "other_deletes_shared"):
        assert result[key]["error"] == "CatalogItemNotFoundException", key
    assert result["nolists_creates"]["error"] == "BridgeAuthorizationException"
    assert result["nolists_browses_others"]["error"] == "BridgeAuthorizationException"
    # A group without the film library is shown music lists only, and cannot open a film list by its number.
    assert result["musiconly_lists_others"] == ["Shared"]
    assert result["musiconly_reads_films"]["error"] == "BridgeAuthorizationException"
    assert result["musiconly_film_archive"]["error"] == "BridgeAuthorizationException"
    # Such a list was made, kept its name taken, and could be neither seen nor thrown away.
    assert result["musiconly_makes_film_list"]["error"] == "BridgeAuthorizationException"
    assert result["owner_lists"] == ["Films", "Private", "Shared"]


def test_a_rule_of_words_collects_what_a_search_for_them_finds(catalogue, bridge_library, bridge_php) -> None:
    """The same words found a file in the search and nothing in a list: a dash between them was enough."""
    bridge_library.scan("music", "music", ["Mix/104-atomic_kitten-you_are.mp3", "Mix/Queen - Bohemian Rhapsody.mp3", "Mix/Miłość.mp3"])
    catalogue.tag("Queen/02 - Radio Ga Ga.mp3", artist="Freddie", metadata_json=json.dumps({"audio": {"genre": "Rock", "year": "1984"}}))
    queries = ["Queen Bohemian", "bohemian queen", "104 atomic kitten", "Freddie radio", "rock 1984", "milosc", "nothing at all", "- _"]
    result = bridge_php.run(SETUP + r"""
    $browser = new LibraryBrowser($db);
    $answers = [];
    foreach (json_decode(QUERIES, true) as $place => $query) {
        $list = $actions->createCollection($me, ['name' => "Words {$place}", 'media_kind' => 'music', 'rules' => ['query' => $query]])['id'];
        $paths = static function (array $items): array { $paths = array_column($items, 'relative_path'); sort($paths); return $paths; };
        $answers[] = [$paths($actions->collectionPage($me, $list)['items']), $paths($browser->browse($me, 'music', null, $query, 1, 100)['items'])];
    }
    out($answers);
    """.replace("QUERIES", "'" + json.dumps(queries) + "'"))
    for query, (listed, found) in zip(queries, result, strict=True):
        assert listed == found and (listed != []) == (query != "nothing at all"), query


@pytest.mark.parametrize(("name", "rules", "expected"), [
    ("my rating", {"rating_scope": "own", "min_user_rating": 5}, ["Abba/Arrival/01 - Dancing Queen.mp3"]),
    ("my hearts", {"favorite": "yes"}, ["Abba/Arrival/01 - Dancing Queen.mp3", "Queen/01 - Bohemian.mp3"]),
    ("without my heart", {"favorite": "no"}, ["Abba/Arrival/02 - Money.mp3", "Abba/Gold/01 - Waterloo.mp3", "Cafe/01 - Plain.mp3", "Queen/02 - Radio Ga Ga.mp3"]),
    ("rated by me", {"rating_status": "rated"}, ["Abba/Arrival/01 - Dancing Queen.mp3", "Abba/Gold/01 - Waterloo.mp3", "Cafe/01 - Plain.mp3"]),
    ("not rated by me", {"rating_status": "unrated"}, ["Abba/Arrival/02 - Money.mp3", "Queen/01 - Bohemian.mp3", "Queen/02 - Radio Ga Ga.mp3"]),
    ("my plays", {"play_scope": "own", "min_plays": 1}, ["Abba/Arrival/01 - Dancing Queen.mp3", "Abba/Arrival/02 - Money.mp3"]),
    ("played by others", {"play_scope": "others", "min_plays": 1}, ["Abba/Arrival/02 - Money.mp3", "Queen/02 - Radio Ga Ga.mp3"]),
    ("my dates", {"date_scope": "own", "played_from": "2026-10-02"}, ["Abba/Arrival/02 - Money.mp3"]),
    ("dates of others", {"date_scope": "others", "played_from": "2026-11-06"}, ["Queen/02 - Radio Ga Ga.mp3"]),
])
def test_a_shared_list_shows_everybody_what_its_author_put_on_it(catalogue, bridge_php, name: str, rules: dict, expected: list[str]) -> None:
    """Shared as "my best", it showed whoever opened it their own best under the author's name, and most of them nothing."""
    result = bridge_php.run(SETUP + r"""
    $list = $actions->createCollection($me, ['name' => 'Shared rules', 'media_kind' => 'music', 'rules' => json_decode(RULES, true)])['id'];
    $actions->setCollectionShared($me, ['collection_id' => $list, 'shared' => true]);
    $stars = static fn (LegacyIdentity $who): array => array_column($actions->collectionPage($who, $list)['items'], 'rating', 'relative_path');
    out(['author' => readings($actions, $me, $list), 'reader' => readings($actions, $other, $list), 'stars' => $stars($other)]);
    """.replace("RULES", "'" + json.dumps(rules) + "'"))
    for who in ("author", "reader"):
        read = result[who]
        assert sorted(read["paths"]) == expected and read["paths"] == result["author"]["paths"], f"{name}: {who}"
        assert read["total"] == read["listed_count"] == len(read["archive"]) == read["guest_total"] == len(expected), f"{name}: {who}"
    # The stars on the cards stay the reader's own.
    own = {"Abba/Arrival/01 - Dancing Queen.mp3": 4}
    assert result["stars"] == {path: own.get(path) for path in expected}


def test_an_item_moves_past_one_that_is_not_shown(catalogue, bridge_php) -> None:
    """The file of the middle one was away: "up" changed places with it, the page showed a new order, and the next visit the old one."""
    first, second, last = (catalogue.item_id(path) for path in ("Abba/Gold/01 - Waterloo.mp3", "Abba/Arrival/02 - Money.mp3", "Queen/01 - Bohemian.mp3"))
    result = bridge_php.run(SETUP + r"""
    $list = $actions->createCollection($me, ['name' => 'Four', 'media_kind' => 'music'])['id'];
    foreach ([FIRST, SECOND, HIDDEN, LAST] as $item) { $actions->setCollectionItems($me, ['collection_id' => $list, 'media_item_id' => $item, 'included' => true]); }
    $db->exec('UPDATE media_items SET deleted_at = CURRENT_TIMESTAMP(6) WHERE id = HIDDEN');
    $order = static fn (): array => array_column($actions->collectionPage($me, $list)['items'], 'id');
    $move = static fn (int $item, string $way): ?int => $actions->moveCollectionItem($me, ['collection_id' => $list, 'media_item_id' => $item, 'direction' => $way])['neighbour_id'];
    out([$move(LAST, 'up'), $order(), $move(FIRST, 'up'), $move(SECOND, 'down'), $order(), $move(FIRST, 'down'), $order(),
         attempt(fn () => $actions->moveCollectionItem($other, ['collection_id' => $list, 'media_item_id' => FIRST, 'direction' => 'up']))['error']]);
    """.replace("FIRST", str(first)).replace("SECOND", str(second)).replace("HIDDEN", str(catalogue.item_id("Cafe/01 - Plain.mp3"))).replace("LAST", str(last)))
    assert result == [second, [first, last, second], None, None, [first, last, second], last, [last, first, second], "CatalogItemNotFoundException"]


def test_ones_own_list_can_always_be_hidden_and_thrown_away(catalogue, bridge_php) -> None:
    """A group that lost the right to share left its members' lists in public, and gave them no way back."""
    group = catalogue.group("sharers", can_access_music=1, can_create_collections=1, can_share=1)
    catalogue.user("sharer", group=group)
    result = bridge_php.run(SETUP + r"""
    $list = $actions->createCollection(identity($db, 'sharer'), ['name' => 'Mine', 'media_kind' => 'music'])['id'];
    $share = static fn (bool $shared): array => attempt(fn () => (new CatalogActions($db))->setCollectionShared(identity($db, 'sharer'), ['collection_id' => $list, 'shared' => $shared]));
    $answers = [$share(true)['ok']];
    $db->exec('UPDATE permission_groups SET can_share = 0, can_create_collections = 0 WHERE id = GROUP');
    $answers[] = $share(true)['error'];
    $answers[] = $share(false)['ok'];
    $answers[] = (int) $db->query("SELECT is_shared FROM user_collections WHERE id = {$list}")->fetchColumn();
    $answers[] = attempt(fn () => (new CatalogActions($db))->deleteCollection($other, ['collection_id' => $list]))['error'];
    $answers[] = attempt(fn () => (new CatalogActions($db))->deleteCollection(identity($db, 'sharer'), ['collection_id' => $list]))['ok'];
    out($answers);
    """.replace("GROUP", str(group)))
    assert result == [True, "BridgeAuthorizationException", True, 0, "CatalogItemNotFoundException", True]


def test_a_list_that_changed_moves_up_and_one_that_did_not_stays(catalogue, bridge_php) -> None:
    result = bridge_php.run(SETUP + r"""
    $list = $actions->createCollection($me, ['name' => 'Dated', 'media_kind' => 'music'])['id'];
    $changed = static function (callable $work) use ($db, $list): bool {
        $db->exec("UPDATE user_collections SET updated_at = '2026-01-01 00:00:00' WHERE id = {$list}");
        $work();
        return $db->query("SELECT updated_at > '2026-01-02' FROM user_collections WHERE id = {$list}")->fetchColumn() == 1;
    };
    $set = static fn (bool $included) => $actions->setCollectionItems($me, ['collection_id' => $list, 'media_item_id' => ITEM, 'included' => $included]);
    $picture = PICTURE;
    out([$changed(fn () => $set(true)), $changed(fn () => $set(true)), $changed(fn () => $set(false)), $changed(fn () => $set(false)),
         $changed(fn () => $actions->saveCollectionArtwork($me, ['collection_id' => $list, 'data_url' => $picture])),
         $changed(fn () => $actions->saveCollectionArtwork($me, ['collection_id' => $list, 'data_url' => null]))]);
    """.replace("ITEM", str(catalogue.item_id("Cafe/01 - Plain.mp3"))).replace("PICTURE", "'data:image/png;base64," + base64.b64encode(_png()).decode() + "'"))
    assert result == [True, False, True, False, True, True]


def test_lists_are_ordered_as_a_polish_reader_orders_them(catalogue, bridge_php) -> None:
    names = ["Zimowe", "łagodne", "Lato", "Ściana", "Lista 10", "Lista 2", "Żaglowe", "Szanty", "Źródła", "Ćwiczenia", "Cisza", "Dom"]
    result = bridge_php.run(SETUP + r"""
    foreach (json_decode(NAMES, true) as $name) { $actions->createCollection($me, ['name' => $name, 'media_kind' => 'music']); }
    $by = static fn (string $sort): array => array_column($actions->collections($me, null, 'mine', 'all', true, $sort, null, false), 'name');
    out([$by('name_asc'), $by('name_desc')]);
    """.replace("NAMES", "'" + json.dumps(names) + "'"))
    expected = ["Cisza", "Ćwiczenia", "Dom", "Lato", "Lista 2", "Lista 10", "łagodne", "Szanty", "Ściana", "Zimowe", "Źródła", "Żaglowe"]
    assert result == [expected, expected[::-1]]


def test_two_presses_at_the_same_moment_are_both_kept(bridge_db, bridge_library, bridge_php) -> None:
    """On a weak connection several presses arrive together; the database gave one of each pair up, and the page said it had failed."""
    bridge_library.scan("music", "music", [f"Album/{number:03}.mp3" for number in range(100)])
    bridge_db.user("listener")
    bridge_db.user("other")
    items = [int(row["id"]) for row in bridge_db.rows("SELECT id FROM media_items ORDER BY id")]
    lists = bridge_php.run(SETUP + """
    out(array_map(fn (int $n): int => $actions->createCollection($me, ['name' => "List {$n}", 'media_kind' => 'music'])['id'], range(1, 40)));
    """)
    start = time.time() + 1.5
    script = SETUP + r"""
    $items = ITEMS; $lists = LISTS;
    $wait = static function (float $until): void { while (microtime(true) < $until) { usleep(50); } };
    $failed = 0;
    // A star and a heart for one track, then hearts for two neighbours, then two tracks for one list.
    for ($i = 0; $i < 40; $i++) {
        $wait(START + $i * 0.03);
        try { $actions->rate($me, ['media_item_id' => $items[$i]] + (WHO === 0 ? ['rating' => 4] : ['favorite' => true])); } catch (Throwable) { $failed++; }
        try { $actions->rate($me, ['media_item_id' => $items[50 + (($i * 2 + WHO) % 50)], 'favorite' => true]); } catch (Throwable) { $failed++; }
        try { $actions->setCollectionItems($me, ['collection_id' => $lists[$i], 'media_item_id' => $items[WHO], 'included' => true]); } catch (Throwable) { $failed++; }
    }
    out($failed);
    """.replace("ITEMS", json.dumps(items)).replace("LISTS", json.dumps(lists)).replace("START", repr(start))
    with ThreadPoolExecutor(2) as two:
        assert list(two.map(lambda who: bridge_php.run(script.replace("WHO", str(who))), (0, 1))) == [0, 0]
    marks = bridge_db.rows("SELECT rating, favorite FROM user_ratings WHERE media_item_id <= %s ORDER BY media_item_id", (items[39],))
    assert len(marks) == 40 and all((float(row["rating"] or 0), row["favorite"]) == (4.0, 1) for row in marks)
    places = bridge_db.rows("SELECT collection_id, COUNT(*) AS n, COUNT(DISTINCT position) AS places FROM user_collection_items GROUP BY collection_id")
    assert len(places) == 40 and all((row["n"], row["places"]) == (2, 2) for row in places)


def test_a_second_list_of_the_same_name_is_refused_in_words(catalogue, bridge_php) -> None:
    """The unique key used to answer for us — as a 500 the page explained with a migration (ACC-03)."""
    result = bridge_php.run(SETUP + r"""
    $first = $actions->createCollection($me, ['name' => 'Wieczór', 'media_kind' => 'music'])['id'];
    $second = $actions->createCollection($me, ['name' => 'Inna', 'media_kind' => 'music'])['id'];
    out([
        'same' => attempt(fn () => $actions->createCollection($me, ['name' => 'Wieczór', 'media_kind' => 'music'])),
        'same_other_case' => attempt(fn () => $actions->createCollection($me, ['name' => 'WIECZÓR', 'media_kind' => 'music'])),
        'smart_same' => attempt(fn () => $actions->createCollection($me, ['name' => 'Wieczór', 'media_kind' => 'music', 'rules' => ['favorite' => 'yes']])),
        'other_library' => attempt(fn () => $actions->createCollection($me, ['name' => 'Wieczór', 'media_kind' => 'movies'])['success']),
        'other_account' => attempt(fn () => $actions->createCollection($other, ['name' => 'Wieczór', 'media_kind' => 'music'])['success']),
        'rename_onto' => attempt(fn () => $actions->updateCollection($me, ['collection_id' => $second, 'name' => 'Wieczór'])),
        'rename_itself' => attempt(fn () => $actions->updateCollection($me, ['collection_id' => $first, 'name' => 'Wieczór', 'description' => 'x'])['success']),
    ]);
    """)
    for key in ("same", "same_other_case", "smart_same", "rename_onto"):
        assert result[key]["error"] == "BridgeRequestException", key
        assert result[key]["message"] == "Masz już playlistę o tej nazwie. Wybierz inną nazwę.", key
    assert result["other_library"] == {"ok": True, "value": True}
    assert result["other_account"] == {"ok": True, "value": True}
    assert result["rename_itself"] == {"ok": True, "value": True}


def test_a_film_on_a_playlist_carries_the_same_details_as_in_the_library(catalogue, bridge_php) -> None:
    """The playlist side had its own copy of the projection, and it had fallen behind (C-02)."""
    probe = {"video": {"schema": 2, "container": "matroska,webm", "video_codec": "hevc", "video_bitrate": 12000000,
                       "pixel_format": "yuv420p10le", "color_space": "bt2020nc", "color_transfer": "smpte2084",
                       "audio_tracks": [{"index": 1, "language": "pol"}], "subtitle_tracks": [{"index": 2, "language": "eng"}]}}
    film = catalogue.tag("Heat (1995).mkv", metadata_json=json.dumps(probe), video_height=2160, is_hdr=1)
    result = bridge_php.run(SETUP + r"""
    $browser = new LibraryBrowser($db);
    $id = $actions->createCollection($me, ['name' => 'Films', 'media_kind' => 'movies'])['id'];
    $actions->setCollectionItems($me, ['collection_id' => $id, 'media_item_id' => FILM]);
    $onList = $actions->collectionPage($me, $id)['items'][0];
    $inLibrary = array_values(array_filter($browser->browse($me, 'movies', null)['items'], static fn (array $i): bool => $i['id'] === FILM))[0];
    out(['same' => $onList === $inLibrary, 'probe' => $onList['probe']]);
    """.replace("FILM", str(film)))
    assert result["same"] is True
    assert result["probe"]["audio_tracks"] == [{"index": 1, "language": "pol"}]
    assert result["probe"]["video_bitrate"] == 12000000 and result["probe"]["color_transfer"] == "smpte2084"
    assert result["probe"]["bit_depth"] == 10


def test_years_alone_leave_a_folders_genres_and_its_place_in_the_queue(catalogue, bridge_php) -> None:
    """A decision carrying only years wiped the folder's genres and closed every work as settled (C-04)."""
    catalogue.user("operator", role="admin")
    genre, other_genre = (row["id"] for row in catalogue.rows("SELECT id FROM media_genres ORDER BY id LIMIT 2"))
    film = catalogue.item_id("Dune (2021)/Dune (2021).mkv")
    root_id, subject = (catalogue.row("SELECT root_id, title_subject_hash FROM media_items WHERE id = %s", (film,))[key]
                        for key in ("root_id", "title_subject_hash"))
    lookup = catalogue.insert("media_title_lookups", root_id=root_id, subject_hash=subject, subject_key="Dune",
                              query_title="Dune", status="review")
    catalogue.insert("media_item_genres", media_item_id=film, genre_id=genre)
    result = bridge_php.run(SETUP + r"""
    $operator = identity($db, 'operator');
    $state = fn (): array => [
        (int) $db->query('SELECT release_year FROM media_items WHERE id = FILM')->fetchColumn(),
        array_map('intval', $db->query('SELECT genre_id FROM media_item_genres WHERE media_item_id = FILM ORDER BY genre_id')->fetchAll(PDO::FETCH_COLUMN)),
        $db->query('SELECT status FROM media_title_lookups WHERE id = LOOKUP')->fetchColumn(),
    ];
    $years = $actions->decideTitleLookupFolder($operator, ['folder' => 'Dune (2021)', 'status' => 'review', 'year' => 1984]);
    $afterYears = $state();
    $genres = $actions->decideTitleLookupFolder($operator, ['folder' => 'Dune (2021)', 'status' => 'review', 'genres' => [OTHER]]);
    out(['years' => $years, 'after_years' => $afterYears, 'genres' => $genres, 'after_genres' => $state(),
         'nothing' => attempt(fn () => $actions->decideTitleLookupFolder($operator, ['folder' => 'Dune (2021)', 'status' => 'review'])),
         'not_an_operator' => attempt(fn () => $actions->decideTitleLookupFolder($me, ['folder' => 'Dune (2021)', 'year' => 1984]))]);
    """.replace("FILM", str(film)).replace("LOOKUP", str(lookup)).replace("OTHER", str(other_genre)))
    assert result["years"] == {"success": True, "works": 1, "files": 1, "closed": False}
    assert result["after_years"] == [1984, [genre], "review"]
    assert result["genres"]["closed"] is True
    assert result["after_genres"] == [1984, [other_genre], "matched"]
    assert result["nothing"]["error"] == "BridgeRequestException"
    assert result["not_an_operator"]["error"] == "BridgeAuthorizationException"


def test_a_page_that_needs_names_does_not_wait_for_smart_lists_to_be_counted(bridge_db, bridge_library, bridge_php) -> None:
    """Every smart list reads the whole library; ten of them took over a second before the first card was drawn (M04-11)."""
    bridge_library.scan("music", "music", ["Album/01 Zorza.mp3", "Album/02 Echo.mp3"])
    for name in ("ola", "ala"):
        bridge_db.user(name)
    result = bridge_php.run(r"""
    $actions = new CatalogActions($db);
    $rules = ['query' => 'zorza', 'favorite' => 'any', 'rating_status' => 'all', 'play_scope' => 'total', 'date_scope' => 'any', 'rating_scope' => 'both'];
    foreach (['ola', 'ala'] as $name) {
        $owner = identity($db, $name);
        $smart = $actions->createCollection($owner, ['name' => "Zorze $name", 'media_kind' => 'music', 'rules' => $rules]);
        $manual = $actions->createCollection($owner, ['name' => "Reczna $name", 'media_kind' => 'music']);
        foreach ([$smart['id'], $manual['id']] as $id) { $db->prepare('UPDATE user_collections SET is_shared = 1 WHERE id = ?')->execute([$id]); }
    }
    $db->exec("UPDATE users SET profile_public = 1");
    $ola = identity($db, 'ola');
    $sizes = static fn (array $lists): array => array_column($lists, 'item_count', 'name');
    out(['names' => $sizes($actions->collections($ola, namesOnly: true)), 'counted' => $sizes($actions->collections($ola)),
         'own' => $sizes($actions->account($ola)['collections']), 'ala' => $sizes($actions->account($ola, 'ala')['collections']),
         'odd' => attempt(static fn () => $actions->account($ola, 'a\\la'))['message']]);
    """)
    assert result == {
        "names": {"Zorze ola": None, "Reczna ola": 0}, "counted": {"Zorze ola": 1, "Reczna ola": 0},
        "own": {"Zorze ola": None, "Reczna ola": 0}, "ala": {"Zorze ala": 1, "Reczna ala": 0},
        "odd": "Ten profil nie istnieje albo jest prywatny.",
    }
