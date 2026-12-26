"""Accounts, limits and the step-up ladder against MySQL."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
import time
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from bridge_harness import TEST_PASSWORD, settle_code, solve, totp
from php_runner import php_binary

from media_server import accounts

GATEWAY = r"""
$deviceKey = str_repeat('k', 32);
$gateway = new AccountGateway($db, $mailer, 'http://media.test/', $deviceKey, 0);
$attempts = static fn (PDO $db, string $kind): array => $db
    ->query("SELECT identifier, COUNT(*) AS failures FROM auth_attempts WHERE kind = '{$kind}' AND succeeded = 0 GROUP BY identifier ORDER BY identifier")
    ->fetchAll(PDO::FETCH_KEY_PAIR);
"""


def _png(width: int = 64, height: int = 64) -> bytes:
    """A real picture of the smallest kind: one grey PNG."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    rows = b"".join(b"\x00" + b"\x80" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def test_every_spelling_of_a_name_counts_towards_the_same_account(bridge_db, bridge_php) -> None:
    """`ádmin`, `ADMIN` and `admin ` are the row `admin` to the database, and one account to the limit."""
    user = bridge_db.user("admin")
    result = bridge_php.run(GATEWAY + r"""
    $spellings = ['admin', 'ADMIN', 'ádmin', 'Àdmin', 'admin '];
    $answers = [];
    foreach ($spellings as $index => $name) {
        // A different address each time: the per-address limit is another test.
        $answers[] = attempt(fn () => $gateway->checkPassword($name, 'wrong password', '192.0.2.' . ($index + 1)))['error'];
    }
    $answers[] = attempt(fn () => $gateway->checkPassword('nobody', 'wrong password', '192.0.2.40'))['error'];
    $counted = $attempts($db, 'login_account');
    // Fifteen more from elsewhere bring the account to its limit of twenty …
    for ($i = 0; $i < 15; $i++) {
        $db->prepare("INSERT INTO auth_attempts (kind, client_hash, identifier, succeeded) VALUES ('login_account', :c, :i, 0)")
           ->execute(['c' => hash('sha256', 'x' . $i), 'i' => 'user:' . USER]);
    }
    // … and then no spelling gets another guess, not even with the right password.
    $closed = [];
    foreach (['admin', 'ádmin', 'ADMIN '] as $index => $name) {
        $closed[] = attempt(fn () => $gateway->checkPassword($name, PASSWORD, '198.51.100.' . ($index + 1)));
    }
    $due = $gateway->loginChallengeDue('ÁDMIN', '203.0.113.9', null, 3);
    out(['answers' => $answers, 'counted' => $counted, 'closed' => $closed, 'due' => $due]);
    """.replace("USER", str(user)).replace("PASSWORD", json.dumps(TEST_PASSWORD)))
    assert result["answers"] == ["BridgeAuthenticationException"] * 6
    assert result["counted"] == {"nobody": 1, f"user:{user}": 5}
    for refusal in result["closed"]:
        assert refusal["error"] == "BridgeRateLimitException"
    assert result["due"] is True


def test_an_ipv6_client_is_counted_by_its_network_not_by_one_of_its_addresses(bridge_db, bridge_php) -> None:
    """A line gets a /64 and may use a new address from it per request."""
    bridge_db.user("listener")
    result = bridge_php.run(GATEWAY + r"""
    $hash = fn (string $address): string => $gateway->clientDigest($address);
    $refusals = [];
    for ($i = 1; $i <= 11; $i++) {
        $refusals[] = attempt(fn () => $gateway->checkPassword('listener', 'wrong password', '2001:db8:1:2:' . dechex($i * 1111) . '::' . dechex($i)))['error'];
    }
    out([
        'same_network' => $hash('2001:db8:1:2::1') === $hash('2001:db8:1:2:aaaa:bbbb:cccc:dddd'),
        'other_network' => $hash('2001:db8:1:2::1') === $hash('2001:db8:1:3::1'),
        'mapped_is_ipv4' => $hash('::ffff:192.0.2.7') === $hash('192.0.2.7'),
        'without_the_key' => $hash('192.0.2.7') === hash('sha256', 'auth|192.0.2.7'),
        'another_key' => $hash('192.0.2.7') === (new AccountGateway($db, $mailer, digestKey: 'another'))->clientDigest('192.0.2.7'),
        'ipv4_neighbours' => $hash('192.0.2.7') === $hash('192.0.2.8'),
        'bracketed' => $hash('[2001:db8:1:2::9]') === $hash('2001:db8:1:2::1'),
        'not_an_address' => $hash('user:7') !== $hash('user:8'),
        'keys' => [TrustedProxy::limitKey('2001:db8:1:2::9'), TrustedProxy::limitKey('::1'), TrustedProxy::limitKey('::ffff:10.0.0.1')],
        'refusals' => $refusals,
    ]);
    """)
    assert result["same_network"] is True and result["bracketed"] is True
    assert result["other_network"] is False and result["ipv4_neighbours"] is False
    assert result["mapped_is_ipv4"] is True and result["not_an_address"] is True
    # Four thousand million addresses are tried in a few seconds, so only the server's key keeps a digest from being read back.
    assert result["without_the_key"] is False and result["another_key"] is False
    assert result["keys"] == ["2001:db8:1:2::/64", "::/64", "10.0.0.1"]
    # Ten wrong guesses from ten addresses of one /64: the eleventh is refused by the per-address limit.
    assert result["refusals"][:10] == ["BridgeAuthenticationException"] * 10
    assert result["refusals"][10] == "BridgeRateLimitException"


def test_only_a_signed_device_cookie_is_counted_and_old_counts_are_pruned(bridge_db, bridge_php) -> None:
    """The cookie as it arrives is the visitor's choice of bytes."""
    user = bridge_db.user("listener")
    result = bridge_php.run(GATEWAY + r"""
    $cookie = $gateway->deviceCookieFor(USER);
    $digest = $gateway->deviceDigest($cookie);
    $subjects = static fn (?string $value): array => StepUpGuard::subjects(null, str_repeat('a', 64), $gateway->deviceDigest($value));
    $now = 1800000000;
    $guard = new StepUpGuard($db, ['stepup_download_window' => '3600'], function () use (&$now): int { return $now; });
    foreach (['request' => 700, 'download' => 700, 'strike' => 1000, 'download ' => 4300, 'unknown' => 4300] as $context => $age) {
        $db->prepare('INSERT INTO stepup_counters (context, subject, bucket, hits) VALUES (:c, :s, :b, 1)')
           ->execute(['c' => trim($context), 's' => 'c:' . md5($context . $age), 'b' => $now - $age]);
    }
    $guard->prune();
    out([
        'signed' => $subjects($cookie),
        'digest_shape' => preg_match('/^[0-9a-f]{64}$/', (string) $digest),
        'garbage' => $subjects('anything-the-visitor-likes'),
        'tampered' => $subjects(substr($cookie, 0, -2) . 'xx'),
        'none' => $subjects(null),
        'left' => $db->query('SELECT context, bucket FROM stepup_counters ORDER BY context, bucket')->fetchAll(PDO::FETCH_NUM),
    ]);
    """.replace("USER", str(user)))
    client = "c:" + "a" * 64
    assert result["digest_shape"] == 1
    assert result["signed"][0] == client and result["signed"][1].startswith("d:") and len(result["signed"]) == 2
    assert result["garbage"] == [client] and result["tampered"] == [client] and result["none"] == [client]
    # A request bucket lives a minute, a strike a quarter of an hour, a download an hour (+10 min each):
    # 700 s is too old for a request, not for a download; 4300 s is too old for both.
    now = 1800000000
    assert result["left"] == [["download", now - 700], ["strike", now - 1000], ["unknown", now - 4300]]


