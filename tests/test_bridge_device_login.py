"""A television let in with a phone: a short code, a look at what it belongs to, and one session for the browser that asked."""
from __future__ import annotations

import pytest

TELEVISION = "Mozilla/5.0 (SMART-TV; LINUX; Tizen 8.0) AppleWebKit/537.36 (KHTML, like Gecko) TV Safari/537.36"


@pytest.fixture
def television(bridge_http):
    def turned_on(address: str | None = None):
        client = bridge_http.client(address=address) if address else bridge_http.client()
        client.headers["User-Agent"] = TELEVISION
        client.get("auth_state")
        return client
    return turned_on


@pytest.fixture
def phone(bridge_db, bridge_http):
    def of(username: str = "ola", **account):
        bridge_db.user(username, **account)
        client = bridge_http.client()
        client.sign_in(username)
        return client
    return of


def _code(television) -> str:
    asked = television.post("device_code", {})
    assert asked.status == 201 and asked.json["expires_in"] == 300, asked.json
    return asked.json["code"]


def _state(television) -> str:
    return television.post("device_code_state", {}).json["state"]


def test_the_television_that_asked_is_let_in_once(bridge_db, television, phone) -> None:
    screen, ola = television(), phone()
    code = _code(screen)
    assert _state(screen) == "waiting"
    # Read from the screen, typed in small letters with a dash.
    seen = ola.post("device_login", {"code": f"{code[:3]}-{code[3:]}".lower()})
    assert seen.json == {"device": "Telewizor", "nearby": True} and _state(screen) == "waiting"
    assert ola.post("device_login", {"code": code, "allow": True}).status == 200
    assert _state(screen) == "signed_in"
    assert screen.get("session").json["user"]["username"] == "ola"
    assert bridge_db.rows("SELECT device_label FROM user_sessions WHERE revoked_at IS NULL ORDER BY id")[-1]["device_label"] == "Telewizor"
    assert bridge_db.value("SELECT COUNT(*) FROM audit_log WHERE action = 'user.device_login'") == 1
    # Neither the code nor the request works a second time.
    assert ola.post("device_login", {"code": code, "allow": True}).status == 404
    assert _state(screen) == "expired"


def test_the_code_alone_lets_nobody_in(television, phone) -> None:
    screen, stranger, ola = television(), television(), phone()
    code = _code(screen)
    assert ola.post("device_login", {"code": code, "allow": True}).status == 200
    assert _state(stranger) == "expired" and stranger.get("session").status == 401
    assert _state(screen) == "signed_in"


def test_a_code_is_refused_or_runs_out(bridge_db, television, phone) -> None:
    screen, ola = television(), phone()
    code = _code(screen)
    assert ola.post("device_login", {"code": code, "allow": False}).status == 200
    assert _state(screen) == "refused"
    code = _code(screen)
    bridge_db.execute("UPDATE device_logins SET expires_at = DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL 1 SECOND)")
    answer = ola.post("device_login", {"code": code})
    assert answer.status == 404 and "minął jego czas" in answer.json["message"]
    assert _state(screen) == "expired"


def test_an_administrator_gives_the_password_first(television, phone) -> None:
    screen, admin = television(), phone("szef", role="admin")
    code = _code(screen)
    assert admin.post("device_login", {"code": code}).status == 200
    refused = admin.post("device_login", {"code": code, "allow": True})
    assert (refused.status, refused.json["error"]) == (403, "confirm_password") and _state(screen) == "waiting"
    admin.confirm()
    assert admin.post("device_login", {"code": code, "allow": True}).status == 200
    assert _state(screen) == "signed_in"


def test_an_account_switched_off_in_the_meantime_lets_nobody_in(bridge_db, television, phone) -> None:
    screen, ola = television(), phone()
    assert ola.post("device_login", {"code": _code(screen), "allow": True}).status == 200
    bridge_db.execute("UPDATE users SET is_active = 0, disabled_at = CURRENT_TIMESTAMP(6) WHERE username = 'ola'")
    assert screen.post("device_code_state", {}).status == 403
    assert screen.get("session").status == 401


def test_codes_are_not_guessed(phone) -> None:
    ola = phone()
    answers = [ola.post("device_login", {"code": f"AAA{number:03d}"}).status for number in range(16)]
    assert answers == [404] * 15 + [428]
