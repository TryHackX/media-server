"""The Apache sites, made from the project's own examples, and the request of a self-signed certificate."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from ..apacheconf import LOG_CONDITION, ORIGIN_SERVER_NAME, UNLOGGED, ApacheConfError, access_lines, normalise_host_name
from ..texts import say
from ..vpsbundle import SITE_NAME
from .layout import ACME_WEBROOT, CONFIG, CURRENT, HTTP_SITE, HTTPS_SITE, MARKER_LINE, _need_mode


@dataclass(frozen=True)
class SiteConf:
    """Everything the generated sites depend on."""

    mode: str
    host_name: str | None = None
    vps_addresses: tuple[str, ...] = ()
    allow_lan: bool = False
    service_port: int = 8765
    certificate_file: str | None = None
    certificate_key_file: str | None = None
    generated: str = ""
    media_root: str = CURRENT
    bridge_config: str = CONFIG


_DESCRIBED = {
    "local": "Tylko ten komputer (localhost, HTTP)",
    "lan": "Sieć domowa, HTTP bez szyfrowania",
    "direct": "Własna domena, HTTPS",
    "vps": "Przez VPS, HTTPS tylko dla adresów VPS",
}


def _path(value: str) -> str:
    if not value.startswith("/") or any(ch in value for ch in '"\n\r') or "${" in value:
        raise ApacheConfError(say("Ścieżki nie da się zapisać w konfiguracji Apache: {value!r}", value=value))
    return value


def _directive_lines(example: str) -> list[str]:
    """An example without its commentary: directives only, blank lines kept single."""
    lines: list[str] = []
    for raw in example.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if line.lstrip().startswith("#"):
            continue
        if not line.strip():
            if lines and lines[-1] != "":
                lines.append("")
            continue
        lines.append(line)
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def _with_access(lines: Sequence[str], marker: str, access: Sequence[str], expected: int, what: str) -> list[str]:
    """Replace every ``marker`` rule (there must be exactly ``expected``) with the rules of the shape."""
    result: list[str] = []
    found = 0
    for line in lines:
        if line.strip() == marker:
            found += 1
            indent = line[: len(line) - len(line.lstrip())]
            result.extend(indent + entry for entry in access)
        else:
            result.append(line)
    if found != expected:
        raise ApacheConfError(say("Przykład {what} ma {found} reguł „{marker}”, oczekiwano {expected}", what=what, found=found, marker=marker, expected=expected))
    return result


def application_lines(next_example: str, transfer_example: str, conf: SiteConf) -> list[str]:
    """The body of the host that serves the application: both examples, with this shape's access rules."""
    if not 1 <= conf.service_port <= 65535:
        raise ApacheConfError(say("Port usługi musi mieścić się w zakresie 1..65535"))
    access = access_lines(conf.mode, conf.vps_addresses, conf.allow_lan)

    # Two places open the application in the first example: the interface and the bridge script.
    bridge = _with_access(_directive_lines(next_example), "Require all granted", access, 2, "media-next.conf")
    if not any(line.startswith('Alias "/media-next-api" ') for line in bridge):
        raise ApacheConfError(say("Przykład media-next.conf nie zawiera aliasu mostu (/media-next-api)"))
    if not any(line.startswith("SetEnv TRYHACKX_BRIDGE_CONFIG ") for line in bridge):
        raise ApacheConfError(say("Przykład media-next.conf nie przekazuje mostowi ścieżki konfiguracji"))

    # The transfer example ships closed, with one live rule.
    transfer = _directive_lines(transfer_example)
    if any(line.strip() == "Require all granted" for line in transfer):
        raise ApacheConfError(say("Przykład media-transfer.conf ma już otwartą regułę — instalator nie wie, którą zamknąć"))
    transfer = _with_access(transfer, "Require local", access, 1, "media-transfer.conf")
    upstream = "http://127.0.0.1:8765/"
    text = "\n".join(transfer)
    if text.count(upstream) != 2:
        raise ApacheConfError(say("Przykład media-transfer.conf nie ma dwóch linii trasy transferu na porcie 8765"))
    transfer = text.replace(upstream, f"http://127.0.0.1:{conf.service_port}/").split("\n")
    opened = next((i for i, line in enumerate(transfer) if line.startswith("<Location /media-transfer/>")), None)
    closed = next((i for i, line in enumerate(transfer) if line.startswith('<LocationMatch "^/media-transfer/(health|')), None)
    if opened is None or closed is None or closed < opened:
        # A later Require replaces an earlier one, so the block that closes health and the job routes must come last.
        raise ApacheConfError(say("Przykład media-transfer.conf: blok zamykający trasy wewnętrzne musi stać po otwierającym"))
    return [*bridge, "", *transfer]


