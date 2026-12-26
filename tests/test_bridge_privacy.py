"""What one member of a household learns about another, and what leaves the house."""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from pathlib import Path

from media_server.config import AppConfig
from media_server.housekeeping import forget_old_traces
from media_server.title_worker import lookups_stopped

SONGS = ["Abel/01 - Money.mp3", "Abel/02 - Waterhen.mp3"]


def test_who_opted_out_is_missing_from_lists_by_other_peoples_plays(bridge_http, bridge_db, bridge_library) -> None:
    """A smart list by the plays of others gave the whole history of the only other person at home."""
    bridge_library.scan("music", "music", SONGS)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for name, song in (("ola", SONGS[0]), ("jan", SONGS[1])):
        user, item = bridge_db.user(name), bridge_db.item_id(song)
        bridge_db.insert("playback_stats", user_id=user, media_item_id=item, play_count=3, last_played_at=now)
        bridge_db.insert("media_play_totals", media_item_id=item, play_count=3, last_played_at=now)
    bridge_db.user("reader")
    reader, ola = bridge_http.client(), bridge_http.client()
    assert reader.sign_in("reader").status == 200 and ola.sign_in("ola").status == 200

    def found(**rules: object) -> list[str]:
        made = reader.post("collection_create", {"name": f"List {rules}"[:60], "description": "", "media_kind": "music", "smart": True, "rules": rules})
        assert made.status == 201, made.json
        page = reader.get("collection", collection_id=made.json["id"]).json["collection"]
        assert reader.post("collection_delete", {"collection_id": made.json["id"]}).status == 200
        return sorted(item["relative_path"] for item in page["items"])

    today = datetime.now().strftime("%Y-%m-%d")
    by_plays, by_date = {"play_scope": "others", "min_plays": 1}, {"date_scope": "others", "played_from": today}
    assert found(**by_plays) == SONGS and found(**by_date) == SONGS
    assert ola.post("account_preferences", {"preferences": {"uncounted": True}}).json["preferences"]["uncounted"] is True
    assert found(**by_plays) == [SONGS[1]] and found(**by_date) == [SONGS[1]]
    assert ola.get("session").json["preferences"]["uncounted"] is True


def test_a_profile_shows_no_playlists_to_a_group_that_may_not_browse_them(bridge_http, bridge_db, bridge_library) -> None:
    said_before = len(bridge_http.errors())
    bridge_library.scan("music", "music", SONGS)
    keeper = bridge_db.user("keeper")
    bridge_db.execute("UPDATE users SET profile_public = 1 WHERE id = %s", (keeper,))
    bridge_db.insert("user_collections", user_id=keeper, name="Hers", media_kind="music", is_shared=1)
    for name, rights, count in (("may", {"can_browse_collections": 1}, 1), ("may-not", {}, 0)):
        bridge_db.user(name, group=bridge_db.group(name, can_access_music=1, can_browse_profiles=1, **rights))
        client = bridge_http.client()
        assert client.sign_in(name).status == 200
        profile = client.get("account", username="keeper").json["account"]
        assert (len(profile["collections"]), profile["summary"]["collections"]) == (count, count)
    assert client.get("account", username="a/b").status == 404
    assert "Warning" not in bridge_http.errors()[said_before:]


def test_what_signing_in_and_mail_leave_behind_goes_after_a_month(bridge_db) -> None:
    user = bridge_db.user("ola")
    for number, days in enumerate((1, 29, 31, 400)):
        when = datetime.now() - timedelta(days=days)
        bridge_db.insert("auth_attempts", kind="login", client_hash=f"{number}" * 64, identifier="ola", created_at=when)
        bridge_db.insert("user_activation_tokens", user_id=user, purpose="activation", token_hash=f"{number}" * 64, expires_at=when)
    for number, (expires, revoked) in enumerate(((-91, None), (30, -91), (-89, None), (30, -5), (30, None))):
        bridge_db.insert("guest_links", token_hash=f"{number}" * 32, target_kind="directory", target_id=1, label=f"{number}", created_by=user,
                         expires_at=datetime.now() + timedelta(days=expires), revoked_at=revoked and datetime.now() + timedelta(days=revoked))
    assert forget_old_traces(bridge_db.config) == {"auth_attempts": 2, "user_activation_tokens": 2, "device_logins": 0, "guest_links": 2, "unconfirmed_accounts": 0}
    assert [row["label"] for row in bridge_db.rows("SELECT label FROM guest_links ORDER BY label")] == ["2", "3", "4"]
    assert bridge_db.value("SELECT COUNT(*) FROM auth_attempts") == bridge_db.value("SELECT COUNT(*) FROM user_activation_tokens") == 2


def test_the_panel_switches_filmweb_off_for_the_night_and_for_the_button(bridge_http, bridge_db, app_config: AppConfig) -> None:
    config = dataclasses.replace(app_config, database=bridge_db.config)
    assert lookups_stopped(config) is None
    bridge_db.user("boss", role="admin")
    boss = bridge_http.client()
    assert boss.sign_in("boss").status == 200
    overview = boss.get("admin").json["admin"]
    assert overview["settings"]["title_lookup_enabled"] is True and overview["title_lookup_locked"] is False
    assert boss.post("admin_settings", {"title_lookup_enabled": "no"}).status == 422
    assert boss.post("admin_settings", {"title_lookup_enabled": False}).json["settings"]["title_lookup_enabled"] is False
    assert lookups_stopped(config) == "wyłączone w panelu"


def test_what_is_sent_to_filmweb_is_said_where_people_look() -> None:
    root = Path(__file__).resolve().parents[1]
    for file in ("README.md", "SECURITY.md", "config/config.example.toml"):
        text = (root / file).read_text(encoding="utf-8")
        assert "Filmweb" in text and "[titles]" in text, file