def test_sign_up_answers_and_mail(bridge_db, bridge_php) -> None:
    """With activation every answer is the same and the mailbox hears the rest; without, the taken thing is named."""
    bridge_db.setting("registration_enabled", "1")
    bridge_db.user("taken", email="owner@example.test")
    script = GATEWAY + r"""
    $try = fn (string $name, string $email, string $address) => attempt(fn () => $gateway->register($name, $email, 'a long enough password', $address));
    out(['fresh' => $try('newcomer', 'new@example.test', '192.0.2.1'),
         'name_taken' => $try('taken', 'other@example.test', '192.0.2.2'),
         'address_taken' => $try('another', 'owner@example.test', '192.0.2.3')]);
    """
    with_activation = bridge_php.run(script)
    for answer in with_activation.values():
        assert answer == {"ok": True, "value": {"status": "pending", "spooled": True}}
    mail = bridge_php.mail()
    assert len(mail) == 3
    assert sum("login/?activate=" in message for message in mail) == 1
    assert bridge_db.value("SELECT COUNT(*) FROM users") == 2

    bridge_db.setting("registration_requires_activation", "0")
    bridge_db.execute("DELETE FROM users WHERE username = 'newcomer'")
    bridge_db.execute("DELETE FROM auth_attempts")
    bridge_php.clear_mail()
    without = bridge_php.run(script)
    assert without["fresh"] == {"ok": True, "value": {"status": "active", "spooled": False}}
    assert without["name_taken"]["message"] == "Ta nazwa użytkownika jest już zajęta."
    # Nothing was created, so the answer is not "active".
    assert without["address_taken"]["message"] == "Ten adres e-mail ma już konto."
    assert bridge_php.mail() == []


def test_a_mail_server_that_fails_does_not_decide_the_answer(bridge_db, bridge_php, tmp_path) -> None:
    """The account is committed before the mail goes out, so a failed send must not look like a failed sign-up."""
    bridge_db.setting("registration_enabled", "1")
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("a file where the spool directory should be", encoding="utf-8")
    result = bridge_php.run(r"""
    $gateway = new AccountGateway($db, new Mailer(['spool_path' => SPOOL]), 'http://media.test/', null, 0);
    $registered = attempt(fn () => $gateway->register('newcomer', 'new@example.test', 'a long enough password', '192.0.2.1'));
    $resent = attempt(fn () => $gateway->resendActivation('new@example.test', '192.0.2.1'));
    out(['registered' => $registered, 'resent' => $resent]);
    """.replace("SPOOL", json.dumps(str(blocked))))
    assert result["registered"] == {"ok": True, "value": {"status": "pending", "spooled": True}}
    assert result["resent"] == {"ok": True, "value": False}
    assert bridge_db.value("SELECT is_active FROM users WHERE username = 'newcomer'") == 0


def test_resending_a_link_takes_as_long_for_an_unknown_address_as_for_a_waiting_one(bridge_db, bridge_php) -> None:
    bridge_db.user("pending", email="pending@example.test", active=False, verified=False)
    result = bridge_php.run(r"""
    $gateway = new AccountGateway($db, $mailer, 'http://media.test/', null, 300);
    $timed = function (string $email, string $address) use ($gateway): array {
        $started = hrtime(true);
        $sent = $gateway->resendActivation($email, $address);
        return [$sent, (hrtime(true) - $started) / 1e6];
    };
    out(['waiting' => $timed('pending@example.test', '192.0.2.1'), 'unknown' => $timed('nobody@example.test', '192.0.2.2')]);
    """)
    assert result["waiting"][0] is True and result["unknown"][0] is False
    assert min(result["waiting"][1], result["unknown"][1]) >= 295
    assert len(bridge_php.mail()) == 1


def test_the_current_password_may_not_be_guessed_without_end(bridge_db, bridge_php) -> None:
    """Counted for the address and for the session: moving to another address does not start a new ten."""
    user = bridge_db.user("listener")
    result = bridge_php.run(GATEWAY + r"""
    $change = fn (string $current, string $new, string $address, string $session = 'mine') =>
        attempt(fn () => $gateway->changePassword(USER, $current, $new, $address, $session));
    $wrong = [];
    for ($i = 1; $i <= 11; $i++) { $wrong[] = $change('wrong', 'a brand new password', "192.0.2.{$i}")['error']; }
    out(['wrong' => $wrong,
         'closed' => $change(PASSWORD, 'a brand new password', '192.0.2.50'),
         'elsewhere' => $change('wrong', 'a brand new password', '192.0.2.1', 'other')['error'],
         'changed' => $change(PASSWORD, 'a brand new password', '192.0.2.50', 'other'),
         'refused' => array_map(fn (string $new) => $change('a brand new password', $new, '192.0.2.60', 'third')['error'],
             ['short', str_repeat('x', 4097), 'twelve letters' . chr(0), str_repeat('ż', 6)]),
         'counted_in_letters' => $change('a brand new password', str_repeat('ż', 12), '192.0.2.60', 'third'),
         'signs_in' => attempt(fn () => (int) $gateway->checkPassword('listener', str_repeat('ż', 12), '192.0.2.9')['id'])]);
    """.replace("USER", str(user)).replace("PASSWORD", json.dumps(TEST_PASSWORD)))
    assert result["wrong"] == ["BridgeRequestException"] * 10 + ["BridgeRateLimitException"]
    assert result["closed"]["error"] == "BridgeRateLimitException" and 0 < result["closed"]["retry_after"] <= 900
    assert result["elsewhere"] == "BridgeRequestException"
    assert result["changed"] == {"ok": True, "value": None}
    assert result["refused"] == ["BridgeRequestException"] * 4
    assert result["counted_in_letters"]["ok"] is True
    assert result["signs_in"] == {"ok": True, "value": user}


def test_twenty_wrong_passwords_at_one_moment_are_ten(bridge_db, bridge_php) -> None:
    """A guess counted only after it was checked would let all of them see the count from before."""
    bridge_db.user("listener")
    body = GATEWAY + r"""
    while (microtime(true) < START) { usleep(200); }
    out(attempt(fn () => $gateway->checkPassword('listener', 'wrong password', '192.0.2.1'))['error']);
    """.replace("START", str(time.time() + 6))
    with ThreadPoolExecutor(20) as pool:
        answers = Counter(pool.map(lambda _: bridge_php.run(body), range(20)))
    assert set(answers) <= {"BridgeAuthenticationException", "BridgeRateLimitException"} and answers["BridgeAuthenticationException"] <= 10
    left = bridge_php.run(GATEWAY + "out([$attempts($db, 'login')['listener'] ?? 0]);")
    assert int(left[0]) == answers["BridgeAuthenticationException"], "a refusal does not make the wait longer"


def test_every_refusal_of_a_password_takes_as_long(bridge_db, bridge_php) -> None:
    """A name nobody has cost one check at today's price, and an account with an old hash a quarter of it."""
    user = bridge_db.user("older")
    result = bridge_php.run(GATEWAY + r"""
    $db->prepare('UPDATE users SET password_hash = ? WHERE id = USER')->execute([password_hash('correct', PASSWORD_BCRYPT, ['cost' => PASSWORD_BCRYPT_DEFAULT_COST - 2])]);
    $spent = ['older' => 0.0, 'nobody' => 0.0];
    for ($i = 0; $i < 16; $i++) {
        // By turns, so that whatever else the machine is doing slows both down alike.
        $name = $i % 2 === 0 ? 'older' : 'nobody';
        $started = getrusage();
        attempt(fn () => $gateway->checkPassword($name, 'wrong password', "192.0.2.{$i}"));
        $now = getrusage();
        $spent[$name] += $now['ru_utime.tv_sec'] - $started['ru_utime.tv_sec'] + ($now['ru_utime.tv_usec'] - $started['ru_utime.tv_usec']) / 1e6;
    }
    out($spent);
    """.replace("USER", str(user)))
    assert 0.5 < result["older"] / result["nobody"] < 2, result


