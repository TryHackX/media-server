"""Letters about changes of an account (AccountAlerts): who hears of what, in which language, and that nothing breaks without mail."""
from __future__ import annotations

import json
import re
from base64 import b64decode

import pytest
from bridge_harness import TEST_PASSWORD, BridgeServer, settle_code, totp
from test_bridge_mail import post_office  # noqa: F401

NEW = "calkiem nowe haslo 7"


@pytest.fixture
def mailed(bridge_db, bridge_php, post_office, tmp_path):  # noqa: F811
    """A server that sends its letters, and those it sent."""
    office = post_office()
    server = BridgeServer(bridge_php, bridge_db, tmp_path / "mailed", settings={"mail": {
        "host": "127.0.0.1", "port": office.server_address[1], "security": "none", "from_address": "media@example.test"}})
    server.letters = office.letters
    try:
        with server.watched():
            yield server
    finally:
        server.stop()


def _took(server) -> list[tuple[str, str, list[str]]]:
    """Address, subject and what happened, of every letter since the last look."""
    said = []
    for letter in server.letters:
        subject = b64decode(re.search(r"Subject: =\?UTF-8\?B\?([^?]+)\?=", letter).group(1)).decode()
        said.append((re.search(r"To: <([^>]+)>", letter).group(1), subject, re.findall(r"^  · (.+?)\r?$", letter, re.M)))
        assert "http" not in letter, "w liście o zmianie jest link"
    server.letters.clear()
    return said


def _in(server, name: str, password: str = TEST_PASSWORD):
    client = server.client()
    assert client.sign_in(name, password).status == 200
    return client


def test_a_new_password_is_told_in_the_language_of_the_account(mailed, bridge_db) -> None:
    bridge_db.user("jim")
    bridge_db.execute("UPDATE users SET preferences_json = %s", (json.dumps({"language": "en"}),))
    client = _in(mailed, "jim")
    wrong = {"current_password": "nie to", "new_password": NEW, "new_password_confirm": NEW}
    assert client.post("account_password", wrong).status == 422 and _took(mailed) == []
    assert client.post("account_password", wrong | {"current_password": TEST_PASSWORD}).status == 200
    assert _took(mailed) == [("jim@example.test", "A change of your account", ["The password has been changed."])]


def test_a_new_address_is_told_at_both(mailed, bridge_db) -> None:
    bridge_db.user("ola")
    client = _in(mailed, "ola")
    assert client.post("account_email_request", {"email": "nowa@example.test", "current_password": TEST_PASSWORD}).status == 200
    token = re.search(r"email_change=([A-Za-z0-9_-]{43})", "".join(mailed.letters)).group(1)
    mailed.letters.clear()
    assert mailed.client().get("auth_state").status == 200
    stranger = mailed.client()
    stranger.get("auth_state")
    assert stranger.post("email_change_confirm", {"token": token}).status == 200
    told = ("Zmiana na Twoim koncie", ["Adres e-mail został zmieniony."])
    assert sorted(_took(mailed)) == [("nowa@example.test", *told), ("ola@example.test", *told)]


def test_a_password_set_through_a_link_from_the_mailbox_is_told(mailed, bridge_db) -> None:
    bridge_db.user("ewa")
    stranger = mailed.client()
    stranger.get("auth_state")
    assert stranger.post("password_forgotten", {"email": "ewa@example.test"}).status == 200
    token = re.search(r"/login/#password=([A-Za-z0-9_-]{43})", "".join(mailed.letters)).group(1)
    mailed.letters.clear()
    assert stranger.post("password_link", {"token": token}).status == 200 and _took(mailed) == []
    assert stranger.post("password_link", {"token": token, "password": NEW, "password_confirm": NEW}).status == 200
    assert _took(mailed) == [("ewa@example.test", "Zmiana na Twoim koncie", ["Hasło zostało zmienione."])]


def test_the_second_factor_is_told_when_it_comes_and_when_it_goes(mailed, bridge_db) -> None:
    bridge_db.user("ola")
    client = _in(mailed, "ola")
    secret = client.post("twofa_begin", {"current_password": TEST_PASSWORD}).json["secret"]
    settle_code()
    assert client.post("twofa_confirm", {"code": totp(secret)}).status == 200
    assert [what for *_who, what in _took(mailed)] == [["Weryfikacja dwuetapowa została włączona."]]
    bridge_db.user("szef", role="super_admin")
    boss = _in(mailed, "szef")
    assert boss.confirm().status == 200
    assert boss.post("admin_user_twofa_reset", {"user_id": bridge_db.value("SELECT id FROM users WHERE username = 'ola'")}).status == 200
    assert _took(mailed) == [("ola@example.test", "Zmiana na Twoim koncie", ["Weryfikacja dwuetapowa została wyłączona."])]


def test_rights_and_a_password_given_in_the_panel_are_one_letter_to_the_one_they_concern(mailed, bridge_db) -> None:
    bridge_db.user("szef", role="super_admin")
    ola = bridge_db.user("ola")
    boss = _in(mailed, "szef")
    assert boss.confirm().status == 200
    asked = {"user_id": ola, "role": "admin", "password": NEW, "password_confirm": NEW}
    assert boss.post("admin_user_update", asked).status == 200
    assert _took(mailed) == [("ola@example.test", "Zmiana na Twoim koncie", ["Hasło zostało zmienione.", "Konto dostało prawa administratora."])]
    assert boss.post("admin_user_update", {"user_id": ola, "role": "user"}).status == 200
    assert _took(mailed)[0][2] == ["Konto nie ma już praw administratora."]
    # What changes nobody's access is nobody's news.
    assert boss.post("admin_user_update", {"user_id": ola, "role": "user"}).status == 200 and _took(mailed) == []
    assert boss.post("admin_settings", {"account_alerts": False}).status == 200
    assert boss.post("admin_user_update", {"user_id": ola, "role": "admin"}).status == 200 and _took(mailed) == []


def test_a_mail_server_that_is_away_does_not_undo_the_change(bridge_db, bridge_php, tmp_path) -> None:
    bridge_db.user("ola")
    server = BridgeServer(bridge_php, bridge_db, tmp_path / "deaf", settings={"mail": {"host": "127.0.0.1", "port": 9, "security": "none", "from_address": "media@example.test"}})
    try:
        client = _in(server, "ola")
        assert client.post("account_password", {"current_password": TEST_PASSWORD, "new_password": NEW, "new_password_confirm": NEW}).status == 200
        assert _in(server, "ola", NEW) and "did not go out" in server.errors()
    finally:
        server.stop()


def test_without_mail_no_letter_is_written_anywhere(bridge_http, bridge_db, bridge_php) -> None:
    bridge_db.user("ola")
    client = bridge_http.client()
    assert client.sign_in("ola").status == 200
    assert client.post("account_password", {"current_password": TEST_PASSWORD, "new_password": NEW, "new_password_confirm": NEW}).status == 200
    assert bridge_php.mail() == []
