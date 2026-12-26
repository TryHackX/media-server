"""LibraryBrowser against MySQL: what a folder holds, by listing, search, queue and archive.

The library is real folders of empty files catalogued by the real scanner (tests/bridge_harness.py), with names that could leak
between folders: `_` and `%` (LIKE wildcards) and two folders that differ only by an accent (equal to the column's collation).
"""
from __future__ import annotations

import hashlib
import json
import unicodedata

import pytest

MUSIC = [
    "Abel/Arcades/01 - Dancing Quill.mp3",
    "Abel/Arcades/02 - Money.mp3",
    "Abel/Arcades/cover.jpg",
    "Abel/Glow/01 - Waterhen.mp3",
    "Cafe/01 - Plain.mp3",
    "Café/01 - Accent.mp3",
    "Space_Sessions/a_b.mp3",
    "Space Sessions/a b.mp3",
    "100%/percent.mp3",
    "100x/letter.mp3",
    "Loose.mp3",
]
MOVIES = [
    "Dorn (2021)/Dorn (2021).mkv",
    "Dorn (2021)/poster.jpg",
    "Fernway/Fernway - 1x01 - Serenade.mkv",
    "Fernway/Fernway - 1x02 - The Tram Stop.mkv",
    "Fernway/Fernway - 1x03 - Bushwhistle.mkv",
    "Loose Film (1999).mkv",
]

SETUP = r"""
$browser = new LibraryBrowser($db);
$me = identity($db, 'listener');
$titles = static fn (array $items): array => array_map(static fn (array $item): string => $item['relative_path'], $items);
"""


def _paths(bridge_db, ids: list[int]) -> list[str]:
    if not ids:
        return []
    marks = ", ".join(["%s"] * len(ids))
    rows = bridge_db.rows(f"SELECT relative_path FROM media_items WHERE id IN ({marks})", ids)
    # Sorted here, by code point: the database's collation files "Café" with "Cafe".
    return sorted(row["relative_path"] for row in rows)


def _library(bridge_db, bridge_library) -> None:
    bridge_library.scan("music", "music", MUSIC)
    bridge_library.scan("movies", "movies", MOVIES)
    bridge_db.user("listener")


def test_browse_lists_folders_then_the_folders_own_files(bridge_db, bridge_library, bridge_php) -> None:
    _library(bridge_db, bridge_library)
    result = bridge_php.run(SETUP + r"""
    $root = $browser->browse($me, 'music', null);
    $abel = $browser->browse($me, 'music', (int) getenv('ABEL'));
    out(['root_dirs' => array_column($root['directories'], 'name'), 'root_items' => $titles($root['items']),
         'abel_dirs' => array_column($abel['directories'], 'name'), 'abel_items' => $titles($abel['items']),
         'crumbs' => array_column($abel['breadcrumbs'], 'name'),
         'previews' => array_map(static fn (array $d): int => count($d['preview_candidates']), $root['directories'])]);
    """.replace("getenv('ABEL')", str(bridge_db.directory_id("Abel", "music"))))
    assert result["root_dirs"] == ["100%", "100x", "Abel", "Cafe", "Café", "Space Sessions", "Space_Sessions"]
    assert result["root_items"] == ["Loose.mp3"]
    assert result["abel_dirs"] == ["Arcades", "Glow"]
    assert result["abel_items"] == []
    assert result["crumbs"] == ["Music", "Abel"]
    # Every folder card is offered its own tracks as covers, and no neighbour's: one each,
    # and Abel's three with the cover picture that is the folder's own preview.
    assert result["previews"] == [1, 1, 4, 1, 1, 1, 1]


def test_a_folders_queue_archive_and_search_stay_inside_it(bridge_db, bridge_library, bridge_php) -> None:
    """`Cafe` is not `Café`, `Space_Sessions` is not `Space Sessions`, `100%` is not `100x`."""
    _library(bridge_db, bridge_library)
    folders = {name: bridge_db.directory_id(name, "music") for name in
               ("Cafe", "Café", "Space_Sessions", "Space Sessions", "100%", "100x", "Abel")}
    result = bridge_php.run(SETUP + r"""
    $folders = json_decode((string) getenv('FOLDERS'), true);
    $answer = [];
    foreach ($folders as $name => $id) {
        $queue = (new PlayQueue($db))->queue($me, 'music', $id);
        $shuffled = (new PlayQueue($db))->queue($me, 'music', $id, shuffleMode: 'current', shuffleSeed: 'seed1234');
        $answer[$name] = [
            'queue' => $titles($queue['items']), 'total' => $queue['total'],
            'shuffled' => count($shuffled['items']),
            'archive' => (new ArchiveSelection($db))->archiveItemIds('music', $id),
            'previews' => array_column($browser->browse($me, 'music', $id)['directory']['preview_candidates'], 'id'),
            'filtered' => $titles($browser->browse($me, 'music', $id, '', 1, 48, 'title_asc', '', ['format' => 'mp3'])['items']),
            'searched' => $titles($browser->browse($me, 'music', $id, 'mp3')['items']),
        ];
    }
    out($answer);
    """.replace("getenv('FOLDERS')", "'" + json.dumps(folders).replace("\\", "\\\\").replace("'", "\\'") + "'"))

    expected = {
        "Cafe": ["Cafe/01 - Plain.mp3"],
        "Café": ["Café/01 - Accent.mp3"],
        "Space_Sessions": ["Space_Sessions/a_b.mp3"],
        "Space Sessions": ["Space Sessions/a b.mp3"],
        "100%": ["100%/percent.mp3"],
        "100x": ["100x/letter.mp3"],
        "Abel": ["Abel/Arcades/01 - Dancing Quill.mp3", "Abel/Arcades/02 - Money.mp3", "Abel/Glow/01 - Waterhen.mp3"],
    }
    for name, paths in expected.items():
        answer = result[name]
        assert answer["queue"] == paths, name
        assert answer["total"] == len(paths), name
        assert answer["shuffled"] == len(paths), name
        assert sorted(answer["filtered"]) == paths, name
        assert sorted(answer["searched"]) == paths, name
        # Cover candidates: the folder's tracks (and its own picture, where it has one).
        assert [path for path in _paths(bridge_db, answer["previews"]) if path.endswith(".mp3")] == paths, name
        archived = _paths(bridge_db, answer["archive"])
        # The archive takes every catalogued file of the folder, the cover included.
        assert [path for path in archived if path.endswith(".mp3")] == paths, name
    assert "Abel/Arcades/cover.jpg" in _paths(bridge_db, result["Abel"]["archive"])


ALBUM = [
    # Catalogued last disc first, and inside a folder in whatever order the disk gave them.
    "Album/CD2/02 - Koda.flac", "Album/CD2/01 - Wstęp.mp3", "Album/CD1/03 - Echo.mp3", "Album/CD1/01 - Zorza.flac",
    "Album/CD1/02 - Afisz.mp3", "Album/b - Dodatek.mp3", "Album/a - Zapowiedź.flac", "Album/okładka.jpg", "Inne/Obcy.mp3",
]


