"""Signing in, the second factor and the life of a session, over HTTP with more than one browser.

What these protect is noticed only by whoever needs it: a phone's code that is no longer asked for, a
browser that stays signed in after it was closed from another one, an address counted as the proxy's.
"""
from __future__ import annotations

import json
import os
import re
import time

import pytest
from bridge_harness import PROJECT_ROOT, TEST_PASSWORD, BridgeClient, BridgeServer, settle_code, solve, totp

COOKIE = "TRYHACKXTESTSESSID"
WRONG = {"username": "listener", "password": "not the password"}


def _signed_in(client: BridgeClient) -> bool:
    return client.get("session").status == 200


def _second_factor(client: BridgeClient) -> tuple[str, list[str]]:
    begun = client.post("twofa_begin", {"current_password": TEST_PASSWORD})
    assert begun.status == 200
    confirmed = client.post("twofa_confirm", {"code": totp(begun.json["secret"])})
    assert confirmed.status == 200
    return begun.json["secret"], confirmed.json["recovery_codes"]


def test_the_session_cookie_and_the_headers_of_an_answer(bridge_http, bridge_db) -> None:
    bridge_db.user("listener")
    client = bridge_http.client()
    answer = client.get("auth_state")
    cookie = next(value for value in answer.header_values("Set-Cookie") if value.startswith(COOKIE + "="))
    assert "httponly" in cookie.lower() and "samesite=strict" in cookie.lower() and "path=/" in cookie.lower()
    expected = {
        "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'", "Cache-Control": "no-store, max-age=0",
    }
    assert {name: answer.header_values(name) for name in expected} == {name: [value] for name, value in expected.items()}
    before = client.cookie(COOKIE)
    assert client.sign_in("listener").status == 200
    assert client.cookie(COOKIE) != before, "whoever knew the number of the session before sign-in must not know it after"


def test_a_write_without_the_token_is_refused_wherever_it_is_checked(bridge_http, bridge_db) -> None:
    """Another site cannot send the header at all; a wrong one is only what a test would send."""
    bridge_db.user("listener")
    client = bridge_http.client()
    client.get("auth_state")
    right = {"username": "listener", "password": TEST_PASSWORD}
    for token in (None, "", "wrong"):
        assert client.request("POST", "login", right, csrf=token).status == 403
    assert client.sign_in("listener").status == 200
    for token in (None, "", "wrong"):
        for action, payload in (("logout", {}), ("digest_subscribe", {"frequency": "off"})):
            assert client.request("POST", action, payload, csrf=token).status == 403, action
    assert _signed_in(client)
    stranger = bridge_http.client()
    stranger.get("auth_state")
    assert stranger.csrf != client.csrf


def test_the_second_factor_is_asked_for_and_each_code_works_once(bridge_http, bridge_db) -> None:
    bridge_db.setting("captcha_login_mode", "never")
    bridge_db.user("listener")
    client = bridge_http.client()
    assert client.sign_in("listener").status == 200
    settle_code()
    secret, recovery = _second_factor(client)
    used = totp(secret)
    assert client.post("logout").status == 200

    def password() -> dict:
        answer = client.sign_in("listener")
        assert answer.status == 200 and answer.json["two_factor"] == "code" and answer.json["success"] is False
        assert not _signed_in(client), "the password alone opens nothing"
        return answer.json

    password()
    assert client.post("login_2fa", {"code": "000000" if used != "000000" else "111111"}).status == 422
    assert client.post("login_2fa", {"code": used}).status == 422, "the code that turned it on is spent"
    assert client.post("login_2fa", {"code": totp(secret, 1)}).status == 200
    assert _signed_in(client)

    assert client.post("logout").status == 200
    password()
    assert client.post("login_2fa", {"code": recovery[0]}).status == 200 and _signed_in(client)
    assert client.post("logout").status == 200
    password()
    assert client.post("login_2fa", {"code": recovery[0]}).status == 422, "a recovery code works once"
    assert not _signed_in(client)


