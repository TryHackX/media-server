"""Guest links, playlist imports and the weekly digest against MySQL.

A guest link acts as its author; an import writes only what a person agreed to; a
digest tells an account only about what it may open. Each rule is checked from
both sides: what goes through, and what is refused.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

from bridge_harness import TEST_PASSWORD
from php_runner import PHP_INTEGRATION, run_php

from media_server.security import open_grant

MUSIC = [
    "Abel/Arcades/01 - Dancing Quill.mp3",
    "Abel/Arcades/02 - Money.mp3",
    "Quill/01 - Boatsman.mp3",
    "Other/01 - Boatsman.mp3",
    "Loose.mp3",
]
MOVIES = ["Dorn (2021)/Dorn (2021).mkv", "Alder (1979).mkv"]


def _catalogue(bridge_db, bridge_library) -> None:
    bridge_library.scan("music", "music", MUSIC)
    bridge_library.scan("movies", "movies", MOVIES)
    bridge_db.user("author")
    bridge_db.user("other")
    bridge_db.setting("guest_links_enabled", "1")


# -- guest links ------------------------------------------------------------------------------------


def test_a_guest_link_opens_its_folder_and_nothing_else(bridge_db, bridge_library, bridge_php) -> None:
    _catalogue(bridge_db, bridge_library)
    folder = bridge_db.directory_id("Abel", "music")
    inside = bridge_db.item_id("Abel/Arcades/02 - Money.mp3")
    outside = bridge_db.item_id("Loose.mp3")
    result = bridge_php.run(r"""
    $links = new GuestLinks($db);
    $gateway = new CatalogTransferGateway($db, $transferKey);
    $author = identity($db, 'author');
    $link = $links->issue($author, ['target_kind' => 'directory', 'target_id' => FOLDER, 'days' => 3, 'max_downloads' => 1], 'http://media.test');
    $token = $link['token'];
    $opened = $links->open($token);
    out([
        'url_names_the_token' => $link['url'] === 'http://media.test/guest/#' . $token,
        'stored_plain' => (int) $db->query("SELECT COUNT(*) FROM guest_links WHERE HEX(token_hash) LIKE '%" . bin2hex($token) . "%'")->fetchColumn(),
        'titles' => array_column($opened['items'], 'title'),
        'keys' => array_keys($opened['items'][0]),
        'total' => $opened['total'],
        'play_inside' => attempt(fn () => $links->transfer($token, INSIDE, true, $gateway)['media_kind']),
        'ticket' => $links->transfer($token, INSIDE, true, $gateway)['url'],
        'link_id' => $links->mine($author)['links'][0]['id'],
        'whole_library' => attempt(fn () => $links->issue($author, ['target_kind' => 'directory', 'target_id' => TOP], 'http://media.test')),
        'play_outside' => attempt(fn () => $links->transfer($token, OUTSIDE, true, $gateway)),
        'download_once' => $links->transfer($token, INSIDE, false, $gateway),
        'download_twice' => attempt(fn () => $links->transfer($token, INSIDE, false, $gateway)),
        'wrong_token' => attempt(fn () => $links->open(str_repeat('x', 32))),
        'mine' => array_map(static fn (array $row): array => [$row['label'], $row['downloads_used'], $row['max_downloads']], $links->mine($author)['links']),
        'others_see' => $links->mine(identity($db, 'other'))['total'],
    ]);
    """.replace("FOLDER", str(folder)).replace("INSIDE", str(inside)).replace("OUTSIDE", str(outside)).replace("TOP", str(bridge_db.directory_id("", "music"))))
    for ticket in (url.rpartition("/")[2] for url in (result["ticket"], result["download_once"]["url"])):
        assert open_grant(ticket, key=bridge_php.transfer_key, clock_skew_seconds=5, now=int(time.time())).subject == f"link:{result['link_id']}"
    assert result["whole_library"]["error"] == "BridgeRequestException"
    assert result["url_names_the_token"] is True
    assert result["stored_plain"] == 0
    assert sorted(result["titles"]) == ["01 - Dancing Quill", "02 - Money"] and result["total"] == 2
    # Titles and lengths, never a path or an owner.
    assert sorted(result["keys"]) == ["artist", "duration_ms", "id", "media_kind", "title"]
    assert result["play_inside"] == {"ok": True, "value": "audio"}
    assert result["play_outside"]["error"] == "CatalogItemNotFoundException"
    assert result["download_once"]["name"] == "02 - Money.mp3"
    assert result["download_twice"]["error"] == "BridgeAuthorizationException"
    assert result["wrong_token"]["error"] == "CatalogItemNotFoundException"
    assert result["mine"] == [["Abel", 1, 1]]
    assert result["others_see"] == 0


def test_a_link_that_works_can_always_be_withdrawn_however_many_are_closed(bridge_db, bridge_library, bridge_php) -> None:
    """Fifty newer ones, all closed, hid the one that still opened a folder."""
    _catalogue(bridge_db, bridge_library)
    author = bridge_db.value("SELECT id FROM users WHERE username = 'author'")
    for age in range(56):
        bridge_db.execute("INSERT INTO guest_links (token_hash, target_kind, target_id, label, created_by, expires_at, revoked_at, created_at) VALUES"
                          " (UNHEX(SHA2(%s, 256)), 'directory', 1, %s, %s, DATE_ADD(NOW(6), INTERVAL 9 DAY), IF(%s = 55, NULL, NOW(6)), DATE_SUB(NOW(6), INTERVAL %s HOUR))",
                          (f"link {age}", f"{age}", author, age, age))
    listed = bridge_php.run("$mine = (new GuestLinks($db))->mine(identity($db, 'author')); out([$mine['total'], array_column($mine['links'], 'label')]);")
    assert listed == [56, ["55", *(str(age) for age in range(50))]]


def test_a_link_to_one_film_opens_that_film_and_nothing_beside_it(bridge_http, bridge_db, bridge_library) -> None:
    _catalogue(bridge_db, bridge_library)
    film, beside = bridge_db.item_id("Dorn (2021)/Dorn (2021).mkv"), bridge_db.item_id("Alder (1979).mkv")
    bridge_db.tag("Dorn (2021)/Dorn (2021).mkv", title="A title that never ends " * 20)
    author, visitor = bridge_http.client(), bridge_http.client()
    assert author.sign_in("author").status == 200
    made = author.post("guest_link_create", {"target_kind": "item", "target_id": film, "max_downloads": 1})
    assert made.status == 201 and len(made.json["link"]["label"]) == 191
    assert bridge_db.value("SELECT target_type FROM audit_log WHERE action = 'guest_link.create'") == "media_item"
    token = made.json["link"]["token"]
    opened = visitor.post("guest", {"token": token}).json["guest"]
    assert (opened["target_kind"], opened["total"], [item["id"] for item in opened["items"]]) == ("item", 1, [film])

    def file(item: int, inline: bool) -> int:
        return visitor.post("guest_file", {"token": token, "media_item_id": item, "inline": inline}).status

    assert [file(beside, True), file(beside, False), file(film, True), file(film, False), file(film, False)] == [404, 404, 200, 200, 403]
    # To a program from before 1.7.0 the number of the film is the number of a folder: there the key has to open nothing.
    assert bridge_db.value("SELECT COUNT(*) FROM guest_links WHERE token_hash = %s", (hashlib.sha256(f"guest|{token}".encode()).digest(),)) == 0
    bridge_db.execute("UPDATE permission_groups SET can_access_movies = 0 WHERE id = %s", (bridge_db.group_id("user"),))
    assert visitor.post("guest", {"token": token}).status == 404


def test_a_link_with_a_password_opens_to_who_knows_it_and_closes_to_who_guesses(bridge_http, bridge_db, bridge_library) -> None:
    _catalogue(bridge_db, bridge_library)
    author, visitor = bridge_http.client(), bridge_http.client()
    assert author.sign_in("author").status == 200
    track = {"target_kind": "item", "target_id": bridge_db.item_id("Loose.mp3")}
    assert author.post("guest_link_create", track | {"password": "abc"}).status == 422
    token = author.post("guest_link_create", track | {"password": "sesam otwórz się"}).json["link"]["token"]
    assert author.get("guest_links").json["links"][0]["has_password"] is True
    assert "sesam" not in str(bridge_db.value("SELECT password_hash FROM guest_links"))

    def ask(**more: str) -> int:
        return visitor.post("guest", {"token": token, **more}).status

    assert [ask()] + [ask(password="sezam") for _ in range(19)] == [401] * 20
    opened = visitor.post("guest", {"token": token, "password": "sesam otwórz się"}).json["guest"]
    file = {"token": token, "media_item_id": opened["items"][0]["id"], "inline": True}
    assert [visitor.post("guest_file", file | more).status for more in ({}, {"pass": "x" * 43}, {"pass": opened["pass"]})] == [401, 401, 200]
    # A right one starts the count anew, and twenty wrong ones in a row are the end of the link.
    assert [ask(password="sezam") for _ in range(21)] == [401] * 20 + [404]
    assert visitor.post("guest_file", file | {"pass": opened["pass"]}).status == 404


def test_an_administrator_sees_every_link_and_closes_one(bridge_http, bridge_db, bridge_library) -> None:
    _catalogue(bridge_db, bridge_library)
    bridge_db.user("boss", role="admin")
    author, other, boss = (bridge_http.client() for _ in range(3))
    for client, name in ((author, "author"), (other, "other"), (boss, "boss")):
        assert client.sign_in(name).status == 200
    folder = {"target_kind": "directory", "target_id": bridge_db.directory_id("Abel", "music")}
    assert [client.post("guest_link_create", folder).status for client in (author, other, author)] == [201] * 3
    newest, theirs, _ = boss.get("admin_guest_links").json["links"]
    assert (newest["username"], theirs["username"], newest["label"]) == ("author", "other", "Abel")
    assert boss.post("admin_guest_link_revoke", {"link_id": theirs["id"]}).status == 200
    assert [link["username"] for link in boss.get("admin_guest_links").json["links"]] == ["author", "author"]
    everything = boss.get("admin_guest_links", open="0", limit=2, page=2).json
    assert everything["total"] == 3 and len(everything["links"]) == 1
    assert "other" in bridge_db.value("SELECT details_json FROM audit_log WHERE action = 'guest_link.revoke'")


def test_two_guests_at_the_same_moment_do_not_share_the_last_download(bridge_db, bridge_library, bridge_php) -> None:
    _catalogue(bridge_db, bridge_library)
    token = bridge_php.run(
        "out((new GuestLinks($db))->issue(identity($db, 'author'), ['target_kind' => 'directory', 'target_id' => %d,"
        " 'days' => 3, 'max_downloads' => 1], 'http://media.test')['token']);" % bridge_db.directory_id("Abel", "music")
    )
    answers = bridge_php.at_once(
        "SELECT id FROM guest_links FOR UPDATE", (),
        "out(attempt(fn () => (new GuestLinks($db))->transfer('%s', %d, false, new CatalogTransferGateway($db, $transferKey))['name']));"
        % (token, bridge_db.item_id("Abel/Arcades/02 - Money.mp3")),
    )
    assert sorted(answer["ok"] for answer in answers) == [False, True]
    assert bridge_db.value("SELECT downloads_used FROM guest_links") == 1


def test_a_link_is_withdrawn_by_its_author_and_by_nobody_else(bridge_http, bridge_db, bridge_library) -> None:
    _catalogue(bridge_db, bridge_library)
    author, other, guest = (bridge_http.client() for _ in range(3))
    assert author.sign_in("author").status == 200 and other.sign_in("other").status == 200
    made = author.post("guest_link_create", {"target_kind": "directory", "target_id": bridge_db.directory_id("Abel", "music")})
    token = made.json["link"]["token"]
    link = bridge_db.value("SELECT id FROM guest_links")
    assert guest.post("guest", {"token": token}).status == 200
    other.post("guest_link_revoke", {"link_id": link})
    other.post("guest_link_revoke", {"all": True})
    assert guest.post("guest", {"token": token}).status == 200
    assert author.post("guest_link_revoke", {"link_id": link}).status == 200
    assert guest.post("guest", {"token": token}).status == 404


def test_a_new_password_says_how_many_links_are_still_open_and_all_go_at_once(bridge_http, bridge_db, bridge_library) -> None:
    _catalogue(bridge_db, bridge_library)
    author = bridge_http.client()
    assert author.sign_in("author").status == 200
    folder = {"target_kind": "directory", "target_id": bridge_db.directory_id("Abel", "music")}
    for _ in range(3):
        assert author.post("guest_link_create", folder).status == 201
    bridge_db.execute("UPDATE guest_links SET expires_at = DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL 1 DAY) LIMIT 1")
    fresh = {"current_password": TEST_PASSWORD, "new_password": "another long password", "new_password_confirm": "another long password"}
    assert author.post("account_password", fresh).json["guest_links"] == 2
    assert author.post("guest_link_revoke", {"all": True}).json["revoked"] == 3


def test_a_link_dies_with_whatever_made_it_legal(bridge_db, bridge_library, bridge_php) -> None:
    """Rights are read on every visit: the switch, the expiry, the author's rights, the list's sharing."""
    _catalogue(bridge_db, bridge_library)
    folder = bridge_db.directory_id("Abel", "music")
    script = r"""
    $links = new GuestLinks($db);
    $author = identity($db, 'author');
    $step = getenv('STEP');
    if ($step === 'make') {
        $actions = new CatalogActions($db);
        $list = $actions->createCollection($author, ['name' => 'Shared', 'media_kind' => 'music'])['id'];
        $actions->setCollectionItems($author, ['collection_id' => $list, 'media_item_id' => ITEM]);
        $other = identity($db, 'other');
        $theirs = $actions->createCollection($other, ['name' => 'Theirs', 'media_kind' => 'music'])['id'];
        $actions->setCollectionShared($other, ['collection_id' => $theirs, 'shared' => true]);
        out(['folder' => $links->issue($author, ['target_kind' => 'directory', 'target_id' => FOLDER], 'http://media.test')['token'],
             'list' => $links->issue($author, ['target_kind' => 'collection', 'target_id' => $list], 'http://media.test')['token'],
             'theirs' => $links->issue($author, ['target_kind' => 'collection', 'target_id' => $theirs], 'http://media.test')['token']]);
    } else {
        out(array_map(fn (string $token): array => attempt(fn () => $links->open($token)['total']), json_decode((string) getenv('TOKENS'), true)));
    }
    """.replace("FOLDER", str(folder)).replace("ITEM", str(bridge_db.item_id("Loose.mp3")))

    def run(step: str, tokens: dict | None = None) -> dict:
        bridge_php.environment["STEP"] = step
        bridge_php.environment["TOKENS"] = json.dumps(tokens or {})
        return bridge_php.run(script)

    tokens = run("make")
    gone = {"ok": False, "error": "CatalogItemNotFoundException", "message": "Ten link wygasł albo nie istnieje."}
    assert run("open", tokens) == {"folder": {"ok": True, "value": 2}, "list": {"ok": True, "value": 1}, "theirs": {"ok": True, "value": 0}}
    bridge_db.execute("UPDATE user_collections SET is_shared = 0")
    assert run("open", tokens) == {"folder": {"ok": True, "value": 2}, "list": {"ok": True, "value": 1}, "theirs": gone}
    del tokens["theirs"]

    bridge_db.setting("guest_links_enabled", "0")
    switched_off = run("open", tokens)
    assert switched_off["folder"]["error"] == "BridgeAuthorizationException"
    bridge_db.setting("guest_links_enabled", "1")

    user_group = bridge_db.group_id("user")
    bridge_db.execute("UPDATE permission_groups SET can_access_music = 0 WHERE id = %s", (user_group,))
    assert run("open", tokens) == {"folder": gone, "list": gone}
    bridge_db.execute("UPDATE permission_groups SET can_access_music = 1, can_share = 0 WHERE id = %s", (user_group,))
    assert run("open", tokens) == {"folder": gone, "list": gone}
    bridge_db.execute("UPDATE permission_groups SET can_share = 1 WHERE id = %s", (user_group,))
    assert run("open", tokens)["folder"] == {"ok": True, "value": 2}

    bridge_db.execute("UPDATE guest_links SET expires_at = DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL 1 SECOND) WHERE target_kind = 'directory'")
    bridge_db.execute("DELETE FROM user_collection_items")
    after = run("open", tokens)
    assert after["folder"] == gone
    assert after["list"] == {"ok": True, "value": 0}
    bridge_db.execute("UPDATE users SET is_active = 0 WHERE username = 'author'")
    assert run("open", tokens)["list"] == gone


def test_who_may_make_a_link_and_to_what(bridge_db, bridge_library, bridge_php) -> None:
    _catalogue(bridge_db, bridge_library)
    bridge_db.user("noshare", group=bridge_db.group("noshare", can_access_music=1, can_browse_collections=1))
    bridge_db.user("nobrowse", group=bridge_db.group("nobrowse", can_access_music=1, can_share=1, can_create_collections=1))
    bridge_db.user("musiconly", group=bridge_db.group("musiconly", can_access_music=1, can_share=1))
    bridge_db.user("visitor", guest=True)
    result = bridge_php.run(r"""
    $links = new GuestLinks($db);
    $actions = new CatalogActions($db);
    $author = identity($db, 'author');
    $shared = $actions->createCollection($author, ['name' => 'Shared', 'media_kind' => 'music'])['id'];
    $actions->setCollectionShared($author, ['collection_id' => $shared, 'shared' => true]);
    $private = $actions->createCollection($author, ['name' => 'Private', 'media_kind' => 'music'])['id'];
    $own = $actions->createCollection(identity($db, 'nobrowse'), ['name' => 'Own', 'media_kind' => 'music'])['id'];
    $make = fn (string $who, string $kind, int $id, array $more = []) => attempt(fn () =>
        $links->issue(identity($db, $who), ['target_kind' => $kind, 'target_id' => $id] + $more, 'http://media.test')['label']);
    out([
        'guest_account' => $make('visitor', 'directory', MUSIC_FOLDER),
        'other_private_list' => $make('other', 'collection', $private),
        'other_shared_list' => $make('other', 'collection', $shared),
        'nobrowse_shared_list' => $make('nobrowse', 'collection', $shared),
        'nobrowse_own_list' => $make('nobrowse', 'collection', $own),
        'musiconly_film_folder' => $make('musiconly', 'directory', FILM_FOLDER),
        'musiconly_music_folder' => $make('musiconly', 'directory', MUSIC_FOLDER),
        'musiconly_film' => $make('musiconly', 'item', FILM),
        'musiconly_track' => $make('musiconly', 'item', TRACK),
        'too_long' => $make('author', 'directory', MUSIC_FOLDER, ['days' => 91]),
        'bad_kind' => $make('author', 'file', MUSIC_FOLDER),
        'missing' => $make('author', 'directory', 999999),
        'cannot_share' => attempt(fn () => $actions->assertCanShare(identity($db, 'noshare'))),
        'links' => (int) $db->query('SELECT COUNT(*) FROM guest_links')->fetchColumn(),
    ]);
    """.replace("MUSIC_FOLDER", str(bridge_db.directory_id("Abel", "music")))
       .replace("FILM_FOLDER", str(bridge_db.directory_id("Dorn (2021)", "movies")))
       .replace("FILM)", f"{bridge_db.item_id('Alder (1979).mkv')})").replace("TRACK", str(bridge_db.item_id("Quill/01 - Boatsman.mp3"))))
    assert result["guest_account"]["error"] == "BridgeAuthorizationException"
    assert result["other_private_list"]["error"] == "CatalogItemNotFoundException"
    assert result["other_shared_list"] == {"ok": True, "value": "Shared"}
    # Without the right to browse other people's lists the link would be dead on its first visit.
    assert result["nobrowse_shared_list"]["error"] == "BridgeAuthorizationException"
    assert result["nobrowse_own_list"] == {"ok": True, "value": "Own"}
    assert result["musiconly_film_folder"]["error"] == "BridgeAuthorizationException"
    assert result["musiconly_music_folder"] == {"ok": True, "value": "Abel"}
    assert result["musiconly_film"]["error"] == "BridgeAuthorizationException"
    assert result["musiconly_track"] == {"ok": True, "value": "01 - Boatsman"}
    for key in ("too_long", "bad_kind"):
        assert result[key]["error"] == "BridgeRequestException", key
    assert result["missing"]["error"] == "CatalogItemNotFoundException"
    assert result["cannot_share"]["error"] == "BridgeAuthorizationException"
    assert result["links"] == 4


def test_the_guest_page_needs_no_session_and_is_given_none(bridge_http, bridge_db, bridge_library, bridge_php) -> None:
    _catalogue(bridge_db, bridge_library)
    token = bridge_php.run(r"""
    out((new GuestLinks($db))->issue(identity($db, 'author'), ['target_kind' => 'directory', 'target_id' => FOLDER, 'max_downloads' => 5], 'http://media.test')['token']);
    """.replace("FOLDER", str(bridge_db.directory_id("Abel", "music"))))
    visitor = bridge_http.client()
    opened = visitor.post("guest", {"token": token})
    assert opened.status == 200 and opened.json["guest"]["label"] == "Abel"
    assert visitor.cookie("TRYHACKXTESTSESSID") is None
    item = opened.json["guest"]["items"][0]["id"]
    grant = visitor.request("POST", "guest_file", {"token": token, "media_item_id": item, "inline": True},
                            {"X-CSRF-Token": ""})
    assert grant.status == 200 and grant.json["transfer"]["url"].startswith("/media-transfer/v1/files/")
    assert visitor.cookie("TRYHACKXTESTSESSID") is None
    assert visitor.post("guest", {"token": "x" * 32}).status == 404
    # In an address the key would stand in the log of every web server on the way.
    assert visitor.get("guest", token=token).status == 405
    assert visitor.request("POST", "guest_file", {"token": token, "media_item_id": bridge_db.item_id("Loose.mp3")}).status == 404


# -- playlist imports ----------------------------------------------------------------------------------


IMPORT = r"""
$actions = new CatalogActions($db);
$importer = new PlaylistImporter($db, $actions);
$me = identity($db, 'author');
"""


def test_an_uploaded_playlist_waits_for_a_person_and_then_becomes_a_list(bridge_db, bridge_library, bridge_php) -> None:
    _catalogue(bridge_db, bridge_library)
    playlist = "\n".join([
        "#EXTM3U",
        "#TRYHACKX-SOURCE:MARK",
        "#EXTINF:210,Abel - Dancing Quill",
        "C:\\Music\\Abel\\Arcades\\01 - Dancing Quill.mp3",
        "#EXTINF:200,Quill - Boatsman",
        "/home/me/music/01 - Boatsman.mp3",
        "nowhere/Missing Track.mp3",
        f"tryhackx:item:{bridge_db.item_id('Loose.mp3')}",
        f"tryhackx:item:{bridge_db.item_id('Alder (1979).mkv')}",
    ])
    result = bridge_php.run(IMPORT + r"""
    $started = $importer->start($me, str_replace('MARK', $actions->installation(), PLAYLIST), 'Wieczór.m3u', 'music');
    $id = $started['import_id'];
    $ambiguous = array_values(array_filter($started['entries'], static fn (array $e): bool => $e['state'] === 'ambiguous'))[0];
    $stranger = attempt(fn () => $importer->status(identity($db, 'other'), $id));
    $outside = attempt(fn () => $importer->resolve($me, ['entry_id' => $ambiguous['id'], 'media_item_id' => OUTSIDE]));
    $chosen = $importer->resolve($me, ['entry_id' => $ambiguous['id'], 'media_item_id' => $ambiguous['candidates'][1]['id']]);
    $applied = $importer->apply($me, $id, []);
    $again = $importer->apply($me, $id, []);
    $page = $actions->collectionPage($me, $applied['collection_id']);
    out(['counts' => $started['counts'], 'name' => $started['collection_name'], 'candidates' => count($ambiguous['candidates']),
         'candidate_keys' => array_keys($ambiguous['candidates'][0]), 'stranger' => $stranger, 'outside' => $outside,
         'chosen' => $chosen['state'], 'applied' => [$applied['kind'], $applied['written']],
         'again' => [$again['already_applied'] ?? false, $again['collection_id'] === $applied['collection_id']],
         'list' => [$page['collection']['name'], array_column($page['items'], 'relative_path')],
         'lists' => (int) $db->query('SELECT COUNT(*) FROM user_collections')->fetchColumn(),
         'pending' => $importer->pending($me)]);
    """.replace("PLAYLIST", json.dumps(playlist)).replace("OUTSIDE", str(bridge_db.item_id("Abel/Arcades/02 - Money.mp3"))))
    # One by file name, one named twice in the library, one nowhere, one by our own id; the film id is not music.
    assert result["counts"] == {"matched": 2, "ambiguous": 1, "missing": 2, "skipped": 0}
    assert result["name"] == "Wieczór" and result["candidates"] == 2
    assert sorted(result["candidate_keys"]) == ["artist", "folder", "id", "title"]
    assert result["stranger"]["error"] == "CatalogItemNotFoundException"
    assert result["outside"]["error"] == "BridgeRequestException"
    assert result["chosen"] == "matched" and result["applied"] == ["playlist", 3]
    assert result["again"] == [True, True] and result["lists"] == 1
    assert result["list"][0] == "Wieczór"
    assert result["list"][1][0] == "Abel/Arcades/01 - Dancing Quill.mp3" and result["list"][1][2] == "Loose.mp3"
    assert result["pending"] == []


def test_importing_ratings_adds_to_what_is_there_and_takes_nothing_away(bridge_db, bridge_library, bridge_php) -> None:
    """A file of ratings cleared favourites, a file of favourites nulled ratings."""
    _catalogue(bridge_db, bridge_library)
    author = bridge_db.value("SELECT id FROM users WHERE username = 'author'")
    quill, money, loose = (bridge_db.item_id(path) for path in
                           ("Quill/01 - Boatsman.mp3", "Abel/Arcades/02 - Money.mp3", "Loose.mp3"))
    bridge_db.user("norate", group=bridge_db.group("norate", can_access_music=1, can_favorite=1))
    bridge_db.insert("user_ratings", user_id=author, media_item_id=quill, rating=None, favorite=1)
    bridge_db.insert("user_ratings", user_id=author, media_item_id=money, rating=4.5, favorite=0)
    ratings = "\n".join([
        "media_item_id,fingerprint,media_kind,title,artist,rating,favorite,source",
        f"{quill},,audio,Boatsman,Quill,3.5,0,MARK",
        f"{money},,audio,Money,Abel,,1,MARK",
        f"{loose},,audio,Loose,,5,1,MARK",
    ])
    result = bridge_php.run(IMPORT + r"""
    $started = $importer->start($me, str_replace('MARK', $actions->installation(), RATINGS), 'oceny.csv', 'music');
    $applied = $importer->apply($me, $started['import_id'], []);
    $norate = attempt(fn () => $importer->start(identity($db, 'norate'), RATINGS, 'oceny.csv', 'music'));
    out(['kind' => $started['kind'], 'applied' => $applied['written'], 'norate' => $norate,
         'rows' => $db->query('SELECT media_item_id, rating, favorite FROM user_ratings WHERE user_id = ' . $me->userId . ' ORDER BY media_item_id')->fetchAll(PDO::FETCH_NUM),
         'other_rows' => (int) $db->query('SELECT COUNT(*) FROM user_ratings WHERE user_id <> ' . $me->userId)->fetchColumn()]);
    """.replace("RATINGS", json.dumps(ratings)))
    assert result["kind"] == "ratings" and result["applied"] == 3
    assert result["norate"]["error"] == "BridgeAuthorizationException"
    rows = {int(row[0]): (None if row[1] is None else float(row[1]), int(row[2])) for row in result["rows"]}
    assert rows == {quill: (3.5, 1), money: (4.5, 1), loose: (5.0, 1)}
    assert result["other_rows"] == 0


def test_finished_imports_are_forgotten_and_open_ones_are_capped(bridge_db, bridge_library, bridge_php) -> None:
    """Nothing ever deleted an import: up to 5000 rows per upload, for good."""
    _catalogue(bridge_db, bridge_library)
    author = bridge_db.value("SELECT id FROM users WHERE username = 'author'")
    for status, age in (("applied", 31), ("discarded", 31), ("applied", 5), ("review", 91), ("review", 60)):
        import_id = bridge_db.insert("playlist_imports", user_id=author, kind="playlist", source_name=f"{status}-{age}",
                                     media_kind="music", status=status)
        bridge_db.insert("playlist_import_entries", import_id=import_id, raw_label="x", state="missing")
        bridge_db.execute("UPDATE playlist_imports SET updated_at = DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL %s DAY) WHERE id = %s",
                          (age, import_id))
    result = bridge_php.run(IMPORT + r"""
    $upload = fn () => attempt(fn () => $importer->start($me, "Loose.mp3\n", 'x.m3u', 'music')['import_id']);
    $first = $upload();
    $left = $db->query('SELECT source_name FROM playlist_imports ORDER BY source_name')->fetchAll(PDO::FETCH_COLUMN);
    $entries = (int) $db->query('SELECT COUNT(*) FROM playlist_import_entries')->fetchColumn();
    $more = [];
    for ($i = 0; $i < 9; $i++) { $more[] = $upload()['ok']; }
    out(['first' => $first['ok'], 'left' => $left, 'entries' => $entries, 'more' => $more,
         'discard' => $importer->discard($me, $first['value'])['success'], 'after_discard' => $upload()['ok']]);
    """)
    assert result["first"] is True
    assert result["left"] == ["applied-5", "review-60", "x.m3u"]
    assert result["entries"] == 3
    # Ten may wait at once: the one from sixty days ago, the first upload, eight more — the ninth is refused.
    assert result["more"] == [True] * 8 + [False]
    assert result["discard"] is True and result["after_discard"] is True


# -- the weekly digest ------------------------------------------------------------------------------------


DIGEST = r"""
$digest = new LibraryDigest($db, $mailer, 'http://media.test/');
"""


def test_the_digest_reports_what_entered_the_catalogue_not_what_a_scan_touched(bridge_db, bridge_library, bridge_php) -> None:
    """"New" is what came since, and not what a scan has seen since: that was the whole library, every week."""
    _catalogue(bridge_db, bridge_library)
    bridge_db.user("musiconly", group=bridge_db.group("musiconly", can_access_music=1))
    bridge_db.execute("UPDATE media_items SET created_at = '2026-01-01 00:00:00'")
    for path in ("Loose.mp3", "Alder (1979).mkv"):
        bridge_db.execute("UPDATE media_items SET created_at = CURRENT_TIMESTAMP(6) WHERE id = %s", (bridge_db.item_id(path),))
    # A scan that finds nothing new still stamps everything it saw.
    bridge_library.scan("music", "music", MUSIC)
    for name in ("author", "musiconly", "other"):
        user = bridge_db.value("SELECT id FROM users WHERE username = %s", (name,))
        if name != "other":
            bridge_db.insert("user_digests", user_id=user, frequency="weekly")
    result = bridge_php.run(DIGEST + r"""
    $since = $db->query('SELECT DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL 7 DAY)')->fetchColumn();
    $news = fn (string $who) => $digest->news(identity($db, $who)->userId, $since);
    $run = $digest->run();
    $second = $digest->run();
    $forced = $digest->run(true);
    out(['author' => $news('author'), 'musiconly' => $news('musiconly'), 'run' => $run, 'second' => $second, 'forced' => $forced]);
    """)
    author = {row["kind"]: (row["count"], row["titles"]) for row in result["author"]["libraries"]}
    assert author == {"music": (1, ["Loose"]), "movies": (1, ["Alder (1979)"])}
    assert result["author"]["total"] == 2
    # An account without the film library is not told about films.
    assert [row["kind"] for row in result["musiconly"]["libraries"]] == ["music"]
    assert result["run"]["sent"] == 2 and sorted(result["run"]["recipients"]) == ["author", "musiconly"]
    assert result["run"]["failed"] == 0 and result["run"]["deferred"] == 0
    assert result["second"]["sent"] == 0 and result["second"]["skipped"] == 2
    # "Send now" ignores the week — but not somebody who got the message a moment ago.
    assert result["forced"]["sent"] == 0
    mail = bridge_php.mail()
    assert len(mail) == 2
    film_mail = [message for message in mail if "Alder" in message]
    assert len(film_mail) == 1 and "To: <author@example.test>" in film_mail[0]
    assert all("Abel" not in message for message in mail), "what a scan merely saw again is not news"


def test_a_digest_run_inside_a_request_stops_at_its_budget(bridge_db, bridge_library, bridge_php) -> None:
    _catalogue(bridge_db, bridge_library)
    for name in ("author", "other"):
        bridge_db.insert("user_digests", user_id=bridge_db.value("SELECT id FROM users WHERE username = %s", (name,)),
                         frequency="weekly", covered_until="2026-01-01 00:00:00")
    result = bridge_php.run(DIGEST + r"""
    $first = $digest->run(true, null, -1.0);
    $second = $digest->run(true, null, 30.0);
    out(['first' => [$first['sent'], $first['deferred']], 'second' => [$second['sent'], $second['deferred']]]);
    """)
    assert result["first"] == [0, 2]
    assert result["second"] == [2, 0]


def test_the_digest_command_says_when_mail_could_not_be_sent(bridge_db, bridge_library, bridge_http, tmp_path) -> None:
    """It printed three numbers, left the failures out and exited 0 even when every send had failed."""
    _catalogue(bridge_db, bridge_library)
    bridge_db.insert("user_digests", user_id=bridge_db.value("SELECT id FROM users WHERE username = 'author'"),
                     frequency="weekly", covered_until="2026-01-01 00:00:00")
    def digest(config):
        return run_php(str(PHP_INTEGRATION / "stage" / "digest.php"), error_log=tmp_path / "php-error.log", env=dict(os.environ, TRYHACKX_BRIDGE_CONFIG=str(config)))

    blocked = tmp_path / "spool-is-a-file"
    blocked.write_text("x", encoding="utf-8")
    # The same configuration, with a spool that cannot be written to.
    broken_config = tmp_path / "broken.php"
    broken_config.write_text(
        "<?php\n$config = require " + json.dumps(str(bridge_http.work / "bridge-config.php")) + ";\n"
        "$config['mail']['spool_path'] = " + json.dumps(str(blocked)) + ";\nreturn $config;\n",
        encoding="utf-8",
    )
    failed = digest(broken_config)
    assert failed.returncode == 1
    assert "nie udało się: 1" in failed.stdout and "author" in failed.stderr
    sent = digest(bridge_http.work / "bridge-config.php")
    assert sent.returncode == 0 and "Wysłano: 1, nie udało się: 0" in sent.stdout