def test_a_queue_plays_what_the_page_shows_in_the_order_it_shows_it(bridge_db, bridge_library, bridge_php) -> None:
    for path in ALBUM:
        bridge_library.scan("music", "music", [path])
    listener = bridge_db.user("listener")
    titles = {"Album/a - Zapowiedź.flac": "Zapowiedź", "Album/b - Dodatek.mp3": "Dodatek", "Album/CD1/01 - Zorza.flac": "Zorza",
              "Album/CD1/02 - Afisz.mp3": "Afisz", "Album/CD1/03 - Echo.mp3": "Echo", "Album/CD2/01 - Wstęp.mp3": "Wstęp",
              "Album/CD2/02 - Koda.flac": "Koda"}
    for path, title in titles.items():
        bridge_db.tag(path, title=title, duration_ms=1000 * len(path))
    for path, rating in {"Album/CD1/03 - Echo.mp3": 5.0, "Album/a - Zapowiedź.flac": 4.0, "Album/CD2/01 - Wstęp.mp3": 4.0}.items():
        bridge_db.insert("user_ratings", user_id=listener, media_item_id=bridge_db.item_id(path), rating=rating)
    bridge_db.insert("media_play_totals", media_item_id=bridge_db.item_id("Album/CD2/02 - Koda.flac"), play_count=7)
    result = bridge_php.run(SETUP + r"""
    $audio = static fn (array $items): array => array_values(array_filter($titles($items), static fn (string $p): bool => !str_ends_with($p, '.jpg')));
    $queue = static fn (mixed ...$how): array => $titles((new PlayQueue($db))->queue($me, 'music', ALBUM, ...$how)['items']);
    $seen = static fn (string $sort, string $query, array $filters): array =>
        [$audio($browser->browse($me, 'music', ALBUM, $query, 1, 48, $sort, 'seed1234', $filters)['items']),
         $queue(query: $query, filters: $filters, sort: $sort)];
    $answer = ['folder' => $queue(), 'by_title' => $queue(sort: 'title_asc')];
    foreach (LibraryBrowser::SORTS as $sort) {
        $answer['flat'][$sort] = [$seen($sort, '', ['quality' => 'lossless']), $seen($sort, 'o', []), $seen($sort, 'o', ['format' => 'mp3'])];
    }
    $answer['zip'] = (new ArchiveSelection($db))->archiveSearchItemIds('music', ALBUM, '', ['format' => 'flac']);
    $answer['nothing'] = attempt(fn () => (new ArchiveSelection($db))->archiveSearchItemIds('music', ALBUM, ''));
    out($answer);
    """.replace("ALBUM", str(bridge_db.directory_id("Album", "music"))))
    discs = ["Album/CD1/01 - Zorza.flac", "Album/CD1/02 - Afisz.mp3", "Album/CD1/03 - Echo.mp3",
             "Album/CD2/01 - Wstęp.mp3", "Album/CD2/02 - Koda.flac"]
    # The subfolders stand above the folder's own files on the page, and play before them.
    assert result["folder"] == [*discs, "Album/a - Zapowiedź.flac", "Album/b - Dodatek.mp3"]
    assert result["by_title"] == [*discs, "Album/b - Dodatek.mp3", "Album/a - Zapowiedź.flac"]
    for sort, views in result["flat"].items():
        for listed, queued in views:
            assert len(listed) > 1 and queued == listed, sort
    assert _paths(bridge_db, result["zip"]) == sorted(path for path in ALBUM if path.endswith(".flac"))
    assert result["nothing"]["ok"] is False


def test_a_queue_is_paged_from_any_track_without_a_gap_or_a_repeat(bridge_db, bridge_library, bridge_php) -> None:
    paths = [f"Lista/{number:02} - Utwór.mp3" for number in range(1, 41)]
    bridge_library.scan("music", "music", [*reversed(paths), "Obok/Inny.mp3"])
    bridge_db.user("listener")
    result = bridge_php.run(SETUP + r"""
    $answer = [];
    foreach ([['off', ''], ['current', 'seed1234'], ['folders', 'seed1234'], ['all', 'seed1234']] as [$mode, $seed]) {
        $window = static fn (int $offset, ?int $around = null): array =>
            (new PlayQueue($db))->queue($me, 'music', LISTA, $offset, 9, $around, shuffleMode: $mode, shuffleSeed: $seed);
        $all = [];
        for ($offset = 0, $more = true; $more; $offset += 9) {
            $page = $window($offset);
            $all = [...$all, ...$titles($page['items'])];
            $more = $page['has_more'];
        }
        $middle = $window(0, TRACK);
        $answer[$mode] = ['all' => $all, 'total' => $middle['total'], 'offset' => $middle['offset'], 'window' => $titles($middle['items']),
                          'last' => $window(0, (int) end($page['items'])['id'])['offset'], 'gone' => $window(5, 999999)['offset']];
    }
    out($answer);
    """.replace("LISTA", str(bridge_db.directory_id("Lista", "music"))).replace("TRACK", str(bridge_db.item_id(paths[24]))))
    for mode, answer in result.items():
        count = 41 if mode == "all" else 40
        assert answer["total"] == count and len(answer["all"]) == len(set(answer["all"])) == count, mode
        assert answer["window"] == answer["all"][answer["offset"]:answer["offset"] + 9], mode
        assert paths[24] in answer["window"], mode
        assert answer["last"] == count - 9 and answer["gone"] == 5, mode
    assert result["off"]["all"] == paths and result["off"]["offset"] == 21
    assert result["current"]["all"] != paths


def test_the_root_reaches_the_whole_library_and_a_search_archive_follows_matching_folders(
    bridge_db, bridge_library, bridge_php
) -> None:
    _library(bridge_db, bridge_library)
    root = bridge_db.directory_id("", "music")
    result = bridge_php.run(SETUP + r"""
    $root = (int) getenv('ROOT');
    $queue = (new PlayQueue($db))->queue($me, 'music', $root);
    out(['queue' => count($queue['items']), 'total' => $queue['total'],
         'scope' => [(new LibraryFolders($db))->directoryScope('music', $root), (new LibraryFolders($db))->directoryScope('music', (int) getenv('ABEL'))],
         'search_arcades' => (new ArchiveSelection($db))->archiveSearchItemIds('music', $root, 'arcades'),
         'search_cafe' => (new ArchiveSelection($db))->archiveSearchItemIds('music', $root, 'cafe'),
         'search_none' => attempt(fn () => (new ArchiveSelection($db))->archiveSearchItemIds('music', $root, 'no such thing'))]);
    """.replace("getenv('ROOT')", str(root)).replace("getenv('ABEL')", str(bridge_db.directory_id("Abel", "music"))))
    assert result["queue"] == 10 and result["total"] == 10
    assert result["scope"] == ["library", "folder"]
    assert _paths(bridge_db, result["search_arcades"]) == [
        "Abel/Arcades/01 - Dancing Quill.mp3", "Abel/Arcades/02 - Money.mp3", "Abel/Arcades/cover.jpg",
    ]
    # A search is a search: it folds accents the way the listing's search box does,
    # so both cafés answer — but each folder brings only its own files.
    assert _paths(bridge_db, result["search_cafe"]) == ["Cafe/01 - Plain.mp3", "Café/01 - Accent.mp3"]
    assert result["search_none"]["error"] == "BridgeRequestException"


