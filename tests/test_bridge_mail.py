"""Letters the server sends: whether they went out, to whom, how often and in which language."""
from __future__ import annotations

import json
import socketserver
import threading
from collections.abc import Callable, Iterator

import pytest
from bridge_harness import TEST_PASSWORD
from test_bridge_accounts import GATEWAY

from media_server.housekeeping import forget_old_traces


class _PostOffice(socketserver.ThreadingTCPServer):
    """A mail server that takes letters and is rude in the way it was told to be."""

    allow_reuse_address = daemon_threads = True

    def __init__(self, *, farewell: bool = True, verdict: str = "250 taken") -> None:
        super().__init__(("127.0.0.1", 0), _Clerk)
        self.farewell, self.verdict, self.letters = farewell, verdict, []
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def php(self) -> str:
        return (f"new Mailer(['host' => '127.0.0.1', 'port' => {self.server_address[1]}, 'security' => 'none', "
                "'from_address' => 'media@example.test'], $db)")


class _Clerk(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        office: _PostOffice = self.server  # type: ignore[assignment]
        say = lambda line: self.wfile.write(line.encode() + b"\r\n")  # noqa: E731
        say("220 post office")
        while line := self.rfile.readline().decode().strip():
            command = line.split()[0].upper()
            if command == "DATA":
                say("354 go on")
                letter = b""
                while (part := self.rfile.readline()) != b".\r\n":
                    letter += part
                if office.verdict.startswith("250"):
                    office.letters.append(letter.decode())
                say(office.verdict)
            elif command == "QUIT":
                if office.farewell:
                    say("221 bye")
                return
            else:
                say("250 yes")


@pytest.fixture
def post_office() -> Iterator[Callable[..., _PostOffice]]:
    offices: list[_PostOffice] = []

    def open_one(**manners: object) -> _PostOffice:
        offices.append(_PostOffice(**manners))  # type: ignore[arg-type]
        return offices[-1]

    yield open_one
    for office in offices:
        office.shutdown()
        office.server_close()


SEND = """
$refusal = null;
try {
    MAILER->send('somebody@example.test', 'Temat', "Treść\\n");
} catch (RuntimeException $error) {
    $refusal = $error->getMessage();
}
out([$refusal, array_map(static fn (array $row): string => $row['text'] . ': ' . $row['detail'], MAILER->failures())]);
"""


def test_a_letter_the_mail_server_took_is_sent_whatever_it_says_to_the_farewell(bridge_db, bridge_php, post_office) -> None:
    """A missing goodbye does not bring the same letter again the next day."""
    rude = post_office(farewell=False)
    assert bridge_php.run(SEND.replace("MAILER", f"({rude.php()})")) == [None, []]
    assert len(rude.letters) == 1


def test_the_panel_hears_why_a_letter_did_not_go_out_until_one_does(bridge_db, bridge_php, post_office) -> None:
    full, polite = post_office(verdict="554 5.2.2 skrzynka pełna"), post_office()
    refused, panel = bridge_php.run(SEND.replace("MAILER", f"({full.php()})"))
    assert refused == "Serwer poczty odrzucił polecenie: 554 5.2.2 skrzynka pełna" and panel == [f"Ostatni list z serwera nie wyszedł: {refused}"]
    assert bridge_php.run(SEND.replace("MAILER", f"({polite.php()})")) == [None, []]


def test_an_operator_is_told_when_the_link_cannot_be_sent(bridge_db, bridge_php, post_office) -> None:
    waiting = _waiting(bridge_db, "waiting", 1)
    closed = post_office(verdict="554 no")
    answer = bridge_php.run(f"""
    $gateway = new AccountGateway($db, {closed.php()}, 'http://media.test/', null, 0);
    out(attempt(fn () => $gateway->adminResendActivation({waiting})));
    """)
    assert answer == {"ok": False, "error": "BridgeRequestException", "message": "Nie udało się wysłać wiadomości. Sprawdź ustawienia poczty."}


def _waiting(bridge_db, name: str, days: int, **more: object) -> int:
    """An account signed up for some days ago, and never confirmed; ``more`` says what else happened to it."""
    account = bridge_db.user(name)
    state = {"email": f"{name}@example.test", "is_active": 0, "email_verified_at": None, "disabled_at": None, "last_login_at": None, **more}
    bridge_db.execute(f"UPDATE users SET created_at = DATE_SUB(NOW(6), INTERVAL %s DAY), {', '.join(f'{column} = %s' for column in state)} WHERE id = %s",
                      (days, *state.values(), account))
    return account


def _reads_english(bridge_db, account: int) -> None:
    bridge_db.execute("""UPDATE users SET preferences_json = '{"language": "en"}' WHERE id = %s""", (account,))


def test_an_account_nobody_confirmed_makes_way_for_the_owner_of_the_address(bridge_db, bridge_php) -> None:
    """Somebody's slip of the finger must not hold an address for ever."""
    bridge_db.setting("registration_enabled", "1")
    former = _waiting(bridge_db, "wrong", 2)
    result = bridge_php.run(GATEWAY + r"""
    $again = fn (string $name, string $address) => $gateway->register($name, 'wrong@example.test', 'a long enough password', $address);
    out([$again('owner', '192.0.2.1'), $again('third', '192.0.2.2')]);
    """)
    assert result == [{"status": "pending", "spooled": True}] * 2
    assert bridge_db.rows("SELECT username FROM users WHERE email = 'wrong@example.test'") == [{"username": "owner"}]
    assert bridge_db.value("SELECT COUNT(*) FROM users WHERE id = %s", (former,)) == 0
    # The second came while the first one's link was still good: the letter says an account waits, and not that it is theirs.
    waiting, link = sorted(bridge_php.mail(), key=lambda letter: "?activate=" in letter)
    assert "?activate=" in link and "Cześć owner" in link
    assert "„owner”" in waiting and "czeka ono na potwierdzenie" in waiting and "?activate=" not in waiting


@pytest.mark.parametrize("opened", [{"is_active": 1}, {"disabled_at": "2026-01-01"}, {"last_login_at": "2026-01-01"}, {"email_verified_at": "2026-01-01"}])
def test_an_account_somebody_opened_or_closed_keeps_its_address(bridge_db, bridge_php, opened: dict[str, object]) -> None:
    bridge_db.setting("registration_enabled", "1")
    kept = _waiting(bridge_db, "kept", 60, **opened)
    bridge_php.run(GATEWAY + "out($gateway->register('owner', 'kept@example.test', 'a long enough password', '192.0.2.1'));")
    assert bridge_db.rows("SELECT id FROM users WHERE email = 'kept@example.test'") == [{"id": kept}]
    forget_old_traces(bridge_db.config)
    assert bridge_db.value("SELECT COUNT(*) FROM users WHERE id = %s", (kept,)) == 1


@pytest.mark.parametrize(("setting", "left"), [(None, ["fresh", "from_the_panel"]), ("30", ["fresh", "from_the_panel", "month"]),
                                               ("0", ["fresh", "from_the_panel", "month", "old"])])
def test_accounts_nobody_confirmed_go_at_night(bridge_db, setting: str | None, left: list[str]) -> None:
    for name, days in (("fresh", 13), ("month", 20), ("old", 200)):
        _waiting(bridge_db, name, days)
    _waiting(bridge_db, "from_the_panel", 200, email=None)
    if setting is not None:
        bridge_db.setting("unconfirmed_account_days", setting)
    report = forget_old_traces(bridge_db.config)
    names = [row["username"] for row in bridge_db.rows("SELECT username FROM users WHERE is_active = 0 ORDER BY username")]
    assert names == left and report["unconfirmed_accounts"] == 4 - len(left)


def test_a_name_taken_in_the_same_moment_is_answered_like_any_taken_name(bridge_db, bridge_php) -> None:
    bridge_db.setting("registration_enabled", "1")
    answers = bridge_php.run(r"""
    final class Rival extends PDO
    {
        public ?PDO $other = null;
        public function prepare(string $query, array $options = []): PDOStatement|false
        {
            if ($this->other !== null && str_starts_with(ltrim($query), 'INSERT INTO users')) {
                $this->other->exec("INSERT INTO users (username, password_hash, role) VALUES ('wanted', 'x', 'user')");
                $this->other = null;
            }
            return parent::prepare($query, $options);
        }
    }
    $rival = new Rival((string) getenv('MEDIA_TEST_DSN'), (string) getenv('MEDIA_TEST_DB_USER'), (string) getenv('MEDIA_TEST_DB_PASSWORD'),
        [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION, PDO::ATTR_EMULATE_PREPARES => false]);
    $answers = [];
    foreach (['1', '0'] as $needed) {
        $db->exec("DELETE FROM users WHERE username = 'wanted'");
        $db->exec("REPLACE INTO app_settings (setting_key, setting_value) VALUES ('registration_requires_activation', '{$needed}')");
        $rival->other = $db;
        $gateway = new AccountGateway($rival, $mailer, 'http://media.test/', null, 0);
        $answers[] = attempt(fn () => $gateway->register('wanted', "new{$needed}@example.test", 'a long enough password', "192.0.2.{$needed}"));
    }
    out($answers);
    """)
    assert answers[0] == {"ok": True, "value": {"status": "pending", "spooled": True}}
    assert answers[1] == {"ok": False, "error": "BridgeRequestException", "message": "Ta nazwa użytkownika jest już zajęta."}
    [letter] = bridge_php.mail()
    assert "„wanted”" in letter and "Ta nazwa jest już zajęta" in letter


def test_letters_come_in_the_language_of_the_account(bridge_db, bridge_php) -> None:
    bridge_db.setting("registration_enabled", "1")
    reader = bridge_db.user("reader", email="reader@example.test")
    _reads_english(bridge_db, reader)
    bridge_php.run(GATEWAY + r"""
    $gateway->register('newcomer', 'new@example.test', 'a long enough password', '192.0.2.1', 'en');
    $gateway->resendActivation('new@example.test', '192.0.2.1');
    $gateway->register('newcomer', 'other@example.test', 'a long enough password', '192.0.2.2', 'en');
    $gateway->register('somebody', 'reader@example.test', 'a long enough password', '192.0.2.3', 'pl');
    $gateway->requestEmailChange(READER, 'changed@example.test', PASSWORD, '192.0.2.4', 'mine');
    out(null);
    """.replace("READER", str(reader)).replace("PASSWORD", json.dumps(TEST_PASSWORD)))
    letters = bridge_php.mail()
    assert len(letters) == 6 and all("Hello" in letter and "Cześć" not in letter for letter in letters)
    assert not any("{" in letter for letter in letters)
    assert json.loads(bridge_db.value("SELECT preferences_json FROM users WHERE username = 'newcomer'"))["language"] == "en"


@pytest.mark.parametrize(("count", "polish"), [(1, "pojawiła się 1 nowa pozycja:"), (2, "pojawiły się 2 nowe pozycje:"), (5, "pojawiło się 5 nowych pozycji:"),
                                               (12, "pojawiło się 12 nowych pozycji:"), (22, "pojawiły się 22 nowe pozycje:")])
def test_the_weekly_summary_counts_like_a_person(bridge_db, bridge_library, bridge_php, count: int, polish: str) -> None:
    bridge_library.scan("movies", "movies", [f"Film {number:02}.mkv" for number in range(count)])
    for name in ("polak", "reader"):
        user = bridge_db.user(name, email=f"{name}@example.test", role="admin")
        bridge_db.insert("user_digests", user_id=user, frequency="weekly")
    _reads_english(bridge_db, user)
    result = bridge_php.run("out((new LibraryDigest($db, $mailer, 'http://media.test/'))->run());")
    assert result["sent"] == 2
    letters = {"polak" if "polak@" in letter else "reader": letter for letter in bridge_php.mail()}
    assert polish in letters["polak"] and f"Filmy ({count}):" in letters["polak"]
    assert f"{count} new item{'' if count == 1 else 's'} in the library:" in letters["reader"] and f"Films ({count}):" in letters["reader"]