def test_a_name_nobody_could_type_is_refused_and_counted_like_any_other(bridge_http, bridge_db) -> None:
    """The database reads "ola" with a hundred invisible characters as the account "ola"; writing the attempt down failed with 500."""
    bridge_db.setting("captcha_login_mode", "never")
    bridge_db.setting("registration_enabled", "1")
    bridge_db.user("ola")
    client = bridge_http.client()
    client.get("auth_state")
    hidden = {"username": "ola" + "\u200b" * 100, "password": TEST_PASSWORD}
    assert [client.post("login", hidden).status for _ in range(11)] == [401] * 10 + [429]
    person = {"username": "newcomer", "email": "new@example.test", "password": "long enough\0password"}
    assert client.post("register", person).status == 422
    assert client.post("resend_activation", {"email": "ą" * 96 + "@example.test"}).status == 200


def test_the_operators_release_lets_the_right_password_in_at_once(bridge_behind_proxy, bridge_db) -> None:
    bridge_db.setting("captcha_login_mode", "never")
    bridge_db.user("listener")
    bridge_db.user("operator", role="admin")
    operator = bridge_behind_proxy.client(proto="https", address="203.0.113.9")
    assert operator.sign_in("operator").status == 200
    homes = {address: bridge_behind_proxy.client(proto="https", address=address) for address in ("203.0.113.1", "203.0.113.2")}
    known: dict[str, str] = {}

    def counted() -> set[str]:
        return {row["subject"] for row in bridge_db.rows("SELECT DISTINCT subject FROM stepup_counters WHERE subject LIKE 'c:%%'")}

    for address, home in homes.items():
        before = counted()
        assert [home.sign_in("listener", "wrong").status for _ in range(10)] == [401] * 10
        limited = home.sign_in("listener")
        assert limited.status == 429 and 0 < limited.json["retry_after"] <= 900
        [known[address]] = counted() - before
    subject = known["203.0.113.1"]
    assert operator.post("admin_stepup_release", {"subject": subject}).status == 200
    assert homes["203.0.113.1"].sign_in("listener").status == 200
    assert homes["203.0.113.2"].sign_in("listener").status == 429


def test_a_stranger_with_the_password_cannot_keep_the_owner_out(bridge_behind_proxy, bridge_db) -> None:
    """Ten wrong codes from anywhere close neither the change of password nor every device's code."""
    bridge_db.setting("captcha_login_mode", "never")
    bridge_db.user("listener")
    owner = bridge_behind_proxy.client(proto="https", address="203.0.113.1")
    stranger = bridge_behind_proxy.client(proto="https", address="203.0.113.2")
    assert owner.sign_in("listener").status == 200
    begun = owner.post("twofa_begin", {"current_password": TEST_PASSWORD}).json
    settle_code()
    recovery = owner.post("twofa_confirm", {"code": totp(begun["secret"])}).json["recovery_codes"]
    assert stranger.sign_in("listener").json["two_factor"] == "code"
    assert [stranger.post("login_2fa", {"code": "000000"}).status for _ in range(11)] == [422] * 10 + [429]
    fresh = {"current_password": TEST_PASSWORD, "new_password": "another long password", "new_password_confirm": "another long password"}
    assert owner.post("account_password", fresh).status == 200
    owner.post("logout")
    assert owner.sign_in("listener", "another long password").json["two_factor"] == "code"
    assert owner.post("login_2fa", {"code": recovery[0]}).status == 200


def test_after_the_servers_key_changed_the_second_factor_says_why_it_fails(bridge_db, bridge_php) -> None:
    user = bridge_db.user("listener")
    result = bridge_php.run(r"""
    $before = new TwoFactor($db, str_repeat('a', 32), str_repeat('b', 32));
    $before->beginSetup(USER, 'listener', 'Test');
    $db->exec('UPDATE user_two_factor SET enabled_at = 1');
    $after = new TwoFactor($db, str_repeat('c', 32), str_repeat('d', 32));
    out([attempt(fn () => $after->verify(USER, '123456')), attempt(fn () => $after->verify(USER, 'abcde-fghij'))]);
    """.replace("USER", str(user)))
    reason = "Klucz serwera się zmienił. Administrator musi zresetować weryfikację dwuetapową tego konta."
    assert result == [{"ok": False, "error": "BridgeRequestException", "message": reason}] * 2


def test_an_address_change_tells_the_address_it_is_leaving(bridge_db, bridge_php) -> None:
    user = bridge_db.user("listener", email="old@example.test")
    result = bridge_php.run(GATEWAY + r"""
    $ask = fn (string $address) => $gateway->requestEmailChange(USER, $address, PASSWORD, '192.0.2.1', 'mine');
    out(['asked' => $ask('new@example.test'), 'again' => $ask('listener2@example.test')]);
    """.replace("USER", str(user)).replace("PASSWORD", json.dumps(TEST_PASSWORD)))
    assert result == {"asked": {"spooled": True}, "again": {"spooled": True}}
    mail = bridge_php.mail()
    to = sorted(line for message in mail for line in message.splitlines() if line.startswith("To: "))
    assert to == ["To: <listener2@example.test>", "To: <new@example.test>", "To: <old@example.test>", "To: <old@example.test>"]
    notice = next(message for message in mail if "To: <old@example.test>" in message)
    assert "email_change=" not in notice, "the link goes to the new address only"


def test_nobody_learns_from_a_change_of_address_who_has_an_account(bridge_db, bridge_php) -> None:
    """The answer said it outright without a mail server, and with one it came sooner for an address already in use."""
    user = bridge_db.user("listener", email="old@example.test")
    bridge_db.user("other", email="taken@example.test")
    result = bridge_php.run(GATEWAY + r"""
    $slow = new AccountGateway($db, $mailer, 'http://media.test/', null, 300);
    $timed = function (string $address) use ($slow): array {
        $started = hrtime(true);
        $answer = $slow->requestEmailChange(USER, $address, PASSWORD, '192.0.2.1', 'mine');
        return [$answer, (hrtime(true) - $started) / 1e6];
    };
    out(['free' => $timed('new@example.test'), 'taken' => $timed('TAKEN@example.test')]);
    """.replace("USER", str(user)).replace("PASSWORD", json.dumps(TEST_PASSWORD)))
    assert result["free"][0] == result["taken"][0]
    assert min(result["free"][1], result["taken"][1]) >= 295
    [explained] = [message for message in bridge_php.mail() if "To: <TAKEN@example.test>" in message]
    assert "Cześć other" in explained and "/login/?" not in explained


def test_messages_kept_on_disk_go_after_two_weeks_or_as_the_settings_say(bridge_php) -> None:
    """They hold addresses and links that open an account."""
    for days, name in ((15, "20261201-100000-a@example.test-abc123.eml"), (13, "20261203-100000-b@example.test-abc123.eml"), (90, "notes.txt")):
        file = bridge_php.spool / name
        file.write_text("x", encoding="utf-8")
        os.utime(file, (time.time() - days * 86400,) * 2)
    bridge_php.run("$mailer->send('c@example.test', 'Subject', 'Body'); out(true);")
    kept = {file.name.split("-")[2] if file.suffix == ".eml" else file.name for file in bridge_php.spool.iterdir()}
    assert kept == {"b@example.test", "c@example.test", "notes.txt"}
    (bridge_php.spool / "notes.txt").unlink()
    bridge_php.run("(new Mailer(['spool_path' => %s, 'spool_days' => 5]))->send('d@example.test', 'Subject', 'Body'); out(true);" % json.dumps(str(bridge_php.spool)))
    assert sorted(file.name.split("-")[2] for file in bridge_php.spool.iterdir()) == ["c@example.test", "d@example.test"]