def test_a_library_the_group_cannot_open_is_refused_everywhere(bridge_db, bridge_library, bridge_php) -> None:
    _library(bridge_db, bridge_library)
    bridge_db.user("musiconly", group=bridge_db.group("musiconly", can_access_music=1, can_download_file=1))
    film = bridge_db.item_id("Dorn (2021)/Dorn (2021).mkv")
    track = bridge_db.item_id("Loose.mp3")
    result = bridge_php.run(r"""
    $actions = new CatalogActions($db);
    $gateway = new CatalogTransferGateway($db, $transferKey);
    $me = identity($db, 'musiconly');
    out([
        'browse_movies' => attempt(fn () => $actions->assertLibraryAccess($me, 'movies')),
        'browse_music' => attempt(fn () => $actions->assertLibraryAccess($me, 'music')),
        'libraries' => $actions->accessibleLibraries($me),
        'rate_film' => attempt(fn () => $actions->rate($me, ['media_item_id' => FILM, 'favorite' => true])),
        'play_film' => attempt(fn () => $actions->playback($me, ['media_item_id' => FILM, 'event' => 'start'])),
        'file_film' => attempt(fn () => $gateway->file($me, FILM, true)),
        'thumb_film' => attempt(fn () => $gateway->thumbnail($me, FILM)),
        'file_track' => attempt(fn () => $gateway->file($me, TRACK, true)['media_kind']),
        'archive_mixed' => attempt(fn () => $gateway->archive($me, [TRACK, FILM])),
    ]);
    """.replace("FILM", str(film)).replace("TRACK", str(track)))
    assert result["browse_movies"]["error"] == "BridgeAuthorizationException"
    assert result["browse_music"]["ok"] is True
    assert result["libraries"] == {"music": True, "movies": False}
    for key in ("rate_film", "play_film", "file_film", "thumb_film", "archive_mixed"):
        assert result[key]["ok"] is False, key
    assert result["file_track"] == {"ok": True, "value": "audio"}


def test_a_picture_may_be_read_for_days_a_film_for_hours_and_everything_else_for_minutes(bridge_db, bridge_library, bridge_php) -> None:
    _library(bridge_db, bridge_library)
    result = bridge_php.run(r"""
    $gateway = new CatalogTransferGateway($db, $transferKey);
    $me = identity($db, 'listener');
    $hours = static function (array $transfer) use ($transferKey): int {
        $raw = base64_decode(strtr(substr(basename($transfer['url']), 3), '-_', '+/'));
        $grant = json_decode(openssl_decrypt(substr($raw, 12, -16), 'aes-256-gcm', base64_decode(strtr($transferKey, '-_', '+/')),
            OPENSSL_RAW_DATA, substr($raw, 0, 12), substr($raw, -16), 'tryhackx-media-transfer:v1'), true);
        return $grant['exp'] - $grant['iat'];
    };
    out([
        'film' => $hours($gateway->file($me, FILM, true)),
        'film_compatible' => $hours($gateway->stereo($me, FILM)),
        'track' => $hours($gateway->file($me, TRACK, true)),
        'picture' => $hours(['url' => $gateway->thumbnail($me, FILM)]),
        'download' => $hours($gateway->file($me, FILM, false)),
    ]);
    """.replace("FILM", str(bridge_db.item_id("Dorn (2021)/Dorn (2021).mkv"))).replace("TRACK", str(bridge_db.item_id("Loose.mp3"))))
    assert result == {"film": 21600, "film_compatible": 21600, "track": 900, "picture": 172800, "download": 300}


def test_folder_ratings_and_the_orders_built_on_them(bridge_db, bridge_library, bridge_php) -> None:
    """A folder's rating and plays are those of everything below it, for music and for films alike."""
    _library(bridge_db, bridge_library)
    listener = bridge_db.value("SELECT id FROM users WHERE username = 'listener'")
    other = bridge_db.user("other")
    ratings = {
        "Abel/Arcades/01 - Dancing Quill.mp3": [(listener, 5.0), (other, 4.0)],
        "Abel/Glow/01 - Waterhen.mp3": [(listener, 3.0)],
        "Cafe/01 - Plain.mp3": [(listener, 2.0)],
        "Dorn (2021)/Dorn (2021).mkv": [(other, 4.5)],
    }
    for path, votes in ratings.items():
        for user, rating in votes:
            bridge_db.insert("user_ratings", user_id=user, media_item_id=bridge_db.item_id(path), rating=rating)
    # A favourite without stars is not a rating.
    bridge_db.insert("user_ratings", user_id=other, media_item_id=bridge_db.item_id("Café/01 - Accent.mp3"), favorite=1)
    for path, plays in {"Space_Sessions/a_b.mp3": 7, "Abel/Arcades/02 - Money.mp3": 2,
                        "Abel/Glow/01 - Waterhen.mp3": 3, "Fernway/Fernway - 1x02 - The Tram Stop.mkv": 4}.items():
        bridge_db.insert("media_play_totals", media_item_id=bridge_db.item_id(path), play_count=plays)

    result = bridge_php.run(SETUP + r"""
    $card = static fn (array $d): array => [$d['name'], $d['avg_rating'], $d['rating_count']];
    $names = static fn (array $listing): array => array_column($listing['directories'], 'name');
    $abel = (int) getenv('ABEL');
    out([
        'music' => array_map($card, $browser->browse($me, 'music', null)['directories']),
        'abel' => array_map($card, $browser->browse($me, 'music', $abel)['directories']),
        'abel_itself' => $card($browser->browse($me, 'music', $abel)['directory']),
        'movies' => array_map($card, $browser->browse($me, 'movies', null)['directories']),
        'by_rating' => $names($browser->browse($me, 'music', null, '', 1, 48, 'rating_desc')),
        'by_rating_count' => $names($browser->browse($me, 'music', null, '', 1, 48, 'rating_count_desc')),
        'by_plays' => $names($browser->browse($me, 'music', null, '', 1, 48, 'plays_desc')),
        'by_plays_page_2' => $names($browser->browse($me, 'music', null, '', 2, 3, 'plays_desc')),
        'by_plays_in_abel' => $names($browser->browse($me, 'music', $abel, '', 1, 48, 'plays_desc')),
        'movies_by_plays' => $names($browser->browse($me, 'movies', null, '', 1, 48, 'plays_desc')),
        'movies_by_rating' => $names($browser->browse($me, 'movies', null, '', 1, 48, 'rating_desc')),
        'searched_by_rating' => $names($browser->browse($me, 'music', null, 'a', 1, 48, 'rating_desc')),
    ]);
    """.replace("getenv('ABEL')", str(bridge_db.directory_id("Abel", "music"))))

    assert result["music"] == [
        ["100%", 0, 0], ["100x", 0, 0], ["Abel", 4, 3], ["Cafe", 2, 1], ["Café", 0, 0],
        ["Space Sessions", 0, 0], ["Space_Sessions", 0, 0],
    ]
    assert result["abel"] == [["Arcades", 4.5, 2], ["Glow", 3, 1]]
    assert result["abel_itself"] == ["Abel", 4, 3]
    # Film folders carry their films' ratings.
    assert result["movies"] == [["Dorn (2021)", 4.5, 1], ["Fernway", 0, 0]]
    assert result["by_rating"] == ["Abel", "Cafe", "100%", "100x", "Café", "Space Sessions", "Space_Sessions"]
    assert result["by_rating_count"] == ["Abel", "Cafe", "100%", "100x", "Café", "Space Sessions", "Space_Sessions"]
    assert result["by_plays"] == ["Space_Sessions", "Abel", "100%", "100x", "Cafe", "Café", "Space Sessions"]
    assert result["by_plays_page_2"] == ["100x", "Cafe", "Café"]
    assert result["by_plays_in_abel"] == ["Glow", "Arcades"]
    assert result["movies_by_plays"] == ["Fernway", "Dorn (2021)"]
    assert result["movies_by_rating"] == ["Dorn (2021)", "Fernway"]
    # A search lists matching folders from every depth; each still carries its own subtree's rating.
    assert result["searched_by_rating"][:4] == ["Arcades", "Abel", "Glow", "Cafe"]


