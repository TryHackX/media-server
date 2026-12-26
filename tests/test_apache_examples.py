"""Reguły dostępu w przykładach Apache.

Późniejsze ``Require`` zastępuje wcześniejsze, więc blok zamykający stan usługi i zlecenia zadań musi stać po otwierającym.
Pomyłki nie zgłasza nic: ``configtest`` mówi „Syntax OK”, a zwykłe trasy działają tak samo.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APACHE = PROJECT_ROOT / "deploy" / "apache"

# Pliki, które wystawiają trasę transferu.
TRANSFER_CONFIGS = [
    APACHE / "media-transfer.conf.example",
    APACHE / "media-next-stage-wamp.conf.example",
]

# Blok zamykający: zdrowie i trasy zlecające zadania.
NARROW_DENY = re.compile(r'<LocationMatch\s+"\^/media-transfer/\(health\|')
# Blok otwierający trasy transferu — w dwóch wariantach zapisu, jakie tu są.
BROAD_OPEN = re.compile(r'<Location(?:Match)?\s+"?/?\^?/?media-transfer(?:\(\?:/\|\$\)|/)"?>')


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("config", TRANSFER_CONFIGS, ids=lambda p: p.name)
def test_both_blocks_are_present(config: Path) -> None:
    lines = _lines(config)
    assert any(NARROW_DENY.search(line) for line in lines), (
        f"{config.name}: brak bloku zamykającego zdrowie i zlecanie zadań"
    )
    assert any(BROAD_OPEN.search(line) for line in lines), (
        f"{config.name}: brak bloku otwierającego trasy transferu"
    )


@pytest.mark.parametrize("config", TRANSFER_CONFIGS, ids=lambda p: p.name)
def test_the_closing_block_comes_after_the_opening_one(config: Path) -> None:
    lines = _lines(config)
    deny = next(i for i, line in enumerate(lines) if NARROW_DENY.search(line))
    broad = next(i for i, line in enumerate(lines) if BROAD_OPEN.search(line))
    assert deny > broad, (
        f"{config.name}: blok zamykający stoi w linii {deny + 1}, a otwierający w {broad + 1}. "
        "Późniejsze `Require` zastępuje wcześniejsze, więc w tej kolejności zdrowie usługi "
        "i zlecanie zadań są osiągalne z zewnątrz. Przenieś blok zamykający niżej."
    )


def _internal_routes() -> list[str]:
    """Trasy usługi, które wymagają klucza wewnętrznego, czytane z kodu."""
    source = (PROJECT_ROOT / "src" / "media_server" / "app.py").read_text(encoding="utf-8")
    routes = []
    for match in re.finditer(r'@app\.post\("/(v1/[a-z0-9-]+)"\)', source):
        body = source[match.end(): match.end() + 600]
        if "_internal_key_matches(" in body.split("@app.", 1)[0]:
            routes.append(match.group(1))
    return routes


def test_the_internal_routes_are_found_at_all() -> None:
    # The test below must not turn into a loop over nothing.
    assert {"v1/catalog-scan", "v1/title-worker"} <= set(_internal_routes())


@pytest.mark.parametrize("config", TRANSFER_CONFIGS, ids=lambda p: p.name)
def test_the_closing_block_covers_every_internal_route(config: Path) -> None:
    """Każda trasa z kluczem wewnętrznym ma być zamknięta w Apache — plus zdrowie."""
    deny = next(line for line in _lines(config) if NARROW_DENY.search(line))
    for route in ["health", *_internal_routes()]:
        assert route in deny, f"{config.name}: trasa {route} nie jest zamknięta regułą w Apache"


BRIDGE_CONFIGS = [
    APACHE / "media-next.conf.example",
    APACHE / "media-next-stage-wamp.conf.example",
]


@pytest.mark.parametrize("config", BRIDGE_CONFIGS, ids=lambda p: p.name)
def test_the_bridge_names_its_own_caching(config: Path) -> None:
    """A second Cache-Control beside the bridge's own would keep a browser from caching any cover.

    The condition is right with the PHP module and with FastCGI alike; ``setifempty`` is not.
    """
    text = config.read_text(encoding="utf-8")
    block = re.search(r'<Location(?:Match)?\s+"\^?/media-next-api\$?">(.*?)</Location(?:Match)?>', text, re.S)
    assert block is not None, f"{config.name}: brak bloku mostu"
    directives = [line.strip() for line in block.group(1).splitlines() if line.strip() and not line.strip().startswith("#")]
    cache = [line for line in directives if "Cache-Control" in line]
    assert cache == ['Header always set Cache-Control "no-store" "expr=-z %{resp:Cache-Control}"'], (
        f"{config.name}: {cache}"
    )


def _directives(path: Path) -> list[tuple[str, str]]:
    """Every directive of a file with the innermost section it stands in ("" for none)."""
    sections: list[str] = []
    found = []
    for line in (raw.strip() for raw in _lines(path)):
        if line.startswith("</"):
            sections.pop()
        elif line.startswith("<"):
            sections.append(line.strip("<>"))
        elif line and not line.startswith("#"):
            found.append((sections[-1] if sections else "", line))
    return found


@pytest.mark.parametrize("config", TRANSFER_CONFIGS, ids=lambda p: p.name)
def test_nothing_a_visitor_claims_about_himself_reaches_the_service(config: Path) -> None:
    """With the word "early" Apache does not run the rule inside a <Location>."""
    rules = [directive for section, directive in _directives(config) if section.startswith("Location") and "media-transfer" in section]
    assert {"RequestHeader unset Proxy", "ProxyAddHeaders Off", 'RequestHeader set X-Forwarded-For "expr=%{REMOTE_ADDR}"'} <= set(rules)
    assert not [rule for rule in rules if rule.split()[-1] == "early"]


def test_the_limits_stand_where_apache_accepts_them() -> None:
    """Pasted into the host, as the guide said, the limits of processes were a syntax error on Debian and ignored on Windows."""
    server_wide = {"ServerTokens", "ServerLimit", "StartServers", "ThreadsPerChild", "MaxRequestWorkers", "MaxConnectionsPerChild",
                   "MinSpareServers", "MaxSpareServers", "LimitRequestLine", "LimitRequestFields", "LimitRequestFieldSize"}
    host = {directive.split()[0] for _, directive in _directives(APACHE / "media-hardening-vhost.conf.example")}
    everywhere = {directive.split()[0] for _, directive in _directives(APACHE / "media-hardening.conf.example")}
    assert host == {"RequestReadTimeout", "KeepAlive", "KeepAliveTimeout", "MaxKeepAliveRequests", "LimitRequestBody"}
    assert server_wide <= everywhere and not host & everywhere


def test_the_question_of_lets_encrypt_is_answered_and_the_rest_goes_to_https() -> None:
    """Without it the certificate of a server set up by hand is never renewed."""
    rules = _directives(APACHE / "media-vhost.conf.example")
    [redirect] = [directive for _, directive in rules if directive.startswith("RedirectMatch")]
    pattern = re.compile(redirect.split('"')[1])
    assert pattern.match("/") and pattern.match("/music/") and not pattern.match("/.well-known/acme-challenge/x")
    assert any(directive.startswith("Alias /.well-known/acme-challenge/ /var/www/html/") for _, directive in rules)


@pytest.mark.parametrize("config", BRIDGE_CONFIGS, ids=lambda p: p.name)
def test_a_file_that_keeps_its_name_is_asked_about(config: Path) -> None:
    """Icons were kept for a year with the scripts, whose names change with their content; theirs do not."""
    public = PROJECT_ROOT / "frontend" / "public"
    rules = [(re.compile(section.split('"')[1]), directive) for section, directive in _directives(config)
             if section.startswith("FilesMatch") and "Cache-Control" in directive]
    for file in public.glob("*.png"):
        assert [directive for pattern, directive in rules if pattern.search(file.name)][-1] == 'Header always set Cache-Control "no-cache"', file.name
    assert [directive for pattern, directive in rules if pattern.search("main-Ab12.js")][-1].endswith('immutable"')