def test_an_administrator_must_set_a_second_factor_when_the_server_says_so(bridge_http, bridge_db) -> None:
    bridge_db.setting("twofa_require_admins", "1")
    bridge_db.user("operator", role="admin")
    bridge_db.user("listener")
    operator = bridge_http.client()
    asked = operator.sign_in("operator")
    assert asked.json["two_factor"] == "setup" and not _signed_in(operator)
    assert operator.post("login_2fa", {"code": totp(asked.json["secret"])}).status == 200 and _signed_in(operator)
    listener = bridge_http.client()
    assert listener.sign_in("listener").json["success"] is True


def test_an_account_switched_off_is_out_at_once_and_back_when_it_is_on_again(bridge_http, bridge_db) -> None:
    """Switched off in the database itself: the panel closes the sessions too, which would hide a bridge that never looks."""
    user = bridge_db.user("listener")
    client = bridge_http.client()
    assert client.sign_in("listener").status == 200
    bridge_db.execute("UPDATE users SET is_active = 0, disabled_at = CURRENT_TIMESTAMP(6) WHERE id = %s", (user,))
    assert not _signed_in(client)
    assert client.sign_in("listener").status != 200 and not _signed_in(client)
    bridge_db.user("owner", role="super_admin")
    owner = bridge_http.client()
    assert owner.sign_in("owner").status == 200
    assert owner.post("admin_user_update", {"user_id": user, "is_active": True}).status == 200
    assert client.sign_in("listener").status == 200 and _signed_in(client)


def test_closing_the_other_browsers_and_changing_the_password_end_their_sessions(bridge_http, bridge_db) -> None:
    bridge_db.user("listener")
    here, there = bridge_http.client(), bridge_http.client()
    for client in (here, there):
        assert client.sign_in("listener").status == 200
    assert len(here.get("sessions").json["sessions"]) == 2
    assert here.post("session_revoke", {"others": True}).json["closed"] == 1
    assert _signed_in(here) and not _signed_in(there)

    assert there.sign_in("listener").status == 200
    fresh = {"current_password": TEST_PASSWORD, "new_password": "another long password", "new_password_confirm": "another long password"}
    assert here.post("account_password", fresh).status == 200
    assert _signed_in(here) and not _signed_in(there)
    assert there.sign_in("listener").status == 401
    assert there.sign_in("listener", "another long password").status == 200


# -- how long a session lives -----------------------------------------------------------------------


def _unused_for(database, days: float) -> None:
    database.execute("UPDATE user_sessions SET last_seen_at = DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL %s HOUR)", (int(days * 24),))


def _session_cookies(answer) -> list[str]:
    return [value for value in answer.header_values("Set-Cookie") if value.startswith(COOKIE + "=")]


def _lasts(cookie: str) -> float:
    """For how many days a browser is told to keep it; 0 for one that goes with the browser."""
    age = re.search(r"Max-Age=(\d+)", cookie, re.I)
    return int(age.group(1)) / 86400 if age else 0


def test_an_unused_session_works_and_is_on_the_list_for_as_long_as_the_setting_says(bridge_http, bridge_db) -> None:
    """The list forgot a session after 24 minutes while it still let its browser in, so nobody could close it."""
    bridge_db.user("listener")
    here, there = bridge_http.client(), bridge_http.client()
    assert there.sign_in("listener").status == 200
    _unused_for(bridge_db, 13)
    assert here.sign_in("listener").status == 200
    assert len(here.get("sessions").json["sessions"]) == 2 and _signed_in(there)
    bridge_db.setting("session_idle_days", "3")
    _unused_for(bridge_db, 2)
    assert _signed_in(there)
    _unused_for(bridge_db, 4)
    assert not _signed_in(there) and there.get("auth_state").json["authenticated"] is False
    assert there.sign_in("listener").status == 200


