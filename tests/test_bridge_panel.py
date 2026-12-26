"""What the administrator's panel saves: accounts, groups, settings of one's own — and the record of it."""
from __future__ import annotations

import json
import re

from bridge_harness import TEST_PASSWORD

PANEL = r"""
$actions = new CatalogActions($db);
$admin = identity($db, 'szef');
"""


def _trail(bridge_db) -> list[dict]:
    rows = bridge_db.rows("SELECT a.action, u.username AS author, a.target_type, a.details_json FROM audit_log a LEFT JOIN users u ON u.id = a.actor_user_id ORDER BY a.id")
    return [{**row, "details": json.loads(row["details_json"] or "null")} for row in rows]


def test_a_saved_group_stays_where_it_stood_in_the_list(bridge_db, bridge_php) -> None:
    bridge_db.user("szef", role="super_admin")
    result = bridge_php.run(PANEL + r"""
    $groups = new PermissionGroups($db);
    $order = static fn (): array => array_column($groups->all(), 'name');
    $before = $order();
    $user = array_column($groups->all(), null, 'slug')['user'];
    $actions->saveGroup($admin, $user);
    $actions->saveGroup($admin, ['name' => 'Rodzina', 'description' => '']);
    out([$before, $order()]);
    """)
    assert result[1] == [*result[0], "Rodzina"] and len(result[0]) == 2


def test_a_taken_name_is_said_in_words(bridge_db, bridge_php) -> None:
    bridge_db.user("szef", role="super_admin")
    result = bridge_php.run(PANEL + r"""
    $create = static fn (string $name): array => attempt(static fn () => $actions->createUser($admin, [
        'username' => $name, 'password' => 'dlugie haslo 1', 'password_confirm' => 'dlugie haslo 1',
    ]));
    out([$create('ola')['ok'], $create('ola'), $create('OLA')['message']]);
    """)
    assert result[0] is True and result[1]["ok"] is False
    assert result[1]["message"] == result[2] == "Konto o tej nazwie już istnieje."


def test_a_setting_changed_on_one_device_does_not_put_the_others_back(bridge_db, bridge_php) -> None:
    bridge_db.user("domownik")
    result = bridge_php.run(r"""
    $actions = new CatalogActions($db);
    $me = identity($db, 'domownik');
    $save = static fn (array $changed): array => $actions->savePreferences($me, ['preferences' => $changed])['preferences'];
    $save(['language' => 'en', 'queue' => ['rating' => 'none']]);
    $save(['theme' => 'blue']);
    out($save(['queue' => ['index' => false]]));
    """)
    assert {name: result[name] for name in ("language", "theme", "queue")} == {
        "language": "en", "theme": "blue", "queue": {"index": False, "favorite": True, "rating": "none"}
    }


def test_passwords_groups_and_guest_links_leave_a_line_and_no_secret(bridge_db, bridge_library, bridge_http) -> None:
    bridge_library.scan("music", "music", ["Album/01.mp3"])
    bridge_db.user("szef", role="super_admin")
    for key, value in (("guest_links_enabled", "1"), ("registration_enabled", "1"), ("captcha_login_mode", "never"), ("captcha_protect_registration", "0")):
        bridge_db.setting(key, value)
    client = bridge_http.client()
    client.sign_in("szef")
    folder = bridge_db.directory_id("Album", "music")
    made = client.post("guest_link_create", {"target_kind": "directory", "target_id": folder, "days": 3, "max_downloads": 0})
    assert made.status == 201, made.body
    link = bridge_db.value("SELECT id FROM guest_links")
    assert client.post("guest_link_revoke", {"link_id": link}).status == 200
    group = client.post("admin_group_save", {"name": "Rodzina", "description": ""}).json["id"]
    client.post("admin_group_save", {"id": group, "name": "Rodzina", "description": "", "can_rate": True})
    client.post("admin_group_save", {"id": group, "name": "Rodzina", "description": "", "can_rate": True})
    assert client.post("admin_group_delete", {"id": group}).status == 200
    client.post("account_email_request", {"email": "nowy@example.test", "current_password": TEST_PASSWORD})
    changed = client.post("account_password", {"current_password": TEST_PASSWORD, "new_password": "Zupelnie-nowe-1", "new_password_confirm": "Zupelnie-nowe-1"})
    assert changed.status == 200, changed.body
    trail = _trail(bridge_db)
    assert [row["action"] for row in trail] == [
        "guest_link.create", "guest_link.revoke", "group.create", "group.update", "group.delete", "user.email_request", "user.password_change",
    ]
    assert {row["author"] for row in trail} == {"szef"}
    assert trail[0]["details"] == {"days": 3, "max_downloads": 0} and trail[3]["details"] == {"can_rate": {"from": False, "to": True}}
    assert trail[4]["details"]["name"] == "Rodzina"
    everything = json.dumps(trail, ensure_ascii=False)
    assert not re.search(r"@|token=|Zupelnie|" + re.escape(made.json["link"]["url"].partition("token=")[2] or "nic-takiego"), everything)

    guest = bridge_http.client()
    guest.get("auth_state")
    for _ in range(2):
        guest.post("register", {"username": "nowa", "email": "nowa@example.test", "password": "dlugie haslo 1"})
    assert [(row["action"], row["author"]) for row in _trail(bridge_db)[7:]] == [("user.register", "nowa")]


def test_the_watch_over_new_files_is_switched_and_timed_in_the_panel(bridge_http, bridge_db) -> None:
    bridge_db.user("owner", role="super_admin")
    client = bridge_http.client()
    assert client.sign_in("owner").status == 200
    settings = client.get("admin").json["admin"]["settings"]
    assert (settings["library_watch"], settings["library_watch_minutes"]) == (True, 3)
    assert client.post("admin_settings", {"library_watch": False, "library_watch_minutes": 10}).status == 200
    settings = client.get("admin").json["admin"]["settings"]
    assert (settings["library_watch"], settings["library_watch_minutes"]) == (False, 10)
    assert [client.post("admin_settings", {"library_watch_minutes": wrong}).status for wrong in (0, 61, "x")] == [422, 422, 422]
