"""The Apache files of a WampServer installation: generated, edited and undone as text."""
from __future__ import annotations

import pytest
from media_tools import rules_of
from setup_harness import CERTS, HTTPD_CONF, SECURE_HOST, STOCK_VHOSTS, WAMP_EXAMPLE, _render
from test_apache_examples import BROAD_OPEN, NARROW_DENY, _internal_routes, closes

from installer.setup_helper import apacheconf

ALL_MODES = [
    {"mode": "local"},
    {"mode": "lan"},
    {"mode": "direct", "host_name": "media.example.org", **CERTS, "add_listen_443": True},
    {"mode": "vps", "vps_addresses": ("203.0.113.10", "2001:db8::10"), **CERTS, "add_listen_443": True},
    {"mode": "vps", "vps_addresses": ("203.0.113.10",), "allow_lan": True, **CERTS},
]


@pytest.mark.parametrize("options", ALL_MODES, ids=lambda o: o["mode"] + ("+lan" if o.get("allow_lan") else ""))
def test_every_generated_file_keeps_the_examples_guarantees(options: dict[str, object]) -> None:
    text = _render(service_port=8766, **options)
    lines = text.splitlines()

    assert lines[0].startswith(apacheconf.MANAGED_MARKER)
    assert rules_of(text).count('Define TRYHACKX_MEDIA_ROOT "C:/TryHackX/MediaServer"') == 1
    assert "C:/wamp64/media-server" not in text
    # The service port is the configured one in both proxy lines, and nowhere the default.
    assert text.count("http://127.0.0.1:8766/") == 2 and ":8765" not in text
    # The order that decides whether the internal routes are closed (tests/test_apache_examples.py).
    deny = next(i for i, line in enumerate(lines) if NARROW_DENY.search(line))
    broad = next(i for i, line in enumerate(lines) if BROAD_OPEN.search(line))
    assert deny > broad
    for route in ["health", *_internal_routes()]:
        assert closes(lines[deny], route)
    assert 'Header always set Cache-Control "no-store" "expr=-z %{resp:Cache-Control}"' in rules_of(text)
    # Loopback HTTP stays possible in every shape: that is how the owner opens http://localhost/.
    assert 'SetEnv TRYHACKX_BRIDGE_ALLOW_HTTP_LOCAL "1"' in rules_of(text)


def test_localhost_only_opens_nothing_to_anybody_else() -> None:
    directives = rules_of(_render(mode="local"))
    assert "Require all granted" not in directives
    assert directives.count("Require local") == 4
    assert not any(line.startswith(("Require ip", "<VirtualHost", "Listen", "SSL")) for line in directives)


def test_the_home_network_shape_admits_private_addresses_only() -> None:
    directives = rules_of(_render(mode="lan"))
    assert "Require all granted" not in directives
    assert directives.count("Require ip " + " ".join(apacheconf.PRIVATE_RANGES)) == 4
    assert not any(line.startswith(("<VirtualHost", "Listen")) for line in directives)


def test_behind_a_vps_only_the_vps_is_admitted_and_the_public_name_appears_nowhere() -> None:
    text = _render(mode="vps", vps_addresses=("203.0.113.10", "2001:db8::10"), host_name="media.example.org",
                   **CERTS, add_listen_443=True)
    directives = rules_of(text)
    assert "Require all granted" not in directives
    assert directives.count("Require ip 203.0.113.10 2001:db8::10") == 4
    assert not any("192.168.0.0/16" in line for line in directives)
    assert directives.count("Listen 443") == 1
    assert f"ServerName {apacheconf.ORIGIN_SERVER_NAME}" in directives
    assert 'SSLCertificateFile "C:/TryHackX/MediaServer/config/origin/origin-cert.pem"' in directives
    # A scanner that reaches the home address must not learn whose server it is.
    assert "media.example.org" not in text
    assert not any("Strict-Transport-Security" in line for line in directives)

    with_lan = rules_of(_render(mode="vps", vps_addresses=("203.0.113.10",), allow_lan=True, **CERTS))
    assert "Listen 443" not in with_lan
    assert with_lan.count("Require ip " + " ".join(apacheconf.PRIVATE_RANGES)) == 4