def _header(conf: SiteConf, what: str) -> list[str]:
    lines = [
        MARKER_LINE,
        f"# TryHackX Media Server — {what}.",
        "# Plik wygenerowany przez instalator (zainstaluj-debian.sh). Nie edytuj go ręcznie:",
        "# każda zmiana sposobu dostępu zapisuje go od nowa (sudo bash zainstaluj-debian.sh --zmien dostep).",
        f"# Tryb dostępu: {_DESCRIBED[conf.mode]}. Opis: docs/INSTALL-DEBIAN.md.",
    ]
    if conf.generated:
        lines.append(f"# Wygenerowano: {conf.generated}")
    return lines


def _logs() -> list[str]:
    return [
        f"    ErrorLog ${{APACHE_LOG_DIR}}/{SITE_NAME}-error.log",
        *(f"    {line}" for line in UNLOGGED),
        f"    CustomLog ${{APACHE_LOG_DIR}}/{SITE_NAME}-access.log combined {LOG_CONDITION}",
    ]


def _defines(conf: SiteConf) -> list[str]:
    return [
        "# Jedyne miejsce ze ścieżkami w tym pliku. `current` jest dowiązaniem przełączanym przez",
        "# scripts/release-debian.sh, więc aktualizacja aplikacji nie dotyka Apache.",
        f'Define TRYHACKX_MEDIA_ROOT "{_path(conf.media_root)}"',
        f'Define TRYHACKX_BRIDGE_CONFIG "{_path(conf.bridge_config)}"',
    ]


def _indented(lines: Sequence[str]) -> list[str]:
    return [("    " + line) if line else "" for line in lines]