def test_search_finds_a_file_by_name_path_tags_and_corrected_tags(bridge_db, bridge_library, bridge_php) -> None:
    _library(bridge_db, bridge_library)
    bridge_db.tag(
        "Loose.mp3", title="Boatsman Raincoat", artist="Quill", album="A Night at the Depot",
        metadata_json=json.dumps({"audio": {"genre": "Rock", "year": "1975"}}),
    )
    corrected = bridge_db.item_id("Cafe/01 - Plain.mp3")
    bridge_db.insert("media_metadata_overrides", media_item_id=corrected, title="Poprawiony Tytuł", artist="Ktoś")
    queries = ["boatsman", "quill depot", "depot quill", "rock", "1975", "dancing quill", "space sessions", "space_sessions",
               "poprawiony", "ktoś", "plain", "accent", "100%", "nothing like this", "BOATSMAN  raincoat"]
    result = bridge_php.run(SETUP + r"""
    $answers = [];
    foreach (json_decode((string) getenv('QUERIES'), true) as $query) {
        $listing = $browser->browse($me, 'music', null, $query);
        $answers[$query] = ['items' => $titles($listing['items']), 'queue' => (new PlayQueue($db))->queue($me, 'music', ROOT, query: $query)['total']];
    }
    out($answers);
    """.replace("getenv('QUERIES')", "'" + json.dumps(queries) + "'").replace("ROOT", str(bridge_db.directory_id("", "music"))))
    expected = {
        "boatsman": ["Loose.mp3"],
        "quill depot": ["Loose.mp3"],
        "depot quill": ["Loose.mp3"],
        "rock": ["Loose.mp3"],
        "1975": ["Loose.mp3"],
        "dancing quill": ["Abel/Arcades/01 - Dancing Quill.mp3"],
        "space sessions": ["Space Sessions/a b.mp3", "Space_Sessions/a_b.mp3"],
        "space_sessions": ["Space Sessions/a b.mp3", "Space_Sessions/a_b.mp3"],
        "poprawiony": ["Cafe/01 - Plain.mp3"],
        "ktoś": ["Cafe/01 - Plain.mp3"],
        # Found by what the file itself says too, not only by the correction.
        "plain": ["Cafe/01 - Plain.mp3"],
        "accent": ["Café/01 - Accent.mp3"],
        "100%": ["100%/percent.mp3"],
        "nothing like this": [],
        "BOATSMAN  raincoat": ["Loose.mp3"],
    }
    for query, paths in expected.items():
        assert sorted(result[query]["items"]) == paths, query
        assert result[query]["queue"] == len(paths), query


def test_a_track_comes_with_how_loud_it_is(bridge_db, bridge_library, bridge_php) -> None:
    """The file's own word stands before what was measured (loudness.py), and nothing is said of a track nobody knows it of."""
    _library(bridge_db, bridge_library)
    bridge_db.tag("Loose.mp3", metadata_json=json.dumps({"audio": {"gain": -7.5}}), loudness_gain=3)
    bridge_db.tag("Cafe/01 - Plain.mp3", loudness_gain=-11.25)
    result = bridge_php.run(SETUP + r"""
    $gains = static fn (array $items): array => array_map(static fn (array $item): ?float => $item['gain'], $items);
    out([$gains($browser->browse($me, 'music', null, 'loose')['items']), $gains((new PlayQueue($db))->queue($me, 'music', CAFE)['items']), $gains((new PlayQueue($db))->queue($me, 'music', CAFE2)['items'])]);
    """.replace("CAFE2", str(bridge_db.directory_id("Café", "music"))).replace("CAFE", str(bridge_db.directory_id("Cafe", "music"))))
    assert result == [[-7.5], [-11.25], [None]]


def test_a_search_says_how_much_it_found_however_it_is_paged(bridge_db, bridge_library, bridge_php) -> None:
    """The toolbar showed the size of the whole folder beside what a search found in it."""
    _library(bridge_db, bridge_library)
    result = bridge_php.run(SETUP + r"""
    $answers = [];
    foreach ([['', []], ['abel', []], ['loose', []], ['', ['format' => 'mp3']], ['abel', ['format' => 'mp3']], ['nothing like this', []]] as [$query, $filters]) {
        $found = $listed = [];
        foreach ([48, 2] as $limit) {
            $count = 0;
            for ($page = 1; ; $page++) {
                $part = $browser->browse($me, 'music', null, $query, $page, $limit, 'title_asc', '', $filters);
                $count += count($part['directories']) + count($part['items']);
                $found[] = $part['found'];
                if (!$part['has_more']) {
                    break;
                }
            }
            $listed[] = $count;
        }
        $answers[] = [$found, $listed];
    }
    out($answers);
    """)
    plain, *narrowed = result
    assert set(plain[0]) == {None}
    for found, listed in narrowed:
        assert listed[0] == listed[1]
        # Said with the first part of each listing, and not again.
        assert [count for count in found if count is not None] == listed, (found, listed)
    assert [listed[0] for _, listed in narrowed] == [7, 1, 10, 3, 0]


def test_filter_options_are_counted_from_the_catalogue_and_remembered_until_the_next_scan(
    bridge_db, bridge_library, bridge_php
) -> None:
    _library(bridge_db, bridge_library)
    bridge_db.tag("Dorn (2021)/Dorn (2021).mkv", video_width=3840, video_height=2160, video_codec="hevc", audio_codec="eac3", is_hdr=1)
    for episode in ("1x01 - Serenade", "1x02 - The Tram Stop", "1x03 - Bushwhistle"):
        bridge_db.tag(f"Fernway/Fernway - {episode}.mkv", video_width=1920, video_height=1080, video_codec="h264", audio_codec="aac")
    bridge_db.tag("Loose Film (1999).mkv", video_width=1280, video_height=720, video_codec="h264", audio_codec="ac3", release_year=1999)
    script = SETUP + r"""out(['movies' => (new LibraryFilters($db))->filterOptions('movies'), 'music' => (new LibraryFilters($db))->filterOptions('music')]);"""
    first = bridge_php.run(script)
    movies = first["movies"]
    assert movies["probed"] == 5 and movies["hdr"] == 1
    assert movies["resolutions"] == {"uhd": 1, "fhd": 3, "hd": 1}
    assert movies["video_codecs"] == [{"value": "h264", "count": 4}, {"value": "hevc", "count": 1}]
    assert movies["audio_codecs"] == [
        {"value": "aac", "count": 3}, {"value": "ac3", "count": 1}, {"value": "eac3", "count": 1},
    ]
    assert movies["decades"] == [{"decade": 2020, "count": 1}, {"decade": 1990, "count": 1}]
    assert movies["unidentified"] == 5
    music = first["music"]
    assert music["formats"] == [{"value": "mp3", "count": 10}]
    assert music["quality"] == {"lossless": 0, "high": 0, "standard": 10}

    # The catalogue moves on; the answer is kept until a scan completes (or five minutes pass).
    bridge_db.tag("Loose Film (1999).mkv", video_width=3840, video_height=2160)
    assert bridge_php.run(script) == first
    bridge_library.scan("movies", "movies", MOVIES)
    after_scan = bridge_php.run(script)
    assert after_scan["movies"]["resolutions"] == {"uhd": 2, "fhd": 3}