def test_the_cookie_lasts_as_long_as_the_session_unless_the_device_is_somebody_elses(bridge_http, bridge_db) -> None:
    """It went with the browser, so a television asked for the password after every evening."""
    bridge_db.user("listener")
    mine, borrowed = bridge_http.client(), bridge_http.client()
    [kept] = _session_cookies(mine.sign_in("listener"))
    assert 13.9 < _lasts(kept) <= 14 and "httponly" in kept.lower() and "samesite=strict" in kept.lower()
    [passing] = _session_cookies(borrowed.sign_in("listener", until_closed=True))
    assert _lasts(passing) == 0 and "expires" not in passing.lower()

    assert _session_cookies(mine.get("session")) == []
    number = mine.cookie(COOKIE)
    for client in (mine, borrowed):
        client.get("session")
    bridge_http.edit_session(mine, r"media_cookie_sent_at\|i:\d+", f"media_cookie_sent_at|i:{int(time.time()) - 90_000}")
    [renewed] = _session_cookies(mine.get("session"))
    assert renewed.startswith(f"{COOKIE}={number};") and _lasts(renewed) > 13.9
    assert _session_cookies(mine.get("session")) == [], "once a day, not with every answer"

    # The same choice holds through the second step of signing in.
    secret = mine.post("twofa_begin", {"current_password": TEST_PASSWORD}).json["secret"]
    settle_code()
    assert mine.post("twofa_confirm", {"code": totp(secret)}).status == 200
    assert borrowed.sign_in("listener", until_closed=True).json["two_factor"] == "code"
    settle_code()
    [passing] = _session_cookies(borrowed.post("login_2fa", {"code": totp(secret, 1)}))
    assert _lasts(passing) == 0 and "expires" not in passing.lower()


@pytest.mark.parametrize("end", ["switched off", "deleted", "closed elsewhere"])
def test_a_browser_whose_session_ended_can_sign_in_to_another_account(bridge_http, bridge_db, end: str) -> None:
    """The sign-in page was told "signed in" and the application "signed out", and each sent the browser to the other."""
    user = bridge_db.user("listener")
    bridge_db.user("other")
    client = bridge_http.client()
    assert client.sign_in("listener").status == 200
    bridge_db.execute({
        "switched off": "UPDATE users SET is_active = 0, disabled_at = CURRENT_TIMESTAMP(6) WHERE id = %s",
        "deleted": "DELETE FROM users WHERE id = %s",
        "closed elsewhere": "UPDATE user_sessions SET revoked_at = CURRENT_TIMESTAMP(6) WHERE user_id = %s",
    }[end], (user,))
    state = client.get("auth_state").json
    assert (state["authenticated"], state["user_id"]) == (False, None)
    assert client.get("session").status == 401
    assert client.sign_in("other").status == 200 and client.get("session").json["user"]["username"] == "other"


def test_signing_in_to_another_account_closes_the_session_before(bridge_http, bridge_db) -> None:
    bridge_db.user("ola")
    bridge_db.user("jan")
    shared, olas = bridge_http.client(), bridge_http.client()
    assert shared.sign_in("ola").status == 200
    assert shared.sign_in("jan").status == 200
    assert olas.sign_in("ola").status == 200
    assert len(olas.get("sessions").json["sessions"]) == 1


def test_a_tab_opened_before_another_sign_in_is_told_to_take_the_new_token(bridge_http, bridge_db) -> None:
    user = bridge_db.user("listener")
    tab = bridge_http.client()
    assert tab.sign_in("listener").status == 200
    old = tab.csrf
    assert tab.sign_in("listener").status == 200
    refused = tab.request("POST", "digest_subscribe", {"frequency": "off"}, csrf=old)
    assert (refused.status, refused.json["error"]) == (403, "csrf_invalid")
    state = tab.get("auth_state").json
    assert state["user_id"] == user
    assert tab.request("POST", "digest_subscribe", {"frequency": "off"}, csrf=state["csrf_token"]).status == 200


def test_a_session_written_down_for_another_account_opens_nothing(bridge_http, bridge_db) -> None:
    bridge_db.user("listener")
    other = bridge_db.user("other")
    client = bridge_http.client()
    assert client.sign_in("listener").status == 200 and _signed_in(client)
    bridge_db.execute("UPDATE user_sessions SET user_id = %s", (other,))
    assert not _signed_in(client) and client.get("auth_state").json["authenticated"] is False