def test_the_address_of_a_deleted_account_is_nowhere_any_more(bridge_http, bridge_db, bridge_php) -> None:
    """Not in the counters of sign-ups, and not in the folder of messages."""
    bridge_db.setting("registration_enabled", "1")
    bridge_db.setting("captcha_protect_registration", "0")
    bridge_db.user("owner", role="super_admin")
    person = bridge_http.client()
    person.get("auth_state")
    assert person.post("register", {"username": "ewa", "email": "ewa@example.test", "password": "a long password"}).status == 201
    assert person.post("resend_activation", {"email": "ewa@example.test"}).status == 200
    owner = bridge_http.client()
    assert owner.sign_in("owner").status == 200 and owner.confirm().status == 200
    user = bridge_db.value("SELECT id FROM users WHERE username = 'ewa'")
    assert len(bridge_php.mail()) == 2
    assert owner.post("admin_user_delete", {"user_id": user, "confirm_username": "ewa"}).status == 200

    texts = bridge_db.rows(
        "SELECT table_name AS t, column_name AS c FROM information_schema.columns WHERE table_schema = %s AND data_type IN"
        " ('char', 'varchar', 'text', 'mediumtext', 'longtext', 'json')", (bridge_db.config.name,))
    left = [f"{row['t']}.{row['c']}" for row in texts if bridge_db.value(f"SELECT COUNT(*) FROM `{row['t']}` WHERE `{row['c']}` LIKE '%%ewa@example.test%%'")]
    assert left == [] and bridge_php.mail() == []


def test_mistakes_in_a_new_address_do_not_use_up_the_day(bridge_http, bridge_db) -> None:
    bridge_db.user("listener")
    client = bridge_http.client()
    assert client.sign_in("listener").status == 200
    right = {"email": "new@example.test", "current_password": TEST_PASSWORD}
    for number in range(6):
        assert client.post("account_email_request", {**right, "email": f"not an address {number}"}).status == 422
    assert [client.post("account_email_request", {**right, "email": f"new{number}@example.test"}).status for number in range(6)] == [200] * 5 + [429]
    assert client.post("account_email_request", right).json["retry_after"] > 3600
    guesses = [client.post("account_email_request", {**right, "current_password": "wrong"}) for _ in range(11)]
    assert [guess.status for guess in guesses] == [422] * 10 + [429] and guesses[-1].json["retry_after"] <= 900


@pytest.mark.parametrize("way", ["the owner's new password", "the operator's new password", "the account switched off"])
def test_a_link_somebody_else_asked_for_dies_with_the_password(bridge_http, bridge_db, bridge_php, way: str) -> None:
    """The warning about a change of address says to change the password, so that has to end the link in the stranger's mailbox."""
    user = bridge_db.user("listener", email="old@example.test")
    bridge_db.user("owner", role="super_admin")
    client, owner, stranger = (bridge_http.client() for _ in range(3))
    assert client.sign_in("listener").status == 200 and owner.sign_in("owner").status == 200
    assert client.post("account_email_request", {"email": "stranger@example.test", "current_password": TEST_PASSWORD}).status == 200
    token = next(_token(message, "email_change") for message in bridge_php.mail() if "To: <stranger@example.test>" in message)
    fresh = {"new_password": "another long password", "new_password_confirm": "another long password"}
    if way == "the owner's new password":
        assert client.post("account_password", {"current_password": TEST_PASSWORD, **fresh}).status == 200
    else:
        assert owner.confirm().status == 200
        change = {"password": "another long password", "password_confirm": "another long password"} if "password" in way else {"is_active": False}
        assert owner.post("admin_user_update", {"user_id": user, **change}).status == 200
    stranger.get("auth_state")
    assert stranger.post("email_change_confirm", {"token": token}).status in (404, 422)
    assert bridge_db.value("SELECT email FROM users WHERE id = %s", (user,)) == "old@example.test"


def test_an_operators_change_of_an_account_is_whole_or_none(bridge_db, bridge_php) -> None:
    bridge_db.user("owner", role="super_admin")
    user = bridge_db.user("listener")
    before = bridge_db.value("SELECT password_hash FROM users WHERE id = %s", (user,))
    bridge_db.execute("RENAME TABLE user_sessions TO user_sessions_away")
    try:
        result = bridge_php.run(r"""
        try {
            (new CatalogActions($db))->updateUser(identity($db, 'owner'),
                ['user_id' => USER, 'password' => 'another long password', 'password_confirm' => 'another long password']);
            out('changed');
        } catch (PDOException) { out('failed'); }
        """.replace("USER", str(user)))
    finally:
        bridge_db.execute("RENAME TABLE user_sessions_away TO user_sessions")
    assert result == "failed"
    assert bridge_db.value("SELECT password_hash FROM users WHERE id = %s", (user,)) == before


def _token(message: str, name: str) -> str:
    """The key in a mailed link, whatever the message was wrapped in."""
    body = message.replace("=\r\n", "").replace("=\n", "").replace("=3D", "=")
    return re.search(rf"[?&#]{name}=([A-Za-z0-9_-]{{43}})", body).group(1)


def test_a_mailed_link_works_once_in_its_time_and_not_for_an_account_switched_off(bridge_http, bridge_db, bridge_php) -> None:
    bridge_db.setting("registration_enabled", "1")
    client = bridge_http.client()
    client.get("auth_state")
    person = {"username": "newcomer", "email": "new@example.test", "password": TEST_PASSWORD}
    assert client.post("register", person).status == 201
    token = _token(bridge_php.mail()[-1], "activate")
    assert client.sign_in("newcomer").status != 200

    def late(is_late: bool) -> None:
        bridge_db.execute("UPDATE user_activation_tokens SET expires_at = DATE_ADD(CURRENT_TIMESTAMP(6), INTERVAL %s HOUR)", (-1 if is_late else 1,))

    late(True)
    assert client.post("activate", {"token": token}).status == 422
    late(False)
    bridge_db.execute("UPDATE users SET disabled_at = CURRENT_TIMESTAMP(6)")
    assert client.post("activate", {"token": token}).status == 404
    bridge_db.execute("UPDATE users SET disabled_at = NULL")
    assert client.post("activate", {"token": token}).status == 200
    assert client.post("activate", {"token": token}).status == 422
    assert client.sign_in("newcomer").status == 200


def test_who_is_invited_sets_their_own_password_through_a_link(bridge_http, bridge_db) -> None:
    bridge_db.user("operator", role="admin")
    operator, person = bridge_http.client(), bridge_http.client()
    assert operator.sign_in("operator").status == 200
    made = operator.post("admin_user_create", {"username": "ola", "role": "user", "invite": True})
    assert made.status == 201
    token = made.json["link"].partition("/login/#password=")[2]
    person.get("auth_state")
    assert person.post("password_link", {"token": token}).json["username"] == "ola"

    def choose(password: str, again: str) -> int:
        return person.post("password_link", {"token": token, "password": password, "password_confirm": again}).status

    assert [choose("za krótkie", "za krótkie"), choose("moje wlasne haslo", "inne wlasne haslo"), choose("moje wlasne haslo", "moje wlasne haslo")] == [422, 422, 200]
    assert choose("cudze nowe haslo", "cudze nowe haslo") == 422
    assert person.post("login", {"username": "ola", "password": "moje wlasne haslo"}).status == 200
    # The operator's next link ends the one before, and the account signed in stays as it is until one is used.
    assert operator.post("admin_user_password_link", {"user_id": made.json["id"]}).json["error"] == "confirm_password"
    assert operator.post("confirm_password", {"password": TEST_PASSWORD}).status == 200
    links = [operator.post("admin_user_password_link", {"user_id": made.json["id"]}).json["link"] for _ in range(2)]
    stranger = bridge_http.client()
    stranger.get("auth_state")
    assert [stranger.post("password_link", {"token": link.partition("#password=")[2]}).status for link in links] == [422, 200]
    assert person.get("session").status == 200


def test_a_forgotten_password_is_replaced_by_mail_and_everybody_is_signed_out(bridge_http, bridge_db, bridge_php) -> None:
    bridge_db.setting("stepup_enabled", "0")
    ewa = bridge_db.user("ewa", email="ewa@example.test")
    bridge_db.user("off", email="off@example.test")
    bridge_db.execute("UPDATE users SET disabled_at = CURRENT_TIMESTAMP(6), is_active = 0 WHERE username = 'off'")
    signed_in, person = bridge_http.client(), bridge_http.client()
    assert signed_in.sign_in("ewa").status == 200
    person.get("auth_state")
    answers = [person.post("password_forgotten", {"email": address}) for address in ("nobody@example.test", "off@example.test", "ewa@example.test")]
    assert [(answer.status, answer.json) for answer in answers] == [(200, {"success": True})] * 3
    (letter,) = bridge_php.mail()
    token = _token(letter, "password")
    minutes = bridge_db.value("SELECT TIMESTAMPDIFF(MINUTE, CURRENT_TIMESTAMP(6), expires_at) FROM user_activation_tokens WHERE user_id = %s", (ewa,))
    assert 28 <= minutes <= 30
    bridge_db.insert("user_two_factor", user_id=ewa, secret_ciphertext="x", pending_since=1, enabled_at=1)
    assert person.post("password_link", {"token": token, "password": "calkiem nowe haslo", "password_confirm": "calkiem nowe haslo"}).status == 200
    assert signed_in.get("session").status == 401
    assert person.post("login", {"username": "ewa", "password": TEST_PASSWORD}).status == 401
    assert person.post("login", {"username": "ewa", "password": "calkiem nowe haslo"}).json["two_factor"]