def test_a_second_source_and_a_mixed_one_are_reachable_from_the_top_of_the_library(
    bridge_db, bridge_library, bridge_php
) -> None:
    _library(bridge_db, bridge_library)
    bridge_library.scan("music2", "music", ["Second/01 - Track.mp3"])
    bridge_library.scan("shared", "mixed", ["Both/song.mp3", "Both/film.mkv", "Both/cover.jpg"])
    result = bridge_php.run(SETUP + r"""
    $top = static fn (string $kind): array => array_slice(array_column($browser->browse($me, $kind, null)['directories'], 'name'), 0, 3);
    $music = $browser->browse($me, 'music', null);
    $ids = array_column($music['directories'], 'id', 'name');
    $second = $browser->browse($me, 'music', $ids['Music2']);
    $both = static fn (string $kind): array => $titles($browser->browse($me, $kind, BOTH)['items']);
    out([
        'music_top' => $top('music'), 'movies_top' => $top('movies'),
        'second' => [array_column($second['directories'], 'name'), array_column($second['breadcrumbs'], 'name')],
        'second_deep' => array_column($browser->browse($me, 'music', SECOND)['breadcrumbs'], 'name'),
        'first_crumb_is_the_top' => $second['breadcrumbs'][0]['id'] === $music['directory']['id'],
        'top_by_its_number' => array_slice(array_column($browser->browse($me, 'music', $music['directory']['id'])['directories'], 'name'), 0, 3),
        'counted_at_the_top' => $music['directory']['descendant_file_count'],
        'second_queue' => $titles((new PlayQueue($db))->queue($me, 'music', SECOND)['items']),
        'both_as_music' => $both('music'), 'both_as_movies' => $both('movies'),
        'first_page_only' => array_column($browser->browse($me, 'music', null, '', 2, 3)['directories'], 'name'),
        'not_in_a_search' => in_array('Music2', array_column($browser->browse($me, 'music', null, 'abel')['directories'], 'name'), true),
        'wrong_library' => attempt(fn () => $browser->browse($me, 'movies', SECOND)),
    ]);
    """.replace("BOTH", str(bridge_db.directory_id("Both", "shared"))).replace("SECOND", str(bridge_db.directory_id("Second", "music2"))))
    assert result["music_top"] == ["Music2", "Shared", "100%"]
    assert result["movies_top"] == ["Shared", "Dorn (2021)", "Fernway"]
    # The first crumb is the library, and Back from another source ends there too.
    assert result["second"] == [["Second"], ["Music", "Music2"]]
    assert result["second_deep"] == ["Music", "Music2", "Second"] and result["first_crumb_is_the_top"] is True
    assert result["top_by_its_number"] == result["music_top"]
    assert result["counted_at_the_top"] == len(MUSIC) + 1 + 3
    assert result["second_queue"] == ["Second/01 - Track.mp3"]
    # A mixed source shows each library its own kind of file (and the pictures beside them).
    assert sorted(result["both_as_music"]) == ["Both/cover.jpg", "Both/song.mp3"]
    assert sorted(result["both_as_movies"]) == ["Both/cover.jpg", "Both/film.mkv"]
    assert "Music2" not in result["first_page_only"] and result["not_in_a_search"] is False
    assert result["wrong_library"]["error"] == "CatalogItemNotFoundException"


def test_from_the_top_of_a_library_every_source_is_searched_filtered_played_and_packed(bridge_db, bridge_library, bridge_php) -> None:
    """A search looked through the first disk only, and nothing said so; the filter promised 18 files and showed 15."""
    _library(bridge_db, bridge_library)
    bridge_library.scan("music2", "music", ["Second/01 - Zenek.flac", "Second/02 - Glow.mp3", "Loose Zenek.mp3"])
    bridge_library.scan("shared", "mixed", ["Both/Zenek live.mp3", "Both/Zenek film.mkv", "Both/cover.jpg"])
    rated = bridge_db.item_id("Second/02 - Glow.mp3")
    bridge_db.insert("user_ratings", user_id=bridge_db.value("SELECT id FROM users"), media_item_id=rated, rating=5)
    bridge_db.insert("media_play_totals", media_item_id=rated, play_count=7)
    result = bridge_php.run(SETUP + r"""
    $top = $browser->browse($me, 'music', null)['directory']['id'];
    $paths = static function (array $ids) use ($db): array {
        $rows = $db->query('SELECT relative_path FROM media_items WHERE id IN (' . implode(',', $ids) . ')')->fetchAll(PDO::FETCH_COLUMN);
        sort($rows);
        return $rows;
    };
    $found = $browser->browse($me, 'music', null, 'zenek');
    $mp3 = $browser->browse($me, 'music', $top, '', 1, 100, 'title_asc', '', ['format' => 'mp3']);
    $offered = array_column((new LibraryFilters($db))->filterOptions('music')['formats'], 'count', 'value');
    $folders = $browser->browse($me, 'music', null, 'o', 1, 100, 'plays_desc');
    $everything = (new PlayQueue($db))->queue($me, 'music', $top);
    out([
        'found' => $titles($found['items']), 'as_films' => $titles($browser->browse($me, 'movies', null, 'zenek')['items']),
        'mp3' => [count($mp3['items']), $mp3['found'], $offered['mp3']],
        'folders' => array_column($folders['directories'], 'name'), 'most_played' => $folders['directories'][0]['name'],
        'queue' => $titles((new PlayQueue($db))->queue($me, 'music', $top, query: 'zenek')['items']),
        'everything' => [$everything['total'], $titles($everything['items'])[0], $titles($everything['items'])[$everything['total'] - 1]],
        'shuffled' => (new PlayQueue($db))->queue($me, 'music', $top, shuffleMode: 'all', shuffleSeed: 'seedseed1')['total'],
        'shuffled_from_a_folder' => (new PlayQueue($db))->queue($me, 'music', FOLDER, shuffleMode: 'all', shuffleSeed: 'seedseed1')['total'],
        'packed' => $paths((new ArchiveSelection($db))->archiveSearchItemIds('music', $top, 'zenek')),
        'packed_folders' => $paths((new ArchiveSelection($db))->archiveSearchItemIds('music', $top, 'second')),
        'packed_filtered' => $paths((new ArchiveSelection($db))->archiveSearchItemIds('music', $top, '', ['format' => 'flac'])),
        'packed_whole' => count((new ArchiveSelection($db))->archiveItemIds('music', $top)),
        'packed_mixed' => [$paths((new ArchiveSelection($db))->archiveItemIds('music', BOTH)), $paths((new ArchiveSelection($db))->archiveItemIds('movies', BOTH))],
        'packed_mixed_search' => $paths((new ArchiveSelection($db))->archiveSearchItemIds('music', SHARED, 'both')),
        'inside_one' => $titles($browser->browse($me, 'music', FOLDER, 'zenek')['items']),
        'rating' => array_column($browser->browse($me, 'music', null)['directories'], 'avg_rating', 'name')['Music2'],
    ]);
    """.replace("FOLDER", str(bridge_db.directory_id("Second", "music2"))).replace("BOTH", str(bridge_db.directory_id("Both", "shared")))
       .replace("SHARED", str(bridge_db.directory_id("", "shared"))))
    songs = [path for path in MUSIC if path.endswith(".mp3")]
    zenek = ["Both/Zenek live.mp3", "Loose Zenek.mp3", "Second/01 - Zenek.flac"]
    assert sorted(result["found"]) == sorted(result["queue"]) == result["packed"] == zenek
    assert result["as_films"] == ["Both/Zenek film.mkv"]
    assert result["mp3"] == [len(songs) + 3] * 3
    # Folders of every source, each by the plays of its own files.
    assert result["most_played"] == "Second" and "Both" in result["folders"] and "Glow" in result["folders"]
    assert result["everything"] == [len(songs) + 4, "Second/01 - Zenek.flac", "Loose.mp3"]
    assert result["shuffled"] == result["shuffled_from_a_folder"] == len(songs) + 4
    assert result["packed_folders"] == ["Second/01 - Zenek.flac", "Second/02 - Glow.mp3"] and result["packed_filtered"] == ["Second/01 - Zenek.flac"]
    assert result["packed_whole"] == len(MUSIC) + 3 + 2
    # An album of a mixed source comes without the films in it.
    assert result["packed_mixed"] == [["Both/Zenek live.mp3", "Both/cover.jpg"], ["Both/Zenek film.mkv", "Both/cover.jpg"]]
    assert result["packed_mixed_search"] == ["Both/Zenek live.mp3", "Both/cover.jpg"]
    assert result["inside_one"] == ["Second/01 - Zenek.flac"] and result["rating"] == 5