def test_a_folder_that_cannot_hold_sessions_leaves_them_where_php_keeps_them(bridge_php, bridge_db, tmp_path) -> None:
    blocked = tmp_path / "sessions"
    blocked.write_text("a file where the folder should be", encoding="utf-8")
    bridge_db.user("listener")
    server = BridgeServer(bridge_php, bridge_db, tmp_path, sessions=blocked)
    try:
        client = server.client()
        assert client.sign_in("listener").status == 200 and _signed_in(client)
        assert server.errors().count("so sessions stay in PHP's own folder") == 1
    finally:
        server.stop()


def test_the_owners_packs_open_for_whoever_is_signed_in(bridge_http, bridge_db) -> None:
    """Apache compares the cookie with the file (deploy/apache); here only the two have to agree."""
    bridge_db.user("listener")
    key = bridge_http.sessions / "packs-key"
    key.unlink(missing_ok=True)
    stranger, client = bridge_http.client(), bridge_http.client()
    stranger.get("auth_state")
    stranger.get("session")
    assert stranger.cookie("TRYHACKXTESTPACKS") is None and not key.exists()

    assert client.sign_in("listener").status == 200
    first = key.read_text(encoding="ascii")
    assert re.fullmatch("[0-9a-f]{32}", first) and client.cookie("TRYHACKXTESTPACKS") == first
    # Another value, on wish: every open page gets it with its next answer.
    key.unlink()
    assert _signed_in(client)
    assert client.cookie("TRYHACKXTESTPACKS") == key.read_text(encoding="ascii") != first
    assert client.post("logout", {}).status == 200 and not client.cookie("TRYHACKXTESTPACKS")


def test_visits_to_the_sign_in_page_are_forgotten_after_a_day_and_sessions_are_not(bridge_php, tmp_path) -> None:
    for name, content, hours in (("a", "media_bridge_csrf|s:1:\"x\";", 30), ("b", "logged_in|b:1;", 30), ("c", "", 2)):
        file = tmp_path / f"sess_{name}"
        file.write_text(content, encoding="utf-8")
        os.utime(file, (time.time() - hours * 3600,) * 2)
    bridge_php.run("(new ReflectionMethod(SessionStore::class, 'forgetVisits'))->invoke(null, %s); out(true);" % json.dumps(str(tmp_path)))
    assert sorted(file.name for file in tmp_path.glob("sess_*")) == ["sess_b", "sess_c"]


# -- what is said to whom ---------------------------------------------------------------------------


@pytest.mark.parametrize(("state", "changes"), [
    ("account_pending", "is_active = 0, email_verified_at = NULL"), ("account_disabled", "is_active = 0, disabled_at = CURRENT_TIMESTAMP(6)"),
])
def test_the_state_of_an_account_is_said_to_whoever_knows_its_password(bridge_http, bridge_db, state: str, changes: str) -> None:
    """The right password read "wrong login or password", and ten tries of it closed the whole house for a quarter of an hour."""
    bridge_db.setting("captcha_login_mode", "never")
    user = bridge_db.user("listener")
    bridge_db.execute(f"UPDATE users SET {changes} WHERE id = %s", (user,))
    client = bridge_http.client()
    already = bridge_http.errors().count("login_failed")
    for _ in range(12):
        answer = client.sign_in("listener")
        assert (answer.status, answer.json["error"]) == (403, state) and answer.json["message"]
    assert bridge_http.errors().count("login_failed") == already
    wrong = client.sign_in("listener", "not the password")
    assert (wrong.status, wrong.json) == (401, {"error": "authentication_required"})
    assert not _signed_in(client)


