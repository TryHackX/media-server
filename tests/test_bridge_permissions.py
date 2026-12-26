"""Who may do what: every action of the bridge against five kinds of account, over HTTP.

One table. An action added to Actions.php without a line here fails, and so does a check that is taken out of the code:
the status of its line changes for the account it stops.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from bridge_harness import TEST_PASSWORD, settle_code, totp
from php_runner import php

ACCOUNTS = ("guest", "musician", "listener", "operator", "owner")
SONGS = ["Abel/01 - Money.mp3", "Abel/02 - Waterhen.mp3", "Loose.flac"]
FILMS = ["Alder (1979).mkv", "Fernway/Fernway - 1x01.mkv", "Fernway/Fernway - 1x02.mkv"]
GONE = 999_999
# How a script of the page names an action.
CALLED = re.compile(r'[?&]action=([a-z0-9_]+)|\baction: "([a-z0-9_]+)"|\b(?:post|ask|tell)(?:<[^(]*>)?\(\s*"([a-z0-9_]+)"')

# Action, method, what is sent ("@name" is an object of the world below) and the status for the shared guest
# account, one that may only listen to music, an ordinary one, an administrator and a super administrator.
# Whoever may do a thing gets a 404 or 422 about an object that is not there, whoever may not a 403:
# the table can be walked by one account after another without anything being used up.
TABLE: list[tuple[str, str, dict[str, Any], str]] = [
    # -- before anybody signs in
    ("auth_state", "GET", {}, "200 200 200 200 200"),
    ("health", "GET", {}, "503 503 503 503 503"),
    ("captcha_challenge", "GET", {}, "200 200 200 200 200"),
    ("captcha_pass", "POST", {"token": "x"}, "422 422 422 422 422"),
    ("activate", "POST", {"token": "x"}, "404 404 404 404 404"),
    ("resend_activation", "POST", {"email": "nobody@example.test"}, "200 200 200 200 200"),
    ("email_change_confirm", "POST", {"token": "x"}, "404 404 404 404 404"),
    ("password_forgotten", "POST", {"email": "nobody@example.test"}, "200 200 200 200 200"),
    ("password_link", "POST", {"token": "x"}, "404 404 404 404 404"),
    ("register", "POST", {"username": "new", "email": "new@example.test", "password": "a long password"}, "422 422 422 422 422"),
    ("login_2fa", "POST", {"code": "000000"}, "422 422 422 422 422"),
    ("device_code", "POST", {}, "201 201 201 201 201"),
    ("device_code_state", "POST", {}, "200 200 200 200 200"),
    ("guest", "POST", {"token": "x"}, "404 404 404 404 404"),
    ("guest_file", "POST", {"token": "x", "media_item_id": "@song"}, "404 404 404 404 404"),
    # -- the session and the account
    ("session", "GET", {}, "200 200 200 200 200"),
    ("sessions", "GET", {}, "200 200 200 200 200"),
    ("sessions", "GET", {"user_id": "@keeper"}, "200 200 200 200 200"),
    ("session_revoke", "POST", {"session_id": "@gone"}, "422 422 422 422 422"),
    ("account", "GET", {}, "200 200 200 200 200"),
    ("account", "GET", {"username": "keeper"}, "403 403 404 200 200"),
    ("account_entries", "GET", {"section": "recent"}, "200 200 200 200 200"),
    ("profile_search", "GET", {"query": "keep"}, "403 403 200 200 200"),
    ("confirm_password", "POST", {"password": "wrong"}, "422 422 422 422 422"),
    ("device_login", "POST", {"code": "ABCDEF"}, "404 404 404 404 404"),
    ("profile_visibility", "POST", {"public": False}, "403 422 422 422 422"),
    ("account_preferences", "POST", {"preferences": {"language": "pl"}}, "200 200 200 200 200"),
    ("account_password", "POST", {"current_password": "wrong", "new_password": "a long password", "new_password_confirm": "a long password"}, "403 422 422 422 422"),
    ("account_email_request", "POST", {"email": "other@example.test", "current_password": "wrong"}, "403 422 422 422 422"),
    ("twofa", "GET", {}, "200 200 200 200 200"),
    ("twofa_begin", "POST", {"current_password": "wrong"}, "403 422 422 422 422"),
    ("twofa_confirm", "POST", {"code": "000000"}, "403 422 422 422 422"),
    ("twofa_disable", "POST", {"current_password": "wrong", "code": "000000"}, "403 422 422 422 422"),
    ("twofa_recovery", "POST", {"current_password": "wrong", "code": "000000"}, "403 422 422 422 422"),
    ("digest", "GET", {}, "200 200 200 200 200"),
    ("digest_subscribe", "POST", {"frequency": "off"}, "200 200 200 200 200"),
    # -- the library
    ("browse", "GET", {"kind": "music"}, "200 200 200 200 200"),
    ("browse", "GET", {"kind": "movies"}, "200 403 200 200 200"),
    ("library_filters", "GET", {"kind": "movies"}, "200 403 200 200 200"),
    ("queue", "GET", {"kind": "music", "directory_id": "@songs"}, "200 200 200 200 200"),
    ("item", "GET", {"kind": "movies", "id": "@film"}, "200 403 200 200 200"),
    ("item", "GET", {"kind": "music", "id": "@film"}, "404 404 404 404 404"),
    ("up_next", "GET", {"media_item_id": "@film"}, "200 403 200 200 200"),
    ("home", "GET", {}, "200 200 200 200 200"),
    ("home_dismiss", "POST", {"media_item_id": "@film"}, "403 422 422 422 422"),
    ("continue_dismiss", "POST", {"media_item_id": "@film"}, "200 403 200 200 200"),
    ("preview", "GET", {"media_item_id": "@film"}, "302 403 302 302 302"),
    ("preview", "GET", {"media_item_id": "@song"}, "302 302 302 302 302"),
    ("rating", "POST", {"media_item_id": "@song", "rating": 4}, "403 403 200 200 200"),
    ("rating", "POST", {"media_item_id": "@film", "favorite": True}, "403 403 200 200 200"),
    ("favorites", "POST", {"media_item_ids": ["@song", "@film"], "favorite": True}, "403 403 200 200 200"),
    ("ratings_export", "GET", {}, "200 200 200 200 200"),
    ("playback", "POST", {"media_item_id": "@song", "event": "start"}, "200 200 200 200 200"),
    ("playback", "POST", {"media_item_id": "@film", "event": "start"}, "200 403 200 200 200"),
    ("track_choice", "POST", {"media_item_id": "@film", "subtitles": {"off": True}}, "200 403 200 200 200"),
    ("playback_queues", "GET", {}, "200 200 200 200 200"),
    ("playback_queue_save", "POST", {}, "422 422 422 422 422"),
    ("playback_queue_claim", "POST", {"device_id": "device-1234567890"}, "422 422 422 422 422"),
    ("playback_queue_forget", "POST", {"device_id": "device-1234567890"}, "422 422 422 422 422"),
    ("visualizer_favorites", "GET", {}, "200 200 200 200 200"),
    ("visualizer_favorites_save", "POST", {"visualizer_id": "unknown", "presets": []}, "403 422 422 422 422"),
    ("metadata", "POST", {"media_item_id": "@gone", "title": "New"}, "403 403 403 404 404"),
    ("corrections", "POST", {"changes": [{"genre": "Rock", "media_item_ids": ["@gone"]}]}, "403 403 403 404 404"),
    ("artwork", "POST", {"media_item_id": "@gone", "action": "remove"}, "403 403 403 404 404"),
    # -- what is taken away
    ("file", "POST", {"media_item_id": "@song", "inline": True}, "200 200 200 200 200"),
    ("file", "POST", {"media_item_id": "@song", "inline": False}, "403 403 200 200 200"),
    ("file", "POST", {"media_item_id": "@film", "inline": True}, "200 403 200 200 200"),
    ("stereo", "POST", {"media_item_id": "@film"}, "200 403 200 200 200"),
    ("subtitle_shift", "POST", {"media_item_id": "@film", "track": {"language": "pol"}, "shift_ms": 500}, "200 403 200 200 200"),
    ("archive", "POST", {"media_item_ids": ["@song"]}, "403 403 200 200 200"),
    ("directory_archive", "POST", {"kind": "music", "directory_id": "@songs"}, "403 403 200 200 200"),
    ("directory_archive", "POST", {"kind": "movies", "directory_id": "@films"}, "403 403 200 200 200"),
    ("search_archive", "POST", {"kind": "music", "directory_id": "@songs", "query": "money"}, "403 403 200 200 200"),
    ("collection_archive", "POST", {"collection_id": "@open"}, "403 403 200 200 200"),
    # -- playlists, imports and guest links
    ("collections", "GET", {}, "200 200 200 200 200"),
    ("collections", "GET", {"owner": "keeper"}, "422 422 422 422 422"),
    ("collection", "GET", {"collection_id": "@open"}, "403 403 200 200 200"),
    ("collection", "GET", {"collection_id": "@hers"}, "404 404 404 404 404"),
    ("collection_preview", "GET", {"collection_id": "@open"}, "403 403 404 404 404"),
    ("collection_export", "GET", {"collection_id": "@open"}, "403 403 200 200 200"),
    ("collection_create", "POST", {"name": "x", "media_kind": "music"}, "403 403 422 422 422"),
    ("collection_count", "POST", {"media_kind": "music", "rules": {"favorite": "yes"}}, "403 403 200 200 200"),
    ("collection_update", "POST", {"collection_id": "@open", "name": "Mine now"}, "403 403 404 404 404"),
    ("collection_delete", "POST", {"collection_id": "@open"}, "404 404 404 404 404"),
    ("collection_share", "POST", {"collection_id": "@open", "shared": True}, "403 403 404 404 404"),
    ("collection_item", "POST", {"collection_id": "@open", "media_item_id": "@song"}, "403 403 404 404 404"),
    ("collection_move", "POST", {"collection_id": "@open", "media_item_id": "@song", "position": 1}, "403 403 422 422 422"),
    ("collection_rating", "POST", {"collection_id": "@open", "rating": 4}, "403 403 200 200 200"),
    ("collection_artwork", "POST", {"collection_id": "@open", "action": "remove"}, "403 403 404 404 404"),
    ("imports", "GET", {}, "200 200 200 200 200"),
    ("import_start", "POST", {"content": "", "source_name": "x.m3u", "media_kind": "music"}, "422 422 422 422 422"),
    ("import_resolve", "POST", {"import_id": "@gone"}, "422 422 422 422 422"),
    ("import_apply", "POST", {"import_id": "@gone"}, "404 404 404 404 404"),
    ("import_discard", "POST", {"import_id": "@gone"}, "404 404 404 404 404"),
    ("guest_links", "GET", {}, "200 200 200 200 200"),
    ("guest_link_create", "POST", {"target_kind": "directory", "target_id": "@gone"}, "403 403 404 404 404"),
    ("guest_link_revoke", "POST", {"link_id": "@gone"}, "200 200 200 200 200"),
    ("admin_guest_links", "GET", {}, "403 403 403 200 200"),
    ("admin_guest_link_revoke", "POST", {"link_id": "@gone"}, "403 403 403 404 404"),
    # -- the panel
    ("admin", "GET", {}, "403 403 403 200 200"),
    ("admin_activity", "GET", {}, "403 403 403 200 200"),
    ("admin_health", "GET", {}, "403 403 403 200 200"),
    ("admin_backup", "POST", {}, "403 403 403 503 503"),
    ("admin_indexing_status", "GET", {}, "403 403 403 200 200"),
    ("admin_duplicates", "GET", {}, "403 403 403 200 200"),
    ("admin_title_folders", "GET", {}, "403 403 403 200 200"),
    ("admin_title_folder_works", "GET", {"folder": "Fernway"}, "403 403 403 200 200"),
    ("admin_title_lookups", "GET", {}, "403 403 403 200 200"),
    ("admin_title_folder_decide", "POST", {"folder": "Nowhere", "decision": "skip"}, "403 403 403 422 422"),
    ("admin_title_lookup_decide", "POST", {"lookup_id": "@gone", "decision": "skip"}, "403 403 403 422 422"),
    ("admin_settings", "POST", {"download_rate_limit": -1}, "403 403 403 422 422"),
    ("admin_settings", "POST", {"session_idle_days": 0}, "403 403 403 422 422"),
    ("admin_user_create", "POST", {"username": "x", "email": "x@example.test", "password": "a long password", "role": "user"}, "403 403 403 422 422"),
    ("admin_user_create", "POST", {"username": "x", "email": "x@example.test", "password": "a long password", "role": "admin"}, "403 403 403 422 422"),
    ("admin_user_update", "POST", {"user_id": "@gone", "role": "user"}, "403 403 403 404 404"),
    ("admin_user_update", "POST", {"user_id": "@boss", "role": "user"}, "403 403 403 403 422"),
    ("admin_user_activate", "POST", {"user_id": "@gone"}, "403 403 403 404 404"),
    ("admin_user_delete", "POST", {"user_id": "@gone"}, "403 403 403 404 404"),
    ("admin_user_delete", "POST", {"user_id": "@boss"}, "403 403 403 403 422"),
    ("admin_user_resend_activation", "POST", {"user_id": "@gone"}, "403 403 403 404 404"),
    ("admin_user_password_link", "POST", {"user_id": "@keeper"}, "403 403 403 200 200"),
    ("admin_user_password_link", "POST", {"user_id": "@boss"}, "403 403 403 403 422"),
    ("admin_user_twofa_reset", "POST", {"user_id": "@keeper"}, "403 403 403 200 200"),
    ("admin_user_twofa_reset", "POST", {"user_id": "@boss"}, "403 403 403 403 422"),
    ("admin_group_save", "POST", {"name": ""}, "403 403 403 422 422"),
    ("admin_group_delete", "POST", {"id": "@gone"}, "403 403 403 404 404"),
    ("admin_stepup_release", "POST", {"subject": "nobody"}, "403 403 403 422 422"),
    ("admin_scan", "POST", {"root": "Bad root", "kind": "music"}, "403 403 403 422 422"),
    ("admin_scan", "POST", {"directory_id": "@gone", "kind": "music"}, "403 403 403 404 404"),
    ("admin_metadata", "POST", {"limit": 0}, "403 403 403 422 422"),
    ("admin_metadata_retry", "POST", {"media_item_id": "@gone"}, "403 403 403 404 404"),
    ("admin_title_worker", "POST", {"limit": 0}, "403 403 403 422 422"),
    ("admin_subtitles", "POST", {}, "403 403 403 503 503"),
    ("admin_stats", "POST", {"hours": 0}, "403 403 403 422 422"),
    ("digest_send", "POST", {}, "403 403 403 200 200"),
]


def world(database: Any, library: Any) -> dict[str, int]:
    library.scan("music", "music", SONGS)
    library.scan("movies", "movies", FILMS)
    database.setting("stepup_enabled", "0")
    database.setting("guest_links_enabled", "1")
    database.user("guest", guest=True, group="guest")
    database.user("musician", group=database.group("music-only", can_access_music=1))
    database.user("listener")
    database.user("operator", role="admin")
    database.user("owner", role="super_admin")
    keeper = database.user("keeper")
    database.execute("UPDATE users SET profile_public = 0 WHERE id = %s", (keeper,))
    things = {
        "song": database.item_id(SONGS[0]), "film": database.item_id(FILMS[0]),
        "songs": database.directory_id("Abel", "music"), "films": database.directory_id("Fernway", "movies"),
        "gone": GONE, "boss": database.value("SELECT id FROM users WHERE username = 'owner'"), "keeper": keeper,
    }
    for name, shared in (("hers", 0), ("open", 1)):
        things[name] = database.insert("user_collections", user_id=keeper, name=name, media_kind="music", is_shared=shared)
        database.insert("user_collection_items", collection_id=things[name], media_item_id=things["song"], position=1)
    return things


def _fill(value: Any, things: dict[str, int]) -> Any:
    if isinstance(value, dict):
        return {key: _fill(part, things) for key, part in value.items()}
    if isinstance(value, list):
        return [_fill(part, things) for part in value]
    return things[value[1:]] if isinstance(value, str) and value.startswith("@") else value


@pytest.mark.parametrize("account", ACCOUNTS)
def test_every_action_answers_each_kind_of_account_as_the_table_says(bridge_http, bridge_db, bridge_library, account: str) -> None:
    things = world(bridge_db, bridge_library)
    said_before = len(bridge_http.errors())
    client = bridge_http.client()
    assert client.sign_in(account).status == 200 and client.confirm().status == 200
    column = ACCOUNTS.index(account)
    wrong = []
    for action, method, sent, statuses in TABLE:
        filled = _fill(sent, things)
        answer = client.get(action, **filled) if method == "GET" else client.post(action, filled)
        if answer.status != int(statuses.split()[column]):
            wrong.append(f"{action} {sent}: {answer.status} {answer.json}, not {statuses.split()[column]}")
    assert wrong == []
    assert client.post("logout").status == 200
    assert "Warning" not in bridge_http.errors()[said_before:]


def test_the_table_has_a_line_for_every_action() -> None:
    asked = php("out(array_map(static fn (array $rule): array => [$rule[0], $rule[1]], Actions::TABLE));")
    assert {action for action, *_rest in TABLE} | {"login", "logout"} == set(asked)
    for action, method, _sent, statuses in TABLE:
        guest, musician, listener, *operators = statuses.split()
        assert method == asked[action][0], action
        if asked[action][1] == "admin":
            assert (guest, musician, listener) == ("403", "403", "403"), action
        if asked[action][1] == "person":
            assert guest == "403" and "403" not in (musician, listener, *operators), action


def test_the_page_calls_every_action_and_no_other() -> None:
    called = {("health",)}
    for script in (Path(__file__).resolve().parents[1] / "frontend" / "src").rglob("*.ts"):
        if "visualizations" not in script.parts and not script.name.endswith(".test.ts"):
            text = script.read_text(encoding="utf-8")
            called |= set(CALLED.findall(text))
    assert {name for names in called for name in names if name} == set(php("out(Actions::TABLE);"))


def test_a_library_closed_to_a_group_is_closed_at_every_door_and_for_that_reason(bridge_http, bridge_db, bridge_library) -> None:
    """The group has every other right, so nothing else can be what stops it."""
    things = world(bridge_db, bridge_library)
    rights = ["can_access_music", "can_rate", "can_favorite", "can_download_file", "can_download_selection", "can_download_folder",
              "can_download_library", "can_stream_compat", "can_create_collections", "can_share"]
    bridge_db.user("child", group=bridge_db.group("child", **dict.fromkeys(rights, 1)))
    client = bridge_http.client()
    assert client.sign_in("child").status == 200
    film, folder = things["film"], things["films"]
    doors = [
        client.get("browse", kind="movies"), client.get("library_filters", kind="movies"), client.get("up_next", media_item_id=film),
        client.get("item", kind="movies", id=film),
        client.get("queue", kind="movies", directory_id=folder), client.get("preview", media_item_id=film),
        client.post("search_archive", {"kind": "movies", "directory_id": folder, "query": "fernway"}),
        client.post("directory_archive", {"kind": "movies", "directory_id": folder}), client.post("archive", {"media_item_ids": [film]}),
        client.post("file", {"media_item_id": film, "inline": True}), client.post("file", {"media_item_id": film, "inline": False}),
        client.post("stereo", {"media_item_id": film}), client.post("rating", {"media_item_id": film, "rating": 4}),
        client.post("playback", {"media_item_id": film, "event": "start"}),
    ]
    refused = {"error": "forbidden", "message": "Ta biblioteka jest niedostępna dla Twojej grupy."}
    assert [(door.status, door.json) for door in doors] == [(403, refused)] * len(doors)


def test_what_gives_lasting_access_asks_for_the_password_again(bridge_http, bridge_db, bridge_library) -> None:
    """A minute at an open panel is not enough to make a second owner."""
    things = world(bridge_db, bridge_library)
    pair = {"password": TEST_PASSWORD, "password_confirm": TEST_PASSWORD}
    listener = bridge_db.value("SELECT id FROM users WHERE username = 'listener'")
    lasting = [
        ("admin_user_create", {"username": "second", "role": "super_admin", **pair}), ("admin_user_update", {"user_id": listener, "role": "admin"}),
        ("admin_user_update", {"user_id": listener, **pair}), ("admin_user_twofa_reset", {"user_id": listener}),
        ("admin_settings", {"registration_enabled": True}), ("admin_user_delete", {"user_id": things["keeper"], "confirm_username": "keeper"}),
    ]
    client = bridge_http.client()
    assert client.sign_in("owner").status == 200
    before = (bridge_db.rows("SELECT * FROM users ORDER BY id"), bridge_db.rows("SELECT * FROM app_settings ORDER BY setting_key"))
    asked = {"error": "confirm_password", "message": "Podaj swoje hasło, aby to zrobić.", "two_factor": False}
    assert [(answer.status, answer.json) for answer in (client.post(*one) for one in lasting)] == [(403, asked)] * len(lasting)
    assert before == (bridge_db.rows("SELECT * FROM users ORDER BY id"), bridge_db.rows("SELECT * FROM app_settings ORDER BY setting_key"))
    # What changes nobody's access is not asked about.
    assert client.post("admin_user_create", {"username": "plain", "role": "user", **pair}).status == 201
    assert client.post("admin_user_update", {"user_id": listener, "role": "user", "is_active": True}).status == 200
    assert client.post("admin_settings", {"registration_enabled": False, "download_rate_limit": 5}).status == 200
    assert client.post("admin_user_delete", {"user_id": things["keeper"], "dry_run": True}).status == 200

    assert client.confirm("wrong").status == 422 and client.confirm().status == 200
    assert [client.post(*one).status for one in lasting] == [201, 200, 200, 200, 200, 200]
    bridge_http.edit_session(client, r"confirmed_until\|i:\d+", "confirmed_until|i:1")
    assert client.post("admin_user_twofa_reset", {"user_id": listener}).json["error"] == "confirm_password"


def test_saving_a_form_as_it_stood_asks_for_no_password(bridge_http, bridge_db) -> None:
    """On a new server every setting counted as changed, and folding the player counted as security."""
    bridge_db.user("owner", role="super_admin")
    client = bridge_http.client()
    assert client.sign_in("owner").status == 200
    shown = client.get("admin").json["admin"]["settings"]
    form = {key: shown[key] for key in (
        "registration_enabled", "registration_requires_activation", "captcha_provider", "captcha_login_mode", "captcha_login_after", "captcha_v3_min_score",
        "captcha_pow_max_number", "captcha_protect_registration", "guest_links_enabled", "twofa_require_admins", "session_idle_days", "stepup_enabled",
        "stepup_staff_exempt", "stepup_pass_minutes", "stepup_block_after", "stepup_block_minutes")}
    form |= {f"stepup_{context}_{name}": number for context, numbers in shown["stepup_thresholds"].items() for name, number in numbers.items()}
    assert client.post("admin_settings", form).status == 200
    assert client.post("admin_settings", {"dock_collapse_desktop": True, "account_page_size": 30}).json["settings"]["dock_collapse_desktop"] is True
    changed = {"guest_links_enabled": True, "captcha_v3_min_score": 0.7, "stepup_request_window": form["stepup_request_window"] + 1, "session_idle_days": 30}
    assert [client.post("admin_settings", {**form, key: value}).status for key, value in changed.items()] == [403] * len(changed)


def test_with_a_second_factor_on_the_password_alone_confirms_nothing(bridge_http, bridge_db) -> None:
    bridge_db.user("owner", role="super_admin")
    client = bridge_http.client()
    assert client.sign_in("owner").status == 200
    settle_code()
    secret = client.post("twofa_begin", {"current_password": TEST_PASSWORD}).json["secret"]
    assert client.post("twofa_confirm", {"code": totp(secret)}).status == 200
    assert client.post("admin_settings", {"registration_enabled": True}).json["two_factor"] is True
    assert client.confirm().status == 422
    assert client.post("confirm_password", {"password": TEST_PASSWORD, "code": totp(secret, 1)}).status == 200
    assert client.post("admin_settings", {"registration_enabled": True}).status == 200


def test_one_guest_of_a_shared_account_changes_nothing_for_the_others(bridge_http, bridge_db, bridge_library) -> None:
    world(bridge_db, bridge_library)
    here, there = bridge_http.client(), bridge_http.client()
    assert here.sign_in("guest").status == 200 and there.sign_in("guest").status == 200
    assert here.post("account_preferences", {"preferences": {"language": "en"}}).json["preferences"]["language"] == "en"
    assert there.get("session").json["preferences"]["language"] == "pl"
    [own] = here.get("sessions").json["sessions"]
    assert own["is_current"] is True
    [other] = there.get("sessions").json["sessions"]
    assert here.post("session_revoke", {"others": True}).status == 403
    assert here.post("session_revoke", {"fingerprint": other["fingerprint"]}).status == 403
    assert there.get("session").status == 200
    assert here.post("session_revoke", {"fingerprint": own["fingerprint"]}).json["closed"] == 1 and here.get("session").status == 401


def test_a_hidden_profile_is_nobody_elses_and_a_public_one_is_everybodys(bridge_http, bridge_db, bridge_library) -> None:
    world(bridge_db, bridge_library)
    client, owner = bridge_http.client(), bridge_http.client()
    assert client.sign_in("listener").status == 200 and owner.sign_in("keeper").status == 200
    assert client.get("account", username="keeper").status == 404
    assert client.get("profile_search", query="keep").json["profiles"] == []
    assert owner.post("profile_visibility", {"is_public": True}).status == 200
    assert client.get("account", username="keeper").status == 200
    assert [profile["username"] for profile in client.get("profile_search", query="keep").json["profiles"]] == ["keeper"]


def test_nothing_but_signing_in_answers_a_stranger(bridge_http, bridge_db, bridge_library) -> None:
    things = world(bridge_db, bridge_library)
    open_to_all = {action for action, *_rest in TABLE[:15]}
    stranger = bridge_http.client()
    assert stranger.get("auth_state").status == 200
    for action, method, sent, _statuses in TABLE:
        if action in open_to_all:
            continue
        filled = _fill(sent, things)
        answer = stranger.get(action, **filled) if method == "GET" else stranger.post(action, filled)
        assert (answer.status, answer.json) == (401, {"error": "authentication_required"}), action