def test_a_search_in_a_folder_leaves_its_accented_neighbour_alone(bridge_db, bridge_library, bridge_php) -> None:
    bridge_library.scan("music", "music", ["Cafe/Live/01.mp3", "Café/Live 2/02.mp3", "Cafe/Else/03.mp3"])
    bridge_db.user("listener")
    result = bridge_php.run(SETUP + r"""
    $found = $browser->browse($me, 'music', CAFE, 'live');
    out(['folders' => array_column($found['directories'], 'relative_path'), 'files' => $titles($found['items']),
         'more' => $found['has_more'], 'packed' => (new ArchiveSelection($db))->archiveSearchItemIds('music', CAFE, 'live')]);
    """.replace("CAFE", str(bridge_db.value("SELECT id FROM media_directories WHERE relative_path = BINARY 'Cafe'"))))
    assert (result["folders"], result["files"], result["more"]) == (["Cafe/Live"], ["Cafe/Live/01.mp3"], False)
    assert _paths(bridge_db, result["packed"]) == ["Cafe/Live/01.mp3"]


def test_names_are_found_without_polish_letters_and_as_a_mac_writes_them(bridge_db, bridge_library, bridge_php) -> None:
    """On a phone people type "zolw" for "żółw"."""
    mac = unicodedata.normalize("NFD", "Sól ziemi/Źdźbło.mp3")
    assert mac != "Sól ziemi/Źdźbło.mp3"
    files = ["Miłość/Żółw.mp3", mac, "Łódź.mp3", "Sola.mp3"]
    bridge_library.scan("music", "music", files)
    bridge_db.insert("media_metadata_overrides", media_item_id=bridge_db.item_id("Sola.mp3"), title="Żółta łódka")
    bridge_db.user("listener")
    expected = {
        "zolw": [files[0]], "ŻÓŁW": [files[0]], "żółw": [files[0]], "milosc": [files[0]], "miłość zolw": [files[0]],
        "sol ziemi": [mac], "Sól": [mac, files[3]], unicodedata.normalize("NFD", "Sól"): [mac, files[3]], "zdzblo": [mac],
        "lodz": [files[2]], "zolta lodka": [files[3]], "łodka": [files[3]],
    }
    result = bridge_php.run(SETUP + r"""
    $answers = [];
    foreach (json_decode(QUERIES, true) as $query) {
        $found = $browser->browse($me, 'music', null, $query);
        $answers[] = [$titles($found['items']), $titles((new PlayQueue($db))->queue($me, 'music', $found['directory']['id'], query: $query)['items']),
                      array_column($found['directories'], 'name')];
    }
    out($answers);
    """.replace("QUERIES", "<<<'WORDS'\n" + json.dumps(list(expected)) + "\nWORDS"))
    for (query, paths), (items, queue, _) in zip(expected.items(), result, strict=True):
        assert sorted(items) == sorted(queue) == sorted(paths), query
    folders_of = dict(zip(expected, (answer[2] for answer in result), strict=True))
    assert folders_of["milosc"] == ["Miłość"] and folders_of["sol ziemi"] == [mac.split("/")[0]]


def test_every_word_of_a_long_query_counts(bridge_db, bridge_library, bridge_php) -> None:
    name = "jeden dwa trzy cztery pięć sześć siedem osiem dziewięć dziesięć"
    bridge_library.scan("music", "music", [f"{name}.mp3", "jeden dwa trzy cztery.mp3"])
    bridge_db.user("listener")
    queries = ["jeden dwa trzy cztery", "jeden dwa trzy cztery piec", "cztery jeden siedem", name, f"{name} jedenaście", "jeden dwa trzy cztery pięć sześć siedem dziewięć osiem", "- . _"]
    found = bridge_php.run(SETUP + "out(array_map(static fn (string $query): int => count($browser->browse($me, 'music', null, $query)['items']),"
                           + f" json_decode('{json.dumps(queries)}', true)));")
    assert found == [2, 1, 1, 1, 0, 0, 2]


def test_a_film_is_in_the_filter_its_badge_names(bridge_db, bridge_library, bridge_php) -> None:
    """Sizes as in library-labels.test.ts."""
    sizes = {"wide 4K": (3840, 1600), "wide 1080p": (1920, 800), "wide 720p": (1280, 536), "upright 1080p": (1080, 1920), "upright 720p": (720, 1280),
             "8K": (7680, 4320), "old": (720, 576), "square": (1440, 1080)}
    bridge_library.scan("movies", "movies", [*(f"{name}.mkv" for name in sizes), "unread.mkv", "poster.jpg", "words.srt"])
    for name, (width, height) in sizes.items():
        bridge_db.tag(f"{name}.mkv", video_width=width, video_height=height, is_hdr=int(name == "8K"))
    bridge_db.user("listener")
    result = bridge_php.run(SETUP + r"""
    $with = static fn (array $filters): array => $browser->browse($me, 'movies', null, '', 1, 100, 'title_asc', '', $filters);
    $shown = static fn (array $page): array => array_map(static fn (string $path): string => basename($path, '.mkv'), $titles($page['items']));
    $options = (new LibraryFilters($db))->filterOptions('movies');
    out(['uhd' => $shown($with(['resolution' => 'uhd'])), 'fhd' => $shown($with(['resolution' => 'fhd'])), 'hd' => $shown($with(['resolution' => 'hd'])),
         'plain' => [$with(['hdr' => 'no'])['found'], $shown($with(['hdr' => 'no']))], 'options' => [$options['resolutions'], $options['probed'], $options['hdr']]]);
    """)
    assert result["uhd"] == ["8K", "wide 4K"]
    assert result["fhd"] == ["8K", "square", "upright 1080p", "wide 1080p", "wide 4K"]
    assert result["hd"] == ["8K", "square", "upright 1080p", "upright 720p", "wide 1080p", "wide 4K", "wide 720p"]
    # Without HDR are films that somebody has read, not posters, subtitles and what waits its turn.
    assert result["plain"] == [7, ["old", "square", "upright 1080p", "upright 720p", "wide 1080p", "wide 4K", "wide 720p"]]
    assert result["options"] == [{"uhd": 2, "fhd": 3, "hd": 2}, 8, 1]


