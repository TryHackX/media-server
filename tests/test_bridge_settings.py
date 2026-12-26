"""A slip in the private configuration: the bridge goes on, and says what is wrong where somebody will see it."""
from __future__ import annotations

import socket
import threading

import pytest
from bridge_harness import BridgeServer


@pytest.fixture
def listening():
    """A port that writes down the first bytes of whoever comes, and says what the test tells it to."""
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(10)
    heard: list[bytes] = []
    greeting: list[bytes] = [b""]

    def serve() -> None:
        while True:
            try:
                caller, _ = listener.accept()
            except OSError:
                return
            with caller:
                caller.settimeout(5)
                caller.sendall(greeting[0])
                try:
                    heard.append(caller.recv(4096))
                except OSError:
                    heard.append(b"")

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield listener.getsockname()[1], heard, greeting
    listener.close()
    thread.join(timeout=10)


def _send(bridge_php, port: int, security: str) -> str:
    """What the mailer says of a message, with this word as the configuration has it."""
    return bridge_php.run(r"""
    $mail = (new ReflectionMethod(TryHackX\Media\Integration\BridgeConfigLoader::class, 'withDefaults'))->invoke(null, ['mail' => [
        'host' => '127.0.0.1', 'port' => %d, 'security' => '%s', 'username' => 'me', 'password' => 'the password of the mailbox', 'from_address' => 'me@example.test',
    ]]);
    try {
        Mailer::fromConfig($mail)->send('you@example.test', 'Subject', 'Body');
        out('sent');
    } catch (Throwable $error) {
        out($error->getMessage());
    }
    """ % (port, security))


@pytest.mark.parametrize("word", ["ssl", "SMTPS", "SSL/TLS", "tls"])
def test_the_word_other_programs_use_for_encryption_means_encryption(bridge_php, listening, word: str) -> None:
    """ "ssl" sent the password of the mailbox as plain text."""
    port, heard, _ = listening
    _send(bridge_php, port, word)
    assert heard and heard[0][:2] == b"\x16\x03", "the first thing said is the beginning of an encrypted connection"


def test_an_unknown_word_sends_nothing_at_all(bridge_php, listening) -> None:
    port, heard, _ = listening
    assert _send(bridge_php, port, "yes") == "Nieznana wartość mail.security: yes. Przy porcie 587 wpisz starttls, przy 465 tls."
    assert heard == []


def test_a_server_that_hangs_up_is_explained(bridge_php, listening) -> None:
    """A port meant for encryption says nothing to whoever does not begin with it, and the message ended with a colon."""
    port, _, greeting = listening
    greeting[0] = b"220 ready\r\n"
    assert "Serwer poczty nie odpowiada" in _send(bridge_php, port, "starttls")


def test_the_panel_says_what_the_settings_hide(bridge_http, bridge_php, bridge_db, tmp_path) -> None:
    bridge_db.user("boss", role="admin")
    bridge_db.user("listener")

    def notices(client) -> list[tuple[str, str]]:
        assert client.sign_in("boss").status == 200
        return [(notice["text"].split(",")[0], notice["detail"]) for notice in client.get("admin").json["admin"]["notices"]]

    assert notices(bridge_http.client()) == []
    behind_nobody = bridge_http.client(address="198.51.100.4")
    assert notices(behind_nobody) == [("Strona działa za pośrednikiem", "127.0.0.1")]
    slips = {"proxy": {"trusted": "127.0.0.1/32, 203.0.113.l0"}, "mail": {"security": "yes"}}
    server = BridgeServer(bridge_php, bridge_db, tmp_path, settings=slips)
    try:
        assert notices(server.client(address="198.51.100.4")) == [
            ("Adres w [proxy] trusted jest nieczytelny", "203.0.113.l0"), ("Nieznana wartość mail.security", "yes")
        ]
        assert "203.0.113.l0" in server.errors()
    finally:
        server.stop()
    listener = bridge_http.client(address="198.51.100.4")
    listener.sign_in("listener")
    assert listener.get("admin").status == 403
