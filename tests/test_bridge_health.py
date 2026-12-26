"""The state of the server (ServerHealth): what the panel says of it, and the letters about what has been wrong for a day."""
from __future__ import annotations

import json
from base64 import b64decode
from datetime import UTC, datetime, timedelta

from test_bridge_mail import post_office  # noqa: F401
from test_bridge_service import together  # noqa: F401

HEALTH = "$health = new ServerHealth($db, new MediaService('http://127.0.0.1:9', '%s'), MAILER, ['app' => ['base_url' => 'http://media.test/']]);\n"
DAY = 86400


def _rows(client) -> dict[str, dict]:
    return {row["key"]: row for row in client.get("admin_health").json["health"]["rows"]}


def _night(bridge_db, *, hours: int, failed: list[str]) -> None:
    said = json.dumps({"at": (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds"), "failed": failed})
    bridge_db.execute("INSERT INTO app_settings (setting_key, setting_value) VALUES ('maintenance_last', %s) ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value)", (said,))


def test_the_panel_says_what_works_and_what_does_not(together, bridge_db) -> None:  # noqa: F811
    bridge_db.user("owner", role="super_admin")
    client = together.bridge.client()
    assert client.sign_in("owner").status == 200
    rows = _rows(client)
    assert (rows["service"]["state"], rows["sources"]["state"], rows["schema"]["state"]) == ("ok", "ok", "ok")
    assert (rows["night"]["state"], rows["mail"]["state"], rows["certificate"]["state"]) == ("unknown", "unknown", "unknown")
    assert rows["room"]["detail"].endswith(" GB") and rows["service"]["says"] == "Działa"
    for hours, failed, state, detail in ((5, [], "ok", ""), (5, ["scan music", "titles"], "warn", "scan music, titles"), (70, [], "bad", " UTC")):
        _night(bridge_db, hours=hours, failed=failed)
        night = _rows(client)["night"]
        assert night["state"] == state and night["detail"].endswith(detail), (hours, failed)
    assert client.post("account_preferences", {"preferences": {"language": "en"}}).status == 200
    assert _rows(client)["service"]["says"] == "Works"


def test_without_the_service_its_part_is_not_known_and_nothing_is_guessed(bridge_http, bridge_db) -> None:
    bridge_db.user("owner", role="super_admin")
    client = bridge_http.client()
    assert client.sign_in("owner").status == 200
    rows = _rows(client)
    assert rows["service"]["state"] == "bad" and "Uruchom ją" in rows["service"]["says"]
    assert {rows[key]["state"] for key in ("sources", "room", "ffmpeg")} == {"unknown"} and rows["schema"]["state"] == "ok"


def test_one_letter_after_a_day_and_one_when_it_is_over(bridge_db, bridge_php, post_office) -> None:  # noqa: F811
    office = post_office()
    for name, language in (("ola", "pl"), ("jim", "en")):
        bridge_db.user(name, role="admin")
        bridge_db.execute("UPDATE users SET preferences_json = %s WHERE username = %s", (json.dumps({"language": language}), name))
    bridge_db.user("domownik")
    start = 1_900_000_000

    def look(when: int) -> dict[str, list[str]]:
        return bridge_php.run((HEALTH % bridge_php.encoded_key).replace("MAILER", office.php()) + f"out($health->tell('http://media.test/admin/', {start + when}));")

    _night(bridge_db, hours=70, failed=[])
    # The service of these tests never answers and the last night was long ago: two things at once are one letter.
    assert look(0) == {"told": [], "over": []} and look(3600) == {"told": [], "over": []}
    assert office.letters == []
    assert look(DAY) == {"told": ["service", "night"], "over": []} and len(office.letters) == 2
    texts = {letter.split("To: <", 1)[1].split("@", 1)[0]: letter for letter in office.letters}
    assert set(texts) == {"ola", "jim"} and "Nocny przebieg: Dawno go nie było" in texts["ola"] and "The run at night: There has been none" in texts["jim"]
    assert b64decode(texts["ola"].split("Subject: =?UTF-8?B?", 1)[1].split("?=", 1)[0]).decode() == "Serwer potrzebuje Twojej uwagi"
    assert look(2 * DAY) == {"told": [], "over": []} and len(office.letters) == 2

    _night(bridge_db, hours=1, failed=[])
    assert look(3 * DAY) == {"told": [], "over": ["night"]} and len(office.letters) == 4
    assert "Nocny przebieg" in next(letter for letter in office.letters[2:] if "To: <ola@" in letter)
    assert look(4 * DAY) == {"told": [], "over": []} and len(office.letters) == 4


def test_switched_off_no_letter_goes_out(bridge_db, bridge_php, post_office) -> None:  # noqa: F811
    office = post_office()
    bridge_db.user("ola", role="admin")
    bridge_db.setting("health_letters", "0")
    ask = (HEALTH % bridge_php.encoded_key).replace("MAILER", office.php()) + "out([$health->tell('x', 1900000000), $health->tell('x', 1900200000)]);"
    assert bridge_php.run(ask) == [{"told": [], "over": []}] * 2 and office.letters == []


def test_a_night_leaves_a_word_about_itself(bridge_db, app_config, monkeypatch) -> None:
    from dataclasses import replace

    from media_server import maintenance

    config = replace(app_config, database=bridge_db.config, roots={})
    maintenance.run_maintenance(config=config, steps=("forget",))
    assert bridge_db.value("SELECT COUNT(*) FROM app_settings WHERE setting_key = 'maintenance_last'") == 0
    monkeypatch.setattr(maintenance, "run_metadata_worker", lambda **_kwargs: (_ for _ in ()).throw(OSError("disk")))
    maintenance.run_maintenance(config=config, steps=("scan", "metadata"))
    said = json.loads(bridge_db.value("SELECT setting_value FROM app_settings WHERE setting_key = 'maintenance_last'"))
    assert said["failed"] == ["metadata"] and datetime.fromisoformat(said["at"]) > datetime.now(UTC) - timedelta(minutes=1)