def test_a_genre_the_filter_offers_can_be_chosen(bridge_db, bridge_library, bridge_php) -> None:
    long, endless = "Rock, Pop, Jazz, Blues, Soul, Funk, Disco, House, Techno, Trance, Ambient, Folk", "Rock and " * 40
    files = [f"{number}.mp3" for number in range(6)]
    bridge_library.scan("music", "music", files)
    for number, file in enumerate(files):
        bridge_db.tag(file, metadata_json=json.dumps({"audio": {"genre": long if number < 3 else endless}}))
    bridge_db.user("listener")
    result = bridge_php.run(SETUP + r"""
    $offered = array_column((new LibraryFilters($db))->filterOptions('music')['tag_genres'], 'count', 'value');
    out([$offered, array_map(static fn (string $genre): int => count($browser->browse($me, 'music', null, '', 1, 48, 'title_asc', '', ['tag_genre' => $genre])['items']), array_keys($offered))]);
    """)
    assert result == [{long: 3}, [3]]


@pytest.mark.parametrize("section", ["favorites", "rated", "recent"])
def test_a_long_list_of_an_account_shows_everything_once(bridge_db, bridge_library, bridge_php, section: str) -> None:
    """With many equal ratings, or none, only a further rule of order keeps the pages apart."""
    files = [f"Album/{number:03}.mp3" for number in range(90)]
    bridge_library.scan("music", "music", files)
    user = bridge_db.user("listener")
    at = "2026-01-02 03:04:05"
    for file in files:
        item = bridge_db.item_id(file)
        bridge_db.insert("user_ratings", user_id=user, media_item_id=item, rating=4, favorite=1, updated_at=at)
        bridge_db.insert("playback_stats", user_id=user, media_item_id=item, play_count=1, last_played_at=at)
        bridge_db.tag(file, title="The same title")
    seen = bridge_php.run(SETUP + r"""
    $actions = new CatalogActions($db);
    $seen = [];
    foreach (['newest', 'oldest', 'title_asc', 'own_rating_desc', 'average_rating_desc', 'own_plays_desc', 'all_plays_desc', 'random'] as $sort) {
        $ids = [];
        $page = 0;
        do {
            $answer = $actions->accountEntries($me, 'SECTION', 'all', $sort, ++$page, 7, null, 'seedseed1');
            array_push($ids, ...array_column($answer['items'], 'id'));
        } while ($page * 7 < $answer['total']);
        $seen[$sort] = [count($ids), count(array_unique($ids))];
    }
    out($seen);
    """.replace("SECTION", section))
    assert set(map(tuple, seen.values())) == {(90, 90)}, seen


def test_the_lists_of_an_account_are_searched_narrowed_and_counted(bridge_db, bridge_library, bridge_http) -> None:
    films = ["Żółw (2001).mkv", "Dom (2002).mkv", "Las (2003).mkv", "Rzeka (2004).mkv"]
    bridge_library.scan("movies", "movies", films)
    user = bridge_db.user("listener")
    bridge_db.execute("UPDATE media_items SET duration_ms = 6000000")
    # Half-way through and unrated; at its end and rated; barely begun and loved; the last nobody played.
    for film, position in zip(films, (3_000_000, 5_990_000, 10_000)):
        bridge_db.insert("playback_stats", user_id=user, media_item_id=bridge_db.item_id(film), play_count=1, last_position_ms=position, last_played_at="2026-01-02 03:04:05")
    bridge_db.insert("user_ratings", user_id=user, media_item_id=bridge_db.item_id(films[1]), rating=4)
    bridge_db.insert("user_ratings", user_id=user, media_item_id=bridge_db.item_id(films[2]), favorite=1)
    client = bridge_http.client()
    client.sign_in("listener")

    def found(**wanted: object) -> tuple[list[str], int]:
        entries = client.get("account_entries", **{"section": "recent", "kind": "movies", "sort": "title_asc", "limit": 2, **wanted}).json["entries"]
        return [str(row["title"]).split(" ")[0] for row in entries["items"]], entries["total"]

    assert found() == (["Dom", "Las"], 3) and found(page=2) == (["Żółw"], 3)
    assert found(filter="unfinished") == (["Żółw"], 1) and found(filter="rated") == (["Dom"], 1)
    assert found(filter="unrated") == (["Las", "Żółw"], 2) and found(filter="favorites") == (["Las"], 1)
    assert found(query="zolw") == (["Żółw"], 1) and found(query="zolw", filter="rated") == ([], 0)
    assert found(section="rated", filter="favorites") == ([], 0)
    for wrong in ({"filter": "best"}, {"query": "x" * 192}):
        assert client.get("account_entries", section="recent", **wrong).status == 422


def test_behind_the_credits_a_series_is_offered_in_order(bridge_db, bridge_library, bridge_php) -> None:
    """A series is not shuffled like a folder of films."""
    bridge_library.scan("movies", "movies", [
        *(f"Show/Show S01E{number:02d}.mkv" for number in range(1, 8)),
        "Show/Show - making of.mkv",
        "Films/Alpha (2001).mkv", "Films/Beta (2002).mkv", "Films/Gamma (2003).mkv",
    ])
    bridge_db.user("listener")
    ids = {number: bridge_db.item_id(f"Show/Show S01E{number:02d}.mkv") for number in range(1, 8)}
    extra = bridge_db.item_id("Show/Show - making of.mkv")
    result = bridge_php.run(SETUP + r"""
    $after = static function (int $id, int $limit = 8) use ($db, $me): array {
        $answer = (new NextUp($db))->upNext($me, $id, $limit);
        return ['next' => $answer['next']['item']['id'] ?? null,
                'suggestions' => array_map(static fn (array $entry): int => $entry['item']['id'], $answer['suggestions'])];
    };
    out(['first' => $after(FIRST), 'fourth' => $after(FOURTH), 'last' => $after(LAST), 'short' => $after(FIRST, 3),
         'extra' => $after(EXTRA), 'film' => $after(FILM)]);
    """.replace("FIRST", str(ids[1])).replace("FOURTH", str(ids[4])).replace("LAST", str(ids[7]))
        .replace("EXTRA", str(extra)).replace("FILM", str(bridge_db.item_id("Films/Alpha (2001).mkv"))))
    # The episode right after is the one the player may roll into; the rest follow in running order.
    assert result["first"] == {"next": ids[2], "suggestions": [ids[3], ids[4], ids[5], ids[6], ids[7], extra]}
    assert result["short"] == {"next": ids[2], "suggestions": [ids[3], ids[4], ids[5]]}
    # From the middle: what is ahead first, then what is behind, then whatever carries no number.
    assert result["fourth"] == {"next": ids[5], "suggestions": [ids[6], ids[7], ids[1], ids[2], ids[3], extra]}
    assert result["last"] == {"next": None, "suggestions": [ids[1], ids[2], ids[3], ids[4], ids[5], ids[6], extra]}
    # Asked about the file without a number: the whole season, from its start.
    assert result["extra"] == {"next": None, "suggestions": [ids[number] for number in range(1, 8)]}
    # A folder of films has no order to keep: the other two, either way round, and never rolled into.
    assert result["film"]["next"] is None
    assert sorted(result["film"]["suggestions"]) == sorted(
        bridge_db.item_id(path) for path in ("Films/Beta (2002).mkv", "Films/Gamma (2003).mkv")
    )