def test_a_provider_of_puzzles_that_does_not_answer_locks_nobody_out(bridge_http, bridge_db) -> None:
    """With Google out of reach the right password got 503, and the setting could not be taken back from the panel."""
    for key, value in {"captcha_provider": "turnstile", "captcha_site_key_turnstile": "public", "captcha_secret_key_turnstile": "secret",
                       "captcha_login_mode": "always", "captcha_pow_max_number": "1000"}.items():
        bridge_db.setting(key, value)
    bridge_db.user("owner", role="super_admin")
    client = bridge_http.client()
    asked = client.sign_in("owner", captcha_token="solved")
    assert asked.status == 428 and asked.json["captcha"]["provider"] == "pow"
    puzzle = client.get("captcha_challenge").json["challenge"]
    assert client.post("captcha_pass", {"token": solve(puzzle)}).status == 200
    assert client.post("login", {"username": "owner", "password": TEST_PASSWORD, "captcha_token": "solved"}).status == 200
    assert client.confirm().status == 200
    refused = client.post("admin_settings", {"captcha_provider": "hcaptcha", "captcha_site_key_hcaptcha": "public", "captcha_secret_key_hcaptcha": "secret"})
    assert refused.status == 422 and "nie odpowiada" in refused.json["message"]
    assert bridge_db.value("SELECT setting_value FROM app_settings WHERE setting_key = 'captcha_provider'") == "turnstile"
    assert client.post("admin_settings", {"captcha_provider": "none"}).status == 200


def test_a_household_member_who_downloads_too_much_is_no_attack_to_the_firewall(bridge_http, bridge_db, bridge_library) -> None:
    """The refusal of one account was logged like one of a stranger, and fail2ban shut out the address of the whole house."""
    bridge_library.scan("music", "music", ["Loose.mp3"])
    for key, value in {"stepup_download_soft": "1", "stepup_download_hard": "2", "stepup_block_after": "2"}.items():
        bridge_db.setting(key, value)
    bridge_db.user("listener")
    client = bridge_http.client()
    assert client.sign_in("listener").status == 200
    taken = {"media_item_id": bridge_db.item_id("Loose.mp3"), "inline": False}
    before = len(bridge_http.errors())
    client.post("file", taken)
    puzzle = client.get("captcha_challenge").json["challenge"]
    assert client.post("captcha_pass", {"token": solve(puzzle)}).status == 200
    assert 429 in [client.post("file", taken).status for _ in range(6)]
    said = bridge_http.errors()[before:]
    watched = (PROJECT_ROOT / "deploy" / "fail2ban" / "filter.d" / "tryhackx-media-auth.conf.example").read_text(encoding="utf-8")
    events = re.search(r"event=\((?:\?:)?([a-z_|]+)\)", watched).group(1).split("|")
    assert "event=account_paused" in said and "event=account_blocked" in said
    assert not re.search(rf"event=(?:{'|'.join(events)})\b", said)


# -- behind a reverse proxy, the way a server at home is reached from the internet ------------------


@pytest.mark.parametrize("proto", [None, "http", "https, http"])
def test_a_proxy_that_does_not_say_https_is_refused(bridge_behind_proxy, proto: str | None) -> None:
    headers = {} if proto is None else {"X-Forwarded-Proto": proto}
    assert bridge_behind_proxy.client().request("GET", "auth_state", headers=headers).status == 422


def test_a_cookie_given_through_a_proxy_is_for_https_only(bridge_behind_proxy) -> None:
    answer = bridge_behind_proxy.client(proto="https").get("auth_state")
    assert answer.status == 200
    assert "secure" in answer.header_values("Set-Cookie")[0].lower()


def test_guests_of_a_proxy_are_counted_one_by_one(bridge_behind_proxy, bridge_db) -> None:
    bridge_db.setting("captcha_login_mode", "never")
    bridge_db.user("listener")
    guesser = bridge_behind_proxy.client(proto="https", address="203.0.113.1")
    guesser.get("auth_state")
    assert [guesser.post("login", WRONG).status for _ in range(11)] == [401] * 10 + [429]
    assert bridge_behind_proxy.client(proto="https", address="203.0.113.2").sign_in("listener").status == 200


def test_an_address_anybody_may_claim_is_not_believed(bridge_http, bridge_db) -> None:
    bridge_db.setting("captcha_login_mode", "never")
    client = bridge_http.client()
    client.get("auth_state")
    answers = [client.request("POST", "login", WRONG, {"X-Forwarded-For": f"203.0.113.{number}"}).status for number in range(11)]
    assert answers == [401] * 10 + [429]