def render_sites(next_example: str, transfer_example: str, conf: SiteConf) -> dict[str, str]:
    """The Apache sites of one installation: ``{site name: text}`` — one or two files, by shape."""
    _need_mode(conf.mode)
    body = _indented(application_lines(next_example, transfer_example, conf))
    document_root = '    DocumentRoot "${TRYHACKX_MEDIA_ROOT}/public/assets/build"'
    sites: dict[str, str] = {}

    if conf.mode in {"local", "lan"}:
        lines = [
            *_header(conf, "aplikacja na porcie 80"),
            "",
            *_defines(conf),
            "",
            "<VirtualHost *:80>",
            "    ServerName localhost",
            document_root,
            "",
            "    # Zwykłe HTTP z tego komputera jest dozwolone zawsze; z sieci domowej tylko",
            "    # przy `[session] require_https = false` w prywatnej konfiguracji.",
            '    SetEnv TRYHACKX_BRIDGE_ALLOW_HTTP_LOCAL "1"',
            "",
            *body,
            "",
            *_logs(),
            "</VirtualHost>",
        ]
        sites[HTTP_SITE] = "\n".join(lines) + "\n"
        return sites

    if not conf.certificate_file or not conf.certificate_key_file:
        raise ApacheConfError(say("Tryb z HTTPS wymaga pliku certyfikatu i pliku klucza"))
    certificate = _path(conf.certificate_file)
    key = _path(conf.certificate_key_file)
    tls = [
        "    SSLEngine on",
        "    SSLProtocol all -SSLv3 -TLSv1 -TLSv1.1",
        f'    SSLCertificateFile "{certificate}"',
        f'    SSLCertificateKeyFile "{key}"',
    ]

    if conf.mode == "direct":
        host = normalise_host_name(conf.host_name or "")
        challenge = f"{ACME_WEBROOT}/.well-known/acme-challenge/"
        http = [
            *_header(conf, "port 80: wyzwanie Let's Encrypt i przekierowanie na HTTPS"),
            "",
            "# Aplikacji tu nie ma celowo: most odrzuca logowanie po zwykłym HTTP, więc podana",
            "# na porcie 80 wyglądałaby na działającą i odbijała każde kliknięcie.",
            "<VirtualHost *:80>",
            f"    ServerName {host}",
            "",
            "    # Odnowienie certyfikatu (certbot --webroot) musi dojść po HTTP — wszystko inne idzie na HTTPS.",
            f"    Alias /.well-known/acme-challenge/ {challenge}",
            f"    <Directory {challenge}>",
            "        Options None",
            "        AllowOverride None",
            "        Require all granted",
            "    </Directory>",
            "",
            f'    RedirectMatch permanent "^/(?!\\.well-known/acme-challenge/)(.*)$" "https://{host}/$1"',
            "",
            *_logs(),
            "</VirtualHost>",
        ]
        https = [
            *_header(conf, "port 443: aplikacja"),
            "",
            *_defines(conf),
            "",
            "<VirtualHost *:443>",
            f"    ServerName {host}",
            document_root,
            "",
            *tls,
            "",
            "    # HSTS należy do hosta kończącego TLS.",
            '    Header always set Strict-Transport-Security "max-age=31536000"',
            "",
            *body,
            "",
            *_logs(),
            "</VirtualHost>",
        ]
        sites[HTTP_SITE] = "\n".join(http) + "\n"
        sites[HTTPS_SITE] = "\n".join(https) + "\n"
        return sites

    # Behind the VPS. The public name appears nowhere in this file on purpose.
    https = [
        *_header(conf, "port 443: aplikacja, osiągalna wyłącznie dla VPS"),
        "",
        *_defines(conf),
        "",
        "# Jedyny gość tego hosta to VPS: sprawdza ten certyfikat co do bajtu (plik origin.crt",
        "# w paczce dla VPS), a zapora wpuszcza na port 443 tylko jego adres. Nazwa i certyfikat",
        "# celowo NIE zawierają publicznej domeny — kto trafi na ten adres skanerem, nie dowie się,",
        "# czyj to serwer. HSTS i Let's Encrypt są po stronie VPS.",
        "<VirtualHost *:443>",
        f"    ServerName {ORIGIN_SERVER_NAME}",
        document_root,
        "",
        *tls,
        "",
        *body,
        "",
        *_logs(),
        "</VirtualHost>",
    ]
    sites[HTTPS_SITE] = "\n".join(https) + "\n"
    return sites


def certificate_config(common_name: str, alt_name: str | None = None) -> str:
    """The OpenSSL request file for a self-signed certificate of this installer.

    CA:FALSE, because Firefox refuses an authority's certificate presented by a server. The authority key identifier lets
    OpenSSL tell two ``CN=origin`` apart while a VPS trusts the old and the new one.
    """
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,64}", common_name):
        raise ApacheConfError(say("Nazwy „{common_name}” nie da się wpisać do certyfikatu", common_name=common_name))
    lines = [
        "[req]",
        "distinguished_name = dn",
        "prompt = no",
        "x509_extensions = server",
        "[dn]",
        f"CN = {common_name}",
        "[server]",
        "basicConstraints = critical, CA:FALSE",
        # No keyUsage: OpenSSL before 1.1.1h does not trust a self-issued certificate whose keyUsage lacks keyCertSign.
        "extendedKeyUsage = serverAuth",
        "subjectKeyIdentifier = hash",
        "authorityKeyIdentifier = keyid:always",
    ]
    if alt_name:
        lines.append(f"subjectAltName = DNS:{normalise_host_name(alt_name)}")
    return "\n".join(lines) + "\n"