def test_a_directly_exposed_host_redirects_plain_http_and_sends_hsts() -> None:
    directives = rules_of(_render(mode="direct", host_name="Media.Example.ORG.", **CERTS, add_listen_443=True))
    assert directives.count("Require all granted") == 4
    assert directives.count("ServerName media.example.org") == 2
    assert 'RedirectMatch permanent "^/(.*)$" "https://media.example.org/$1"' in directives
    assert 'Header always set Strict-Transport-Security "max-age=31536000"' in directives


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"mode": "vps", **CERTS}, "adresu VPS"),
        ({"mode": "vps", "vps_addresses": ("vps.example.org",), **CERTS}, "nie jest adresem IP"),
        ({"mode": "direct", "host_name": "media", **CERTS}, "nazwą hosta"),
        ({"mode": "direct", "host_name": "media.example.org"}, "certyfikatu"),
        ({"mode": "local", "root": 'C:\\a"b'}, "Ścieżki nie da się"),
        ({"mode": "local", "service_port": 70000}, "Port usługi"),
        ({"mode": "everyone"}, "Nieznany tryb"),
    ],
)
def test_a_file_that_cannot_be_right_is_not_generated(options: dict[str, object], message: str) -> None:
    with pytest.raises(apacheconf.ApacheConfError, match=message):
        _render(**options)


def test_a_changed_example_is_noticed_rather_than_half_translated() -> None:
    template = WAMP_EXAMPLE.read_text(encoding="utf-8")
    conf = apacheconf.WampConf(root="C:/x")
    with pytest.raises(apacheconf.ApacheConfError, match="Define"):
        apacheconf.render_wamp_conf(template.replace("Define TRYHACKX_MEDIA_ROOT", "Define OTHER"), conf)
    extra = template + '\n<Location "/new-route">\n    Require all granted\n</Location>\n'
    with pytest.raises(apacheconf.ApacheConfError, match="oczekiwano 4"):
        apacheconf.render_wamp_conf(extra, conf)
    with pytest.raises(apacheconf.ApacheConfError, match="trasy transferu"):
        apacheconf.render_wamp_conf(template.replace("127.0.0.1:8765", "localhost:8765"), conf)


@pytest.mark.parametrize("options", [o for o in ALL_MODES if o["mode"] in {"direct", "vps"}], ids=lambda o: o["mode"] + ("+lan" if o.get("allow_lan") else ""))
def test_an_address_that_is_a_key_is_not_written_into_wamps_log(options: dict[str, object]) -> None:
    hosts = _render(**options).split("<VirtualHost ")[1:]
    assert hosts
    for host in hosts:
        directives = rules_of(host.partition("</VirtualHost>")[0])
        assert [line for line in directives if line.startswith("CustomLog")] == [f'CustomLog "${{INSTALL_DIR}}/logs/access.log" common {apacheconf.LOG_CONDITION}']
        assert set(apacheconf.UNLOGGED) <= set(directives)


def test_modules_follow_the_shape() -> None:
    assert "ssl_module" not in apacheconf.required_modules("local")
    assert {"ssl_module", "socache_shmcb_module", "proxy_http_module", "headers_module"} <= set(
        apacheconf.required_modules("vps")
    )