def test_the_operators_new_link_ends_the_one_before(bridge_http, bridge_db, bridge_php) -> None:
    waiting = bridge_db.user("waiting", active=False, verified=False)
    bridge_db.user("operator", role="admin")
    operator, stranger = bridge_http.client(), bridge_http.client()
    assert operator.sign_in("operator").status == 200
    for _ in range(2):
        assert operator.post("admin_user_resend_activation", {"user_id": waiting}).status == 200
    stranger.get("auth_state")
    tokens = {_token(message, "activate") for message in bridge_php.mail()}
    assert len(tokens) == 2
    assert sorted(stranger.post("activate", {"token": token}).status for token in tokens) == [200, 422]


def test_a_new_address_is_confirmed_once_in_time_and_only_while_it_is_free(bridge_http, bridge_db, bridge_php) -> None:
    user = bridge_db.user("listener", email="old@example.test")
    client, mailbox = bridge_http.client(), bridge_http.client()
    assert client.sign_in("listener").status == 200
    mailbox.get("auth_state")

    def asked(address: str) -> str:
        bridge_php.clear_mail()
        assert client.post("account_email_request", {"email": address, "current_password": TEST_PASSWORD}).status == 200
        return next(_token(message, "email_change") for message in bridge_php.mail() if f"To: <{address}>" in message)

    def address() -> str:
        return bridge_db.value("SELECT email FROM users WHERE id = %s", (user,))

    token = asked("late@example.test")
    bridge_db.execute("UPDATE user_activation_tokens SET expires_at = DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL 1 HOUR)")
    assert mailbox.post("email_change_confirm", {"token": token}).status == 422
    token = asked("taken@example.test")
    other = bridge_db.user("other", email="taken@example.test")
    assert mailbox.post("email_change_confirm", {"token": token}).status == 422
    bridge_db.execute("DELETE FROM users WHERE id = %s", (other,))
    assert address() == "old@example.test"
    token = asked("new@example.test")
    assert mailbox.post("email_change_confirm", {"token": token}).status == 200 and address() == "new@example.test"
    assert mailbox.post("email_change_confirm", {"token": token}).status == 422


def test_deleting_a_group_never_leaves_an_administrator_a_guest(bridge_http, bridge_db) -> None:
    family = bridge_db.group("family", can_access_music=1)
    bridge_db.user("owner", role="super_admin", group=family)
    bridge_db.user("listener", group=family)
    owner = bridge_http.client()
    assert owner.sign_in("owner").status == 200
    guests, users = bridge_db.group_id("guest"), bridge_db.group_id("user")
    assert owner.post("admin_group_delete", {"id": users}).status == 422
    assert owner.post("admin_group_delete", {"id": family, "replacement_id": guests}).status == 200
    left = {row["username"]: (row["permission_group_id"], row["is_guest"]) for row in bridge_db.rows("SELECT * FROM users")}
    assert left == {"owner": (users, 0), "listener": (guests, 1)}
    assert owner.get("admin").status == 200


def test_a_group_is_made_changed_and_kept_within_its_limits(bridge_http, bridge_db) -> None:
    bridge_db.user("operator", role="admin")
    client = bridge_http.client()
    assert client.sign_in("operator").status == 200
    made = client.post("admin_group_save", {"name": "Kuzyni", "can_access_music": True, "download_limit": 5})
    assert made.status == 200
    changed = {"id": made.json["id"], "name": "Kuzynostwo", "can_access_movies": True, "download_limit": 7}
    assert client.post("admin_group_save", changed).status == 200
    row = bridge_db.row("SELECT * FROM permission_groups WHERE id = %s", (made.json["id"],))
    assert [row[key] for key in ("name", "can_access_music", "can_access_movies", "download_limit")] == ["Kuzynostwo", 0, 1, 7]
    assert client.post("admin_group_save", {**changed, "download_limit": -1}).status == 422
    assert client.post("admin_group_save", {**changed, "id": 999_999}).status == 404


def test_who_may_make_whom(bridge_http, bridge_db) -> None:
    bridge_db.user("owner", role="super_admin")
    bridge_db.user("operator", role="admin")
    guests = bridge_db.group_id("guest")

    def make(client, name: str, role: str, **more) -> int:
        pair = {"password": TEST_PASSWORD, "password_confirm": TEST_PASSWORD}
        return client.post("admin_user_create", {"username": name, "role": role, **pair, **more}).status

    owner, operator = bridge_http.client(), bridge_http.client()
    for client, name in ((owner, "owner"), (operator, "operator")):
        assert client.sign_in(name).status == 200 and client.confirm().status == 200
    assert (make(operator, "one", "user"), make(operator, "two", "admin"), make(owner, "three", "admin")) == (201, 403, 201)
    assert make(owner, "four", "admin", permission_group_id=guests) == 422
    assert make(owner, "five", "user", permission_group_id=guests) == 201
    made = {row["username"]: (row["role"], row["is_guest"]) for row in bridge_db.rows("SELECT * FROM users WHERE username NOT LIKE 'o%%r'")}
    assert made == {"one": ("user", 0), "three": ("admin", 0), "five": ("user", 1)}


def test_the_operator_lets_a_waiting_account_in_but_no_administrator_back(bridge_http, bridge_db) -> None:
    bridge_db.user("operator", role="admin")
    waiting = bridge_db.user("waiting", active=False, verified=False)
    dismissed = bridge_db.user("dismissed", role="admin", active=False)
    bridge_db.execute("UPDATE users SET disabled_at = CURRENT_TIMESTAMP(6) WHERE id = %s", (dismissed,))
    operator, person = bridge_http.client(), bridge_http.client()
    assert operator.sign_in("operator").status == 200
    assert operator.post("admin_user_activate", {"user_id": waiting}).status == 200
    assert operator.post("admin_user_activate", {"user_id": dismissed}).status == 403
    assert person.sign_in("waiting").status == 200


def test_somebody_asked_to_prove_they_are_a_person_goes_on_once_they_have(bridge_http, bridge_db, bridge_library) -> None:
    bridge_library.scan("music", "music", ["Loose.mp3"])
    bridge_db.setting("stepup_request_soft", "10")
    bridge_db.setting("captcha_pow_max_number", "1000")
    bridge_db.user("listener")
    client = bridge_http.client()
    assert client.sign_in("listener").status == 200
    answers = [client.get("browse", kind="music").status for _ in range(12)]
    assert answers == [200] * answers.count(200) + [428] * answers.count(428) and 428 in answers and answers[0] == 200
    puzzle = client.get("captcha_challenge").json["challenge"]
    assert client.post("captcha_pass", {"token": solve(puzzle)}).status == 200
    assert client.get("browse", kind="music").status == 200


