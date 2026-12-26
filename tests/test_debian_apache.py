"""Packages, modules, Apache sites and certificates of the Debian installer."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from debian_harness import INSTALLER, PROJECT_ROOT, VPS_TEMPLATES, Machine, _make_certificate, _openssl
from media_tools import rules_of
from test_apache_examples import BROAD_OPEN, NARROW_DENY, _internal_routes, closes

from installer.setup_helper import apacheconf, debian, vpsbundle
from installer.setup_helper import cli as helper_cli

APACHE_EXAMPLES = PROJECT_ROOT / "deploy" / "apache"
NEXT_EXAMPLE = (APACHE_EXAMPLES / "media-next.conf.example").read_text(encoding="utf-8")
TRANSFER_EXAMPLE = (APACHE_EXAMPLES / "media-transfer.conf.example").read_text(encoding="utf-8")

# -- packages and modules ---------------------------------------------------------------------


def test_packages_are_what_the_code_needs_and_what_the_shape_adds() -> None:
    base = set(debian.BASE_PACKAGES)
    assert {"python3-venv", "libapache2-mod-php", "php-cli", "php-mysql", "php-mbstring", "php-curl", "php-xml",
            "mariadb-server", "ffmpeg", "curl", "openssl"} <= base
    assert set(debian.packages("local")) == base, "tylko ten komputer: żadnej zapory, żadnego certbota"
    assert set(debian.packages("lan")) - base == {"ufw"}
    assert set(debian.packages("lan", manage_firewall=False)) == base
    assert set(debian.packages("direct", certificate="letsencrypt", fail2ban=True)) - base == {"certbot", "ufw", "fail2ban"}
    assert "certbot" not in debian.packages("direct", certificate="selfsigned")
    assert set(debian.packages("vps", fail2ban=True)) - base == {"ufw", "openssh-client"}, "za VPS-em ban w domu banowałby wszystkich"
    assert {"nodejs", "npm"} <= set(debian.packages("local", build_frontend=True))
    # Node is never installed "just in case": an end user's package carries the built frontend.
    assert not {"nodejs", "npm"} & set(debian.packages("direct", certificate="letsencrypt"))


def test_the_php_extensions_named_to_the_user_are_the_ones_the_bridge_uses() -> None:
    php = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in (PROJECT_ROOT / "integrations" / "php").rglob("*.php"))
    used = {
        "pdo_mysql": "new PDO" in php, "mbstring": "mb_strlen(" in php, "curl": "curl_init(" in php,
        "xmlreader": "XMLReader::" in php, "openssl": "openssl_encrypt(" in php,
    }
    assert all(used.values()), used
    assert set(debian.PHP_EXTENSIONS) == set(used)
    checked = (INSTALLER / "debian" / "lib" / "steps-system.sh").read_text(encoding="utf-8")
    assert '["pdo_mysql","mbstring","curl","xmlreader","openssl"]' in checked


def test_apache_modules_follow_the_shape() -> None:
    assert "ssl" not in debian.apache_modules("lan") and "ssl" not in debian.apache_modules("local")
    for mode in ("direct", "vps"):
        assert {"proxy", "proxy_http", "headers", "ssl", "alias", "env"} <= set(debian.apache_modules(mode))
    with pytest.raises(apacheconf.ApacheConfError, match="Nieznany tryb"):
        debian.apache_modules("everyone")


# -- Apache sites -----------------------------------------------------------------------------

CERTS = {"certificate_file": debian.ORIGIN_CERT, "certificate_key_file": debian.ORIGIN_KEY}
SHAPES: list[dict] = [
    {"mode": "local"},
    {"mode": "lan"},
    {"mode": "direct", "host_name": "media.example.org", **CERTS},
    {"mode": "vps", "host_name": "media.example.org", "vps_addresses": ("203.0.113.10", "2001:db8::10"), **CERTS},
    {"mode": "vps", "host_name": "media.example.org", "vps_addresses": ("203.0.113.10",), "allow_lan": True, **CERTS},
]


def _sites(**options: object) -> dict[str, str]:
    return debian.render_sites(NEXT_EXAMPLE, TRANSFER_EXAMPLE, debian.SiteConf(**options))  # type: ignore[arg-type]


def _application(sites: dict[str, str]) -> str:
    """The one file of a shape that serves the application."""
    carrying = [text for text in sites.values() if "media-next-api" in text]
    assert len(carrying) == 1
    return carrying[0]


@pytest.mark.parametrize("options", SHAPES, ids=lambda o: o["mode"] + ("+lan" if o.get("allow_lan") else ""))
def test_every_generated_site_keeps_the_examples_guarantees(options: dict) -> None:
    sites = _sites(service_port=8766, generated="2026-11-12 23:00", **options)
    for name, text in sites.items():
        assert text.splitlines()[0] == debian.MARKER_LINE, name
        assert text.endswith("</VirtualHost>\n") and "\r" not in text
        assert text.count("<VirtualHost ") == text.count("</VirtualHost>") == 1
    text = _application(sites)
    lines = text.splitlines()
    directives = rules_of(text)
    assert directives.count(f'Define TRYHACKX_MEDIA_ROOT "{debian.CURRENT}"') == 1
    assert directives.count(f'Define TRYHACKX_BRIDGE_CONFIG "{debian.CONFIG}"') == 1
    assert 'DocumentRoot "${TRYHACKX_MEDIA_ROOT}/public/assets/build"' in directives
    # The service port is the configured one in both proxy lines, and nowhere the default.
    assert text.count("http://127.0.0.1:8766/") == 2 and ":8765" not in text
    assert any("timeout=3600" in line and "nocanon" in line for line in directives if line.startswith("ProxyPass "))
    # The order that decides whether the internal routes are closed (tests/test_apache_examples.py).
    deny = next(i for i, line in enumerate(lines) if NARROW_DENY.search(line))
    opened = next(i for i, line in enumerate(lines) if BROAD_OPEN.search(line))
    assert deny > opened
    for route in ["health", *_internal_routes()]:
        assert closes(lines[deny], route)
    assert 'Header always set Cache-Control "no-store" "expr=-z %{resp:Cache-Control}"' in directives
    # Every directive of both examples is in the generated host — only the access rules differ.
    for example in (NEXT_EXAMPLE, TRANSFER_EXAMPLE):
        for directive in rules_of(example):
            if directive.startswith("Require ") or "127.0.0.1:8765" in directive:
                continue
            assert directive in directives, directive
    assert "${APACHE_LOG_DIR}/tryhackx-media-error.log" in text, "fail2ban czyta właśnie ten plik"


def test_localhost_only_opens_nothing_to_anybody_else() -> None:
    sites = _sites(mode="local")
    assert list(sites) == [debian.HTTP_SITE]
    directives = rules_of(sites[debian.HTTP_SITE])
    assert "<VirtualHost *:80>" in directives and "Require all granted" not in directives
    assert directives.count("Require local") == 3 and not any(line.startswith(("Require ip", "SSL")) for line in directives)
    assert 'SetEnv TRYHACKX_BRIDGE_ALLOW_HTTP_LOCAL "1"' in directives


def test_the_home_network_shape_admits_private_addresses_over_plain_http() -> None:
    directives = rules_of(_sites(mode="lan")[debian.HTTP_SITE])
    assert directives.count("Require ip " + " ".join(apacheconf.PRIVATE_RANGES)) == 3
    assert "Require all granted" not in directives and "SSLEngine on" not in directives
    assert 'SetEnv TRYHACKX_BRIDGE_ALLOW_HTTP_LOCAL "1"' in directives


def test_behind_a_vps_only_the_vps_is_admitted_and_the_public_name_appears_nowhere() -> None:
    sites = _sites(mode="vps", host_name="media.example.org", vps_addresses=("203.0.113.10", "2001:db8::10"), **CERTS)
    assert list(sites) == [debian.HTTPS_SITE], "dom nie potrzebuje portu 80 w ogóle"
    text = sites[debian.HTTPS_SITE]
    directives = rules_of(text)
    assert "Require all granted" not in directives
    assert directives.count("Require ip 203.0.113.10 2001:db8::10") == 3
    assert not any("192.168.0.0/16" in line for line in directives)
    assert f"ServerName {apacheconf.ORIGIN_SERVER_NAME}" in directives
    assert f'SSLCertificateFile "{debian.ORIGIN_CERT}"' in directives and f'SSLCertificateKeyFile "{debian.ORIGIN_KEY}"' in directives
    # A scanner that reaches the home address must not learn whose server it is.
    assert "media.example.org" not in text
    assert not any("Strict-Transport-Security" in line for line in directives), "HSTS należy do VPS-a"
    assert "TRYHACKX_BRIDGE_ALLOW_HTTP_LOCAL" not in text

    with_lan = rules_of(_sites(mode="vps", vps_addresses=("203.0.113.10",), allow_lan=True, **CERTS)[debian.HTTPS_SITE])
    assert with_lan.count("Require ip " + " ".join(apacheconf.PRIVATE_RANGES)) == 3


def test_a_standalone_server_redirects_plain_http_answers_the_challenge_and_sends_hsts() -> None:
    sites = _sites(mode="direct", host_name="Media.Example.ORG.", certificate_file="/etc/letsencrypt/live/media.example.org/fullchain.pem",
                   certificate_key_file="/etc/letsencrypt/live/media.example.org/privkey.pem")
    assert sorted(sites) == [debian.HTTP_SITE, debian.HTTPS_SITE]
    http, https = rules_of(sites[debian.HTTP_SITE]), rules_of(sites[debian.HTTPS_SITE])
    assert "ServerName media.example.org" in http and "ServerName media.example.org" in https
    assert https.count("Require all granted") == 3
    assert 'Header always set Strict-Transport-Security "max-age=31536000"' in https
    # Port 80 carries no application: the bridge refuses a sign-in over plain HTTP.
    assert not any(line.startswith(("ProxyPass", "DocumentRoot", "Define")) for line in http)
    assert "media-next-api" not in sites[debian.HTTP_SITE]
    # The challenge must stay reachable, or the certificate cannot be renewed.
    assert http == rules_of(_vps_files()[f"{vpsbundle.SITE_NAME}.conf"])


def _vps_files() -> dict[str, str]:
    values = vpsbundle.build_values(
        host_name="media.example.org", home_address="203.0.113.77", vps_addresses=["203.0.113.10"], lan_address="", bundle_dir="/x",
        certificate_pem=f"-----BEGIN CERTIFICATE-----\n{'QUJD' * 16}\n-----END CERTIFICATE-----\n", certificate_not_after="", generated="x")
    return {name: vpsbundle.render((VPS_TEMPLATES / template).read_text(encoding="utf-8"), values, template)
            for template, name in vpsbundle.FILES if template.endswith(".conf.tmpl")}


def test_an_address_that_is_a_key_is_served_and_written_down_nowhere() -> None:
    """At home, on the VPS and in the example: whoever reads a log of any of them must not be able to open what others opened."""
    hosts = [text for options in SHAPES for text in _sites(**options).values()]
    hosts += _vps_files().values()
    hosts.append((PROJECT_ROOT / "deploy" / "apache" / "media-vhost.conf.example").read_text(encoding="utf-8"))
    for text in hosts:
        logging = [line for line in rules_of(text) if "CustomLog" in line]
        assert len(logging) == 1 and logging[0].endswith(f"combined {apacheconf.LOG_CONDITION}")
        assert set(apacheconf.UNLOGGED) <= set(rules_of(text))
    ticket, key = (re.compile(rule.split("/", 1)[1].rsplit("/", 1)[0]) if "Expr" in rule else re.compile(rule.split('"')[1]) for rule in apacheconf.UNLOGGED)
    assert ticket.search("/media-transfer/v1/files/v1.abc") and not ticket.search("/media-next-api")
    assert key.search("token=abc") and key.search("action=guest&token=abc") and not key.search("action=library&mytoken=abc")
    assert "setenvif" in debian.apache_modules("local")


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"mode": "vps", **CERTS}, "adresu VPS"),
        ({"mode": "vps", "vps_addresses": ("vps.example.org",), **CERTS}, "nie jest adresem IP"),
        ({"mode": "direct", "host_name": "media", **CERTS}, "nazwą hosta"),
        ({"mode": "direct", "host_name": "media.example.org"}, "certyfikatu"),
        ({"mode": "direct", "host_name": "media.example.org", "certificate_file": 'a"b', "certificate_key_file": "/k"}, "Ścieżki nie da się"),
        ({"mode": "local", "service_port": 70000}, "Port usługi"),
        ({"mode": "everyone"}, "Nieznany tryb"),
    ],
)
def test_a_site_that_cannot_be_right_is_not_generated(options: dict, message: str) -> None:
    with pytest.raises(apacheconf.ApacheConfError, match=message):
        _sites(**options)


def test_a_changed_example_is_noticed_rather_than_half_translated() -> None:
    conf = debian.SiteConf(mode="direct", host_name="media.example.org", **CERTS)
    extra = NEXT_EXAMPLE + '\n<Location "/new-route">\n    Require all granted\n</Location>\n'
    with pytest.raises(apacheconf.ApacheConfError, match="oczekiwano 2"):
        debian.render_sites(extra, TRANSFER_EXAMPLE, conf)
    with pytest.raises(apacheconf.ApacheConfError, match="otwartą regułę"):
        debian.render_sites(NEXT_EXAMPLE, TRANSFER_EXAMPLE.replace("    Require local\n", "    Require all granted\n"), conf)
    with pytest.raises(apacheconf.ApacheConfError, match="trasy transferu"):
        debian.render_sites(NEXT_EXAMPLE, TRANSFER_EXAMPLE.replace("127.0.0.1:8765", "localhost:8765"), conf)
    reordered = TRANSFER_EXAMPLE.replace("<Location /media-transfer/>", "<Location /media-transfer-moved/>")
    with pytest.raises(apacheconf.ApacheConfError, match="zamykający"):
        debian.render_sites(NEXT_EXAMPLE, reordered, conf)
    with pytest.raises(apacheconf.ApacheConfError, match="aliasu mostu"):
        debian.render_sites(NEXT_EXAMPLE.replace('Alias "/media-next-api"', 'Alias "/api"'), TRANSFER_EXAMPLE, conf)


def test_the_sites_reach_the_disk_through_the_helper_with_unix_line_ends(tmp_path: Path) -> None:
    answer = helper_cli.run("debian-sites", {
        "examples_dir": str(APACHE_EXAMPLES), "output_dir": str(tmp_path / "sites"),
        "conf": {"mode": "direct", "host_name": "media.example.org", "service_port": "8766",
                 "certificate_file": debian.SELF_CERT, "certificate_key_file": debian.SELF_KEY, "allow_lan": "0"},
    })
    assert answer["ok"] and answer["sites"] == [debian.HTTP_SITE, debian.HTTPS_SITE]
    assert answer["access"] == ["Require all granted"]
    for name in answer["sites"]:
        data = (tmp_path / "sites" / f"{name}.conf").read_bytes()
        assert data.startswith(debian.MARKER_LINE.encode()) and b"\r" not in data
    refused = helper_cli.run("debian-sites", {"examples_dir": str(APACHE_EXAMPLES), "conf": {"mode": "vps"}})
    assert refused["ok"] is False and "adresu VPS" in refused["error"]


# -- the certificate ----------------------------------------------------------------------------


def test_the_certificate_request_describes_a_server_never_an_authority() -> None:
    origin = debian.certificate_config("origin")
    lines = origin.splitlines()
    for expected in ("CN = origin", "basicConstraints = critical, CA:FALSE",
                     "extendedKeyUsage = serverAuth", "subjectKeyIdentifier = hash", "authorityKeyIdentifier = keyid:always"):
        assert expected in lines, expected
    # An old OpenSSL does not trust a self-issued certificate whose keyUsage lacks keyCertSign.
    assert not [line for line in lines if line.startswith("keyUsage")]
    assert "subjectAltName" not in origin, "certyfikat domu nie nazywa nikogo"
    assert "prompt = no" in lines and "CA:TRUE" not in origin
    # The key identifier has to be computed before the authority identifier can copy it.
    assert lines.index("subjectKeyIdentifier = hash") < lines.index("authorityKeyIdentifier = keyid:always")
    public = debian.certificate_config("media.example.org", "Media.Example.org")
    assert "CN = media.example.org" in public and "subjectAltName = DNS:media.example.org" in public
    with pytest.raises(apacheconf.ApacheConfError):
        debian.certificate_config("origin\nCN = evil")


def test_openssl_makes_a_server_certificate_from_that_request_and_two_can_be_trusted_at_once(tmp_path: Path) -> None:
    """During a rotation the VPS trusts two certificates called ``CN=origin``: with an authority key identifier both verify in either order."""
    machine = Machine(tmp_path)
    first = _make_certificate(machine, "first", debian.certificate_config("origin"))
    second = _make_certificate(machine, "second", debian.certificate_config("origin"))
    printed = _openssl(machine, "x509", "-in", first.as_posix(), "-noout", "-text").stdout
    assert "CA:FALSE" in printed and "CA:TRUE" not in printed
    assert "X509v3 Key Usage" not in printed and "Certificate Sign" not in printed
    assert "TLS Web Server Authentication" in printed
    assert "Authority Key Identifier" in printed and "Subject: CN=origin" in printed.replace(" = ", "=")
    assert "prime256v1" in printed or "P-256" in printed

    # A pinned self-signed server certificate is its own trust anchor — and nobody else's.
    assert _openssl(machine, "verify", "-CAfile", first.as_posix(), first.as_posix()).returncode == 0
    assert _openssl(machine, "verify", "-CAfile", first.as_posix(), second.as_posix()).returncode != 0
    for order in ((first, second), (second, first)):
        both = tmp_path / "both.crt"
        both.write_text("".join(path.read_text(encoding="ascii") for path in order), encoding="ascii", newline="\n")
        for certificate in order:
            checked = _openssl(machine, "verify", "-CAfile", both.as_posix(), certificate.as_posix())
            assert checked.returncode == 0, checked.stderr
    # The fingerprint the guide prints is the one OpenSSL prints.
    shown = _openssl(machine, "x509", "-in", first.as_posix(), "-noout", "-fingerprint", "-sha256").stdout.strip()
    assert shown.split("=", 1)[1].upper() == vpsbundle.certificate_fingerprint(first.read_text(encoding="ascii"))