def test_the_local_host_is_pointed_at_the_application_and_can_be_pointed_back() -> None:
    changed, info = apacheconf.set_document_root(STOCK_VHOSTS, r"C:\TryHackX\MediaServer\public\assets\build")

    assert info == {"server_name": "localhost", "previous": "${INSTALL_DIR}/www", "managed": False, "changed": True}
    hosts = apacheconf.find_virtual_hosts(changed)
    assert hosts[0].document_root == "C:/TryHackX/MediaServer/public/assets/build"
    assert hosts[1].document_root == "c:/wamp64/www/shop"
    assert apacheconf.DOCROOT_MARKER + ' DocumentRoot "${INSTALL_DIR}/www"' in changed
    assert "\r\n" in changed and "\n" not in changed.replace("\r\n", "")
    # What goes into WAMP's file is ASCII: its encoding is not ours to know.
    assert changed.isascii()

    # Moving the installation updates the line and still remembers the ORIGINAL value.
    moved, info = apacheconf.set_document_root(changed, "D:/Media/public/assets/build")
    assert info["managed"] is True and info["changed"] is True
    assert moved.count(apacheconf.DOCROOT_MARKER) == 1
    assert apacheconf.find_virtual_hosts(moved)[0].document_root == "D:/Media/public/assets/build"

    restored, did = apacheconf.restore_document_root(moved)
    assert did is True and restored == STOCK_VHOSTS
    assert apacheconf.restore_document_root(STOCK_VHOSTS) == (STOCK_VHOSTS, False)


def test_a_host_somebody_already_pointed_here_by_hand_is_left_alone() -> None:
    by_hand = STOCK_VHOSTS.replace('"${INSTALL_DIR}/www"\r\n  <Directory', '"C:/wamp64/media-server/public/assets/build"\r\n  <Directory')
    text, info = apacheconf.set_document_root(by_hand, r"c:\wamp64\media-server\public\assets\build")
    assert text == by_hand and info["changed"] is False and info["adopted"] is True


def test_without_a_host_on_port_80_nothing_is_guessed() -> None:
    with pytest.raises(apacheconf.ApacheConfError, match="porcie 80"):
        apacheconf.set_document_root(SECURE_HOST, "C:/x")
    # A commented-out host is not a host.
    commented = "\r\n".join("#" + line for line in STOCK_VHOSTS.split("\r\n"))
    with pytest.raises(apacheconf.ApacheConfError):
        apacheconf.set_document_root(commented, "C:/x")


def test_an_existing_https_host_is_switched_off_reversibly() -> None:
    text = STOCK_VHOSTS + SECURE_HOST
    off, names = apacheconf.comment_out_hosts(text, 443)
    assert names == ["old.example.org"]
    assert [host.ports for host in apacheconf.find_virtual_hosts(off)] == [(80,), (80,)]
    back, did = apacheconf.restore_commented_hosts(off)
    assert did is True and back == text
    assert apacheconf.comment_out_hosts(STOCK_VHOSTS, 443) == (STOCK_VHOSTS, [])


def test_modules_are_switched_on_by_uncommenting_their_own_line() -> None:
    text, report = apacheconf.enable_modules(
        HTTPD_CONF, ["alias_module", "headers_module", "proxy_module", "ssl_module", "proxy_http_module"]
    )
    assert report == {
        "enabled": ["headers_module", "proxy_module"],
        "already": ["alias_module", "ssl_module"],
        "missing": ["proxy_http_module"],
    }
    assert "\nLoadModule headers_module modules/mod_headers.so\n" in text
    assert "\n  LoadModule proxy_module modules/mod_proxy.so\n" in text
    # Nothing else moved: the commented duplicate and the other lines are as they were.
    assert text.count("#LoadModule ssl_module") == 1 and "#LoadModule php_module" in text
    assert len(text.splitlines()) == len(HTTPD_CONF.splitlines())


def test_a_listener_is_found_in_any_of_its_spellings() -> None:
    assert apacheconf.listens_on([HTTPD_CONF], 80) is True
    assert apacheconf.listens_on([HTTPD_CONF], 443) is False
    assert apacheconf.listens_on([HTTPD_CONF, "  Listen 443 https\n"], 443) is True
    assert apacheconf.listens_on(["Listen 203.0.113.10:443\n"], 443) is True
    assert apacheconf.listens_on(["#Listen 443\n"], 443) is False


def test_an_alias_file_says_whose_it_is() -> None:
    assert apacheconf.managed_root(WAMP_EXAMPLE.read_text(encoding="utf-8")) == ("C:/TryHackX/MediaServer", False)
    assert apacheconf.managed_root(_render(mode="local")) == ("C:/TryHackX/MediaServer", True)
    assert apacheconf.managed_root('Alias /adminer "c:/wamp64/apps/adminer/"') == (None, False)