def test_what_an_operator_may_not_do_to_their_own_account(bridge_db, bridge_php) -> None:
    """Own second factor, own password and own role are not the panel's to change."""
    root = bridge_db.user("root", role="super_admin")
    second = bridge_db.user("second", role="super_admin")
    admin = bridge_db.user("admin", role="admin")
    user = bridge_db.user("listener")
    result = bridge_php.run(r"""
    $actions = new CatalogActions($db);
    $root = identity($db, 'root');
    $admin = identity($db, 'admin');
    $pair = ['password' => 'a long enough password', 'password_confirm' => 'a long enough password'];
    out([
        'own_twofa_root' => attempt(fn () => $actions->assertManageableUser($root, ROOT)),
        'own_twofa_admin' => attempt(fn () => $actions->assertManageableUser($admin, ADMIN)),
        'admin_resets_root' => attempt(fn () => $actions->assertManageableUser($admin, ROOT)),
        'admin_resets_user' => attempt(fn () => $actions->assertManageableUser($admin, USER)),
        'root_resets_admin' => attempt(fn () => $actions->assertManageableUser($root, ADMIN)),
        'user_resets_user' => attempt(fn () => $actions->assertManageableUser(identity($db, 'listener'), USER)),
        'own_password' => attempt(fn () => $actions->updateUser($root, ['user_id' => ROOT] + $pair)),
        'own_role' => attempt(fn () => $actions->updateUser($root, ['user_id' => ROOT, 'role' => 'user'])),
        'own_other_fields' => attempt(fn () => $actions->updateUser($root, ['user_id' => ROOT, 'role' => 'super_admin'])['success']),
        'others_password' => attempt(fn () => $actions->updateUser($root, ['user_id' => USER] + $pair)['success']),
        'demote_other_super' => attempt(fn () => $actions->updateUser($root, ['user_id' => SECOND, 'role' => 'admin'])['success']),
        'admin_edits_admin_password' => attempt(fn () => $actions->updateUser($admin, ['user_id' => ADMIN] + $pair)),
        'admin_promotes_user' => attempt(fn () => $actions->updateUser($admin, ['user_id' => USER, 'role' => 'admin'])),
        'long_password' => attempt(fn () => $actions->updateUser($root, ['user_id' => USER,
            'password' => str_repeat('p', 2000), 'password_confirm' => str_repeat('p', 2000)])['success']),
        'roles' => $db->query('SELECT username, role FROM users ORDER BY username')->fetchAll(PDO::FETCH_KEY_PAIR),
    ]);
    """.replace("ROOT", str(root)).replace("SECOND", str(second)).replace("ADMIN", str(admin)).replace("USER", str(user)))
    for key in ("own_twofa_root", "own_twofa_admin", "own_password", "own_role"):
        assert result[key]["error"] == "BridgeRequestException", key
    assert result["admin_resets_root"]["error"] == "BridgeAuthorizationException"
    assert result["user_resets_user"]["error"] == "BridgeAuthorizationException"
    assert result["admin_resets_user"]["ok"] is True and result["root_resets_admin"]["ok"] is True
    assert result["own_other_fields"] == {"ok": True, "value": True}
    assert result["others_password"] == {"ok": True, "value": True}
    assert result["demote_other_super"] == {"ok": True, "value": True}
    assert result["admin_edits_admin_password"]["error"] == "BridgeAuthorizationException"
    assert result["admin_promotes_user"]["error"] == "BridgeAuthorizationException"
    # One ceiling for every form that sets a password: what sign-up accepts, the panel accepts.
    assert result["long_password"] == {"ok": True, "value": True}
    assert result["roles"] == {"admin": "admin", "listener": "user", "root": "super_admin", "second": "admin"}


def test_closing_a_session_by_its_fingerprint_follows_the_account_rules(bridge_db, bridge_php) -> None:
    """A plain administrator cannot close a superadministrator's session, and the audit entry names whose it was."""
    ids = {name: bridge_db.user(name, role=role) for name, role in
           (("root", "super_admin"), ("admin", "admin"), ("listener", "user"), ("other", "user"))}
    prints = {}
    for name, user in ids.items():
        prints[name] = hashlib.sha256(f"session|{name}".encode()).hexdigest()
        bridge_db.insert("user_sessions", user_id=user, session_hash=bytes.fromhex(prints[name]), device_label=name)
    result = bridge_php.run(r"""
    $actions = new CatalogActions($db);
    $prints = json_decode('PRINTS', true);
    $close = fn (string $who, string $whose) => attempt(fn () => $actions->revokeSessions(identity($db, $who), ['fingerprint' => $prints[$whose]])['closed']);
    out([
        'user_closes_other' => $close('listener', 'other'),
        'admin_closes_root' => $close('admin', 'root'),
        'admin_closes_user' => $close('admin', 'other'),
        'user_closes_own' => $close('listener', 'listener'),
        'again' => $close('listener', 'listener'),
        'admin_closes_all_of_root' => attempt(fn () => $actions->revokeSessions(identity($db, 'admin'), ['others' => true, 'user_id' => ROOT])),
        'root_closes_admin' => $close('root', 'admin'),
        'open' => $db->query('SELECT device_label FROM user_sessions WHERE revoked_at IS NULL ORDER BY device_label')->fetchAll(PDO::FETCH_COLUMN),
        'audit' => $db->query("SELECT actor_user_id, target_id FROM audit_log WHERE action = 'session.revoke' ORDER BY id")->fetchAll(PDO::FETCH_NUM),
    ]);
    """.replace("PRINTS", json.dumps(prints)).replace("ROOT", str(ids["root"])))
    assert result["user_closes_other"] == {"ok": True, "value": 0}
    assert result["admin_closes_root"]["error"] == "BridgeAuthorizationException"
    assert result["admin_closes_all_of_root"]["error"] == "BridgeAuthorizationException"
    assert result["admin_closes_user"] == {"ok": True, "value": 1}
    assert result["user_closes_own"] == {"ok": True, "value": 1}
    assert result["again"] == {"ok": True, "value": 0}
    assert result["root_closes_admin"] == {"ok": True, "value": 1}
    assert result["open"] == ["root"]
    assert result["audit"] == [
        [ids["admin"], str(ids["other"])], [ids["listener"], str(ids["listener"])], [ids["root"], str(ids["admin"])],
    ]


def test_a_cover_is_stored_as_what_it_is_and_an_export_cannot_carry_a_formula(bridge_db, bridge_library, bridge_php) -> None:
    """The type stored is the one the picture has, and a title beginning with `=` is no formula in a spreadsheet."""
    bridge_library.scan("music", "music", ["=cmd.mp3", "Plain.mp3"])
    user = bridge_db.user("editor", role="admin")
    item = bridge_db.tag("=cmd.mp3", title="=HYPERLINK(\"http://x\")", artist="+Plus")
    bridge_db.insert("user_ratings", user_id=user, media_item_id=item, rating=4.0, favorite=1)
    picture = base64.b64encode(_png()).decode("ascii")
    result = bridge_php.run(r"""
    $actions = new CatalogActions($db);
    $me = identity($db, 'editor');
    $saved = attempt(fn () => $actions->saveArtwork($me, ['media_item_id' => ITEM, 'data_url' => 'data:image/jpeg;base64,PICTURE'])['success']);
    $export = $actions->exportRatings($me, 'csv');
    $parsed = PlaylistParser::parse($export['body']);
    out(['saved' => $saved,
         'stored' => $db->query('SELECT mime_type FROM media_artwork_overrides')->fetchColumn(),
         'served' => $actions->artwork($me, ITEM)['mime_type'],
         'not_a_picture' => attempt(fn () => $actions->saveArtwork($me, ['media_item_id' => ITEM,
             'data_url' => 'data:image/png;base64,' . base64_encode(str_repeat('not a picture ', 20))])),
         'csv' => $export['body'], 'label' => $parsed['entries'][0]['label'] ?? null]);
    """.replace("ITEM", str(item)).replace("PICTURE", picture))
    assert result["saved"] == {"ok": True, "value": True}
    assert result["stored"] == "image/png" and result["served"] == "image/png"
    assert result["not_a_picture"]["error"] == "BridgeRequestException"
    row = [line for line in result["csv"].splitlines() if "HYPERLINK" in line][0]
    assert '"\'=HYPERLINK(""http://x"")"' in row and '"\'+Plus"' in row
    # Coming home, the apostrophe is not part of the name.
    assert result["label"] == '+Plus - =HYPERLINK("http://x")'