def test_a_listing_says_where_this_account_left_each_film(bridge_db, bridge_library, bridge_php) -> None:
    # The line on a film's card (MediaItem::withSavedPositions), for films left between 2 % and 95 % of their length.
    _library(bridge_db, bridge_library)
    other = bridge_db.user("someone-else")
    me = bridge_db.value("SELECT id FROM users WHERE username = 'listener'")
    ids = {name: bridge_db.item_id(f"Fernway/Fernway - {name}.mkv", "movies") for name in ("1x01 - Serenade", "1x02 - The Tram Stop", "1x03 - Bushwhistle")}
    for item_id in ids.values():
        bridge_db.execute("UPDATE media_items SET duration_ms = 2600000 WHERE id = %s", (item_id,))
    for name, position in (("1x01 - Serenade", 910000), ("1x02 - The Tram Stop", 26000), ("1x03 - Bushwhistle", 2550000)):
        bridge_db.insert("playback_stats", user_id=me, media_item_id=ids[name], last_position_ms=position, play_count=1)
    bridge_db.insert("playback_stats", user_id=other, media_item_id=ids["1x02 - The Tram Stop"], last_position_ms=1300000, play_count=1)
    guest = bridge_db.user("visitor", guest=True)
    bridge_db.insert("playback_stats", user_id=guest, media_item_id=ids["1x01 - Serenade"], last_position_ms=910000, play_count=1)
    fernway = bridge_db.directory_id("Fernway", "movies")
    result = bridge_php.run(SETUP + f"""
    $items = $browser->browse($me, 'movies', {fernway})['items'];
    $guest = $browser->browse(identity($db, 'visitor'), 'movies', {fernway})['items'];
    out(['mine' => array_map(static fn (array $item): array => [
        'path' => $item['relative_path'],
        'position_ms' => $item['position_ms'] ?? null,
        'progress' => $item['progress'] ?? null,
    ], $items), 'guest' => [count($guest), array_column($guest, 'progress')]]);
    """)
    # One account for many people has no place of its own in a film.
    assert result["guest"] == [3, []]
    by_path = {row["path"].split(" - ", 1)[1]: row for row in result["mine"]}
    assert by_path["1x01 - Serenade.mkv"] == {"path": "Fernway/Fernway - 1x01 - Serenade.mkv", "position_ms": 910000, "progress": 0.35}
    # Under 2 % (just opened) and over 95 % (finished) draw no line; another account's position is not mine.
    assert by_path["1x02 - The Tram Stop.mkv"]["progress"] is None
    assert by_path["1x03 - Bushwhistle.mkv"]["progress"] is None


def test_a_library_with_nothing_to_show_says_whether_a_folder_or_the_first_scan_is_missing(bridge_db, bridge_library, bridge_php) -> None:
    bridge_db.user("listener")
    bridge_db.insert("media_roots", slug="music", media_kind="music", display_name="Muzyka", filesystem_path="D:/Muzyka")
    look = SETUP + r"""
    out([$browser->browse($me, 'movies', null), $browser->browse($me, 'music', null), attempt(static fn () => $browser->browse($me, 'music', 999))['ok']]);
    """
    assert bridge_php.run(look) == [{"state": "no_source"}, {"state": "first_scan"}, False]
    bridge_db.execute("UPDATE media_roots SET is_enabled = 0")
    assert bridge_php.run(look)[1] == {"state": "no_source"}


def test_one_title_is_found_by_its_number_in_its_own_library(bridge_db, bridge_library, bridge_php) -> None:
    _library(bridge_db, bridge_library)
    bridge_library.scan("disk", "mixed", ["Koncert/Nagranie.mp3", "Koncert/Obraz.mkv"])
    me = bridge_db.value("SELECT id FROM users WHERE username = 'listener'")
    song, film = bridge_db.item_id("Abel/Glow/01 - Waterhen.mp3"), bridge_db.item_id("Loose Film (1999).mkv")
    sound, picture = bridge_db.item_id("Koncert/Nagranie.mp3"), bridge_db.item_id("Koncert/Obraz.mkv")
    bridge_db.execute("UPDATE media_items SET duration_ms = 6000000 WHERE id = %s", (film,))
    bridge_db.insert("playback_stats", user_id=me, media_item_id=film, play_count=1, last_position_ms=1200000)
    result = bridge_php.run(SETUP + f"""
    $find = static fn (string $kind, int $id): ?array => attempt(static fn () => $browser->card($me, $kind, $id))['value'] ?? null;
    out(['song' => $find('music', {song}), 'film' => $find('movies', {film}), 'sound' => $find('music', {sound})['item']['id'],
         'elsewhere' => [$find('movies', {song}), $find('music', {film}), $find('music', {picture}), $find('movies', {sound}), $find('music', 999999)]]);
    """)
    assert (result["song"]["item"]["id"], result["song"]["directory_id"]) == (song, bridge_db.directory_id("Abel/Glow", "music"))
    assert (result["film"]["item"]["position_ms"], result["sound"]) == (1200000, sound)
    assert result["elsewhere"] == [None] * 5
    bridge_db.execute("UPDATE media_items SET deleted_at = CURRENT_TIMESTAMP(6) WHERE id = %s", (song,))
    gone = bridge_php.run(SETUP + f"out(attempt(static fn () => $browser->card($me, 'music', {song})));")
    assert gone["ok"] is False and gone["message"] == "Tej pozycji nie ma już w bibliotece."


def test_an_archive_says_whether_there_is_nothing_or_too_much(bridge_db, bridge_library, bridge_php) -> None:
    _library(bridge_db, bridge_library)
    empty = bridge_db.insert("media_directories", root_id=bridge_db.value("SELECT id FROM media_roots WHERE slug = 'music'"), relative_path="Empty", name="Empty",
                             path_hash=hashlib.sha256(b"Empty").digest(), depth=1)
    answers = bridge_php.run(SETUP + r"""
    $actions = new CatalogActions($db);
    $list = $actions->createCollection($me, ['name' => 'Empty', 'media_kind' => 'music'])['id'];
    $smart = $actions->createCollection($me, ['name' => 'Whole', 'media_kind' => 'music', 'rules' => ['favorite' => 'no']])['id'];
    $said = static fn (callable $ask): string => attempt($ask)['message'] ?? 'an archive';
    out([
        [$said(fn () => (new ArchiveSelection($db))->archiveItemIds('music', EMPTY)), $said(fn () => (new ArchiveSelection($db))->archiveSearchItemIds('music', TOP, 'nothing at all')),
         $said(fn () => (new ArchiveSelection($db))->archiveSearchItemIds('music', TOP, '', ['format' => 'opus'])), $said(fn () => $actions->archiveCollectionItemIds($me, $list))],
        [$said(fn () => (new ArchiveSelection($db))->archiveItemIds('music', TOP, 1)), $said(fn () => (new ArchiveSelection($db))->archiveSearchItemIds('music', TOP, 'mp3', [], 1)),
         $said(fn () => (new ArchiveSelection($db))->archiveSearchItemIds('music', TOP, '', ['format' => 'mp3'], 1)), $said(fn () => $actions->archiveCollectionItemIds($me, $smart, 1))],
    ]);
    """.replace("EMPTY", str(empty)).replace("TOP", str(bridge_db.directory_id("", "music"))))
    assert set(answers[0]) == {"Nie ma tu plików do pobrania."}
    assert set(answers[1]) == {"Jedno archiwum mieści najwyżej 1000 plików. Pobierz mniejszą część."}