def test_a_pass_earned_with_a_puzzle_does_not_open_a_form_the_operator_gave_another_lock(bridge_http, bridge_db) -> None:
    """In the application every pass is proof of work; the sign-in forms want the provider chosen for them."""
    bridge_db.user("listener")
    bridge_db.user("victim")
    bridge_db.setting("captcha_pow_max_number", "1000")
    for key, value in (("captcha_provider", "turnstile"), ("captcha_site_key_turnstile", "site-key"),
                       ("captcha_secret_key_turnstile", "secret-key"), ("captcha_login_mode", "always")):
        bridge_db.setting(key, value)
    client = bridge_http.client()
    client.get("auth_state")
    # Signing in itself is behind the provider now; open the session the way a browser with a session has it.
    bridge_db.setting("captcha_login_mode", "never")
    assert client.post("login", {"username": "listener", "password": TEST_PASSWORD}).status == 200
    bridge_db.setting("captcha_login_mode", "always")

    challenge = client.get("captcha_challenge").json["challenge"]
    earned = client.post("captcha_pass", {"token": solve(challenge)})
    assert earned.status == 200 and earned.json["success"] is True

    refused = client.post("login", {"username": "victim", "password": TEST_PASSWORD})
    assert refused.status == 428, "a puzzle solved inside the application is not the sign-in page's challenge"
    assert refused.json["captcha"]["provider"] == "turnstile"
    # The pass is still good for what it was earned for.
    assert client.get("session").status == 200


def test_the_bridge_says_nothing_about_what_runs_it(bridge_http) -> None:
    response = bridge_http.client().get("auth_state")
    assert response.header_values("X-Powered-By") == []


def test_wrong_current_passwords_are_limited_over_http_too(bridge_http, bridge_db) -> None:
    bridge_db.user("listener")
    client = bridge_http.client()
    assert client.sign_in("listener").status == 200
    payload = {"current_password": "definitely wrong", "new_password": "x" * 16, "new_password_confirm": "x" * 16}
    statuses = [client.post("account_password", payload).status for _ in range(11)]
    assert statuses == [422] * 10 + [429]
    started = time.monotonic()
    assert client.post("account_password", payload | {"current_password": TEST_PASSWORD}).status == 429
    assert time.monotonic() - started < 5


def test_interface_preferences_are_kept_with_the_account(bridge_http, bridge_db) -> None:
    """Language, colours and what the queue shows follow the person from one device to the next."""
    bridge_db.user("listener")
    bridge_db.user("somebody")
    client = bridge_http.client()
    assert client.sign_in("listener").status == 200
    # An account that never chose anything: the original in every respect.
    untouched = {"language": "pl", "theme": "emerald", "queue": {"index": True, "favorite": True, "rating": "own"}, "uncounted": False,
                 "hide_rude_presets": False, "level_loudness": True, "music_reserve": 3, "still_watching": True, "tracks": {"audio": "", "subtitles": ""}}
    assert client.get("session").json["preferences"] == untouched

    chosen = {"language": "en", "theme": "blue", "queue": {"index": False, "favorite": True, "rating": "average"}, "uncounted": True,
              "hide_rude_presets": True, "level_loudness": False, "music_reserve": 10, "still_watching": False, "tracks": {"audio": "pol", "subtitles": ""}}
    saved = client.post("account_preferences", {"preferences": chosen})
    assert saved.status == 200 and saved.json == {"success": True, "preferences": chosen}
    assert json.loads(bridge_db.value("SELECT preferences_json FROM users WHERE username = 'listener'")) == chosen

    # Another browser of the same account gets the same choice with its session.
    elsewhere = bridge_http.client()
    assert elsewhere.sign_in("listener").status == 200
    assert elsewhere.get("session").json["preferences"] == chosen
    # And another account is not touched by it.
    other = bridge_http.client()
    assert other.sign_in("somebody").status == 200
    assert other.get("session").json["preferences"] == untouched

    # Only the two names are colours; anything else is the original, and an unknown key is dropped.
    for unknown in ("pink", "BLUE", 7, None, ["blue"], {"name": "blue"}, True):
        answer = client.post("account_preferences", {"preferences": {**chosen, "theme": unknown, "wallpaper": "x"}})
        assert answer.status == 200 and answer.json["preferences"] == {**chosen, "theme": "emerald"}, unknown
    for minutes, kept in ((0, 0), (1, 1), (3, 3), (10, 10), (7, 3), ("10", 3), (True, 3), (None, 3), (-1, 3)):
        answer = client.post("account_preferences", {"preferences": {**chosen, "music_reserve": minutes}})
        assert answer.json["preferences"] == {**chosen, "music_reserve": kept}, minutes
    client.post("account_preferences", {"preferences": {**chosen, "theme": "pink"}})
    # Leaving the key out is "never chose", and the other keys stay what was sent.
    without = client.post("account_preferences", {"preferences": {"language": "en", "queue": chosen["queue"]}})
    assert without.json["preferences"] == {**chosen, "theme": "emerald"}
    assert client.post("account_preferences", {"preferences": chosen}).json["preferences"]["theme"] == "blue"
    assert client.get("session").json["preferences"] == chosen

    # A value written to the column by hand, or by an older version, is read by the same rule.
    bridge_db.execute("UPDATE users SET preferences_json = %s WHERE username = 'listener'",
                      (json.dumps({"language": "en", "theme": "neon"}),))
    assert client.get("session").json["preferences"] == {**untouched, "language": "en"}
    bridge_db.execute("UPDATE users SET preferences_json = NULL WHERE username = 'listener'")
    assert client.get("session").json["preferences"] == untouched


def test_deleting_an_account_takes_everything_that_is_its_own(bridge_db, bridge_library, bridge_php) -> None:
    """One account's ratings leave the averages with it.

    What is the account's own goes: by its foreign keys, and by hand where a row names the account without one (a guest link to its
    playlist, step-up and sign-in counters). What is somebody else's stays, and so do the play totals and the audit trail.
    """
    bridge_library.scan("music", "music", ["Abel/Waterhen.mp3", "Abel/SOS.mp3"])
    later = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
    root = bridge_db.user("root", role="super_admin")
    admin = bridge_db.user("admin", role="admin")
    listener = bridge_db.user("listener")
    other = bridge_db.user("other")
    waterhen = bridge_db.item_id("Abel/Waterhen.mp3", "music")
    sos = bridge_db.item_id("Abel/SOS.mp3", "music")
    bridge_db.insert("user_ratings", user_id=listener, media_item_id=waterhen, rating=5, favorite=1)
    bridge_db.insert("user_ratings", user_id=listener, media_item_id=sos, rating=1, favorite=0)
    bridge_db.insert("user_ratings", user_id=other, media_item_id=waterhen, rating=2, favorite=0)
    mine = bridge_db.insert("user_collections", user_id=listener, name="Moja", media_kind="music")
    theirs = bridge_db.insert("user_collections", user_id=other, name="Cudza", media_kind="music")
    bridge_db.insert("user_collection_items", collection_id=mine, media_item_id=waterhen, position=1)
    bridge_db.insert("user_collection_ratings", user_id=other, collection_id=mine, rating=4)
    bridge_db.insert("user_collection_ratings", user_id=listener, collection_id=theirs, rating=3)
    bridge_db.insert("guest_links", token_hash=hashlib.sha256(b"to-mine").digest(), created_by=other,
                     target_kind="collection", target_id=mine, expires_at=later)
    bridge_db.insert("guest_links", token_hash=hashlib.sha256(b"to-theirs").digest(), created_by=other,
                     target_kind="collection", target_id=theirs, expires_at=later)
    bridge_db.insert("guest_links", token_hash=hashlib.sha256(b"by-listener").digest(), created_by=listener,
                     target_kind="collection", target_id=theirs, expires_at=later)
    bridge_db.insert("playback_stats", user_id=listener, media_item_id=waterhen, last_position_ms=1000, play_count=3)
    bridge_db.insert("playback_queues", user_id=listener, device_id="phone")
    bridge_db.insert("user_sessions", user_id=listener, session_hash=hashlib.sha256(b"listener").digest())
    bridge_db.insert("stepup_counters", context="request", subject=f"u:{listener}", bucket=1)
    bridge_db.insert("stepup_subjects", subject=f"u:{listener}", context="request", state="paused", updated_at=1)
    for kind, identifier in (("login", "listener"), ("login_account", f"user:{listener}"), ("login_2fa", f"user:{listener}")):
        bridge_db.insert("auth_attempts", kind=kind, client_hash="0" * 64, identifier=identifier)
    bridge_db.insert("user_activation_tokens", user_id=listener, purpose="email_change", token_hash="0" * 64, expires_at=later)
    bridge_db.insert("download_events", user_id=listener, kind="file", item_count=1)
    bridge_db.insert("user_two_factor", user_id=listener, secret_ciphertext="x", pending_since=1)
    bridge_db.insert("media_play_totals", media_item_id=waterhen, play_count=7)
    bridge_db.insert("audit_log", actor_user_id=listener, action="collection.create", target_type="collection",
                     target_id=str(mine))
    result = bridge_php.run(r"""
    $actions = new CatalogActions($db);
    $admin = identity($db, 'admin');
    $root = identity($db, 'root');
    $count = fn (string $sql) => (int) $db->query($sql)->fetchColumn();
    out([
        'preview' => attempt(fn () => $actions->deleteUser($admin, ['user_id' => LISTENER, 'dry_run' => true])),
        'unconfirmed' => attempt(fn () => $actions->deleteUser($admin, ['user_id' => LISTENER])),
        'misspelt' => attempt(fn () => $actions->deleteUser($admin, ['user_id' => LISTENER, 'confirm_username' => 'Listener'])),
        'by_a_user' => attempt(fn () => $actions->deleteUser(identity($db, 'other'), ['user_id' => LISTENER, 'confirm_username' => 'listener'])),
        'admin_deletes_root' => attempt(fn () => $actions->deleteUser($admin, ['user_id' => ROOT, 'confirm_username' => 'root'])),
        'own' => attempt(fn () => $actions->deleteUser($root, ['user_id' => ROOT, 'confirm_username' => 'root'])),
        'deleted' => attempt(fn () => $actions->deleteUser($admin, ['user_id' => LISTENER, 'confirm_username' => ' listener '])['removed']),
        'again' => attempt(fn () => $actions->deleteUser($admin, ['user_id' => LISTENER, 'confirm_username' => 'listener'])),
        'left' => [
            'account' => $count('SELECT COUNT(*) FROM users WHERE id = LISTENER'),
            'ratings' => $count('SELECT COUNT(*) FROM user_ratings WHERE user_id = LISTENER'),
            'collections' => $count('SELECT COUNT(*) FROM user_collections WHERE user_id = LISTENER'),
            'items_of_mine' => $count('SELECT COUNT(*) FROM user_collection_items WHERE collection_id = MINE'),
            'votes_on_mine' => $count('SELECT COUNT(*) FROM user_collection_ratings WHERE collection_id = MINE'),
            'my_votes' => $count('SELECT COUNT(*) FROM user_collection_ratings WHERE user_id = LISTENER'),
            'links' => $db->query('SELECT target_id FROM guest_links ORDER BY id')->fetchAll(PDO::FETCH_COLUMN),
            'history' => $count('SELECT COUNT(*) FROM playback_stats WHERE user_id = LISTENER'),
            'queues' => $count('SELECT COUNT(*) FROM playback_queues WHERE user_id = LISTENER'),
            'sessions' => $count('SELECT COUNT(*) FROM user_sessions WHERE user_id = LISTENER'),
            'stepup' => $count("SELECT COUNT(*) FROM stepup_counters WHERE subject = 'u:LISTENER'")
                + $count("SELECT COUNT(*) FROM stepup_subjects WHERE subject = 'u:LISTENER'"),
            'attempts' => $count("SELECT COUNT(*) FROM auth_attempts WHERE identifier IN ('listener', 'user:LISTENER')"),
            'average' => (float) $db->query('SELECT AVG(rating) FROM user_ratings WHERE media_item_id = WATERHEN')->fetchColumn(),
            'totals' => $count('SELECT play_count FROM media_play_totals WHERE media_item_id = WATERHEN'),
            'others_collection' => $count('SELECT COUNT(*) FROM user_collections WHERE id = THEIRS'),
            'orphaned_audit' => $count("SELECT COUNT(*) FROM audit_log WHERE action = 'collection.create' AND actor_user_id IS NULL"),
            'audit' => $db->query("SELECT actor_user_id, target_id FROM audit_log WHERE action = 'user.delete'")->fetchAll(PDO::FETCH_NUM),
        ],
    ]);
    """.replace("LISTENER", str(listener)).replace("ROOT", str(root)).replace("MINE", str(mine))
        .replace("THEIRS", str(theirs)).replace("WATERHEN", str(waterhen)))
    assert result["preview"]["ok"] is True
    assert result["preview"]["value"]["removes"] == {
        "ratings": 2, "favorites": 1, "collections": 1, "collection_votes": 1, "history": 1, "guest_links": 1, "sessions": 1,
    }
    for key in ("unconfirmed", "misspelt", "own"):
        assert result[key]["error"] == "BridgeRequestException", key
    assert result["by_a_user"]["error"] == "BridgeAuthorizationException"
    assert result["admin_deletes_root"]["error"] == "BridgeAuthorizationException"
    assert result["deleted"]["ok"] is True and result["deleted"]["value"]["ratings"] == 2
    assert result["again"]["error"] == "CatalogItemNotFoundException"
    left = result["left"]
    for key in ("account", "ratings", "collections", "items_of_mine", "votes_on_mine", "my_votes", "history",
                "queues", "sessions", "stepup", "attempts"):
        assert left[key] == 0, key
    # The link another account made to the deleted playlist went with it; its link to its own stays.
    assert left["links"] == [theirs]
    assert left["average"] == 2.0
    assert left["totals"] == 7
    assert left["others_collection"] == 1
    assert left["orphaned_audit"] == 1
    assert left["audit"] == [[admin, str(listener)]]
    # Whatever else names an account: every column with a user in it, wherever a later migration puts it.
    named = bridge_db.rows(
        "SELECT table_name AS t, column_name AS c FROM information_schema.columns WHERE table_schema = %s"
        " AND (column_name LIKE '%%user_id' OR column_name IN ('created_by', 'updated_by', 'revoked_by'))", (bridge_db.config.name,)
    )
    assert {"user_two_factor", "download_events", "user_activation_tokens", "user_sessions"} <= {row["t"] for row in named}
    assert [row for row in named if bridge_db.value(f"SELECT COUNT(*) FROM `{row['t']}` WHERE `{row['c']}` = %s", (listener,))] == []


def test_a_password_set_on_the_command_line_opens_the_account_and_ends_its_sessions(bridge_db, bridge_http) -> None:
    owner = bridge_db.user("owner", role="super_admin")
    device = bridge_http.client()
    assert device.sign_in("owner").status == 200 and device.get("session").status == 200
    bridge_db.insert("user_activation_tokens", user_id=owner, purpose="reset", token_hash="0" * 64, expires_at=datetime(2037, 1, 1))
    hashed = accounts.php_password_hash("a brand new password", php_binary())
    assert accounts.change_password(bridge_db.config, username="owner", password_hash=hashed) == owner
    assert device.get("session").status == 401
    assert bridge_db.value("SELECT consumed_at IS NOT NULL FROM user_activation_tokens WHERE user_id = %s", (owner,)) == 1
    assert bridge_http.client().sign_in("owner").status != 200
    assert bridge_http.client().sign_in("owner", "a brand new password").status == 200
    logged = json.loads(bridge_db.value("SELECT details_json FROM audit_log WHERE action = 'user.update' ORDER BY id DESC LIMIT 1"))
    assert logged == {"username": "owner", "password_changed": True, "via": "cli"}
    with pytest.raises(accounts.AccountError, match="Nie ma konta"):
        accounts.change_password(bridge_db.config, username="nobody", password_hash=hashed)
