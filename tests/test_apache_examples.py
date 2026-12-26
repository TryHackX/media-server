"""Reguły dostępu w przykładach Apache.

Późniejsze ``Require`` zastępuje wcześniejsze, więc blok zamykający stan usługi i zlecenia zadań musi stać po otwierającym.
Pomyłki nie zgłasza nic: ``configtest`` mówi „Syntax OK”, a zwykłe trasy działają tak samo.
"""
from __future__ import annotations

import ast
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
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
    routes = []
    for module in (PROJECT_ROOT / "src" / "media_server").glob("*.py"):
        for function in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) and "job_payload" in {
                node.id for part in function.body for node in ast.walk(part) if isinstance(node, ast.Name)
            }:
                routes += [str(ast.literal_eval(call.args[0])).lstrip("/") for call in function.decorator_list if isinstance(call, ast.Call)]
    return routes


def closes(rule: str, route: str) -> bool:
    """Whether the closing block, as Apache reads it, stops a request for the route. An installed server keeps the block it was given, so a new route belongs under a name it closes already."""
    pattern = re.search(r'<LocationMatch\s+"([^"]+)">', rule)
    return pattern is not None and re.search(pattern.group(1), f"/media-transfer/{route}") is not None


def test_the_internal_routes_are_found_at_all() -> None:
    # The test below must not turn into a loop over nothing.
    assert sorted(_internal_routes()) == [
        "v1/catalog-scan", "v1/metadata-worker", "v1/stats", "v1/stats/backup", "v1/stats/health", "v1/subtitle-cache", "v1/title-worker",
    ]


@pytest.mark.parametrize("config", TRANSFER_CONFIGS, ids=lambda p: p.name)
def test_the_closing_block_covers_every_internal_route(config: Path) -> None:
    """Każda trasa z kluczem wewnętrznym ma być zamknięta w Apache — plus zdrowie."""
    deny = next(line for line in _lines(config) if NARROW_DENY.search(line))
    for route in ["health", *_internal_routes()]:
        assert closes(deny, route), f"{config.name}: trasa {route} nie jest zamknięta regułą w Apache"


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


def _httpd() -> Path | None:
    known = [os.environ.get("MEDIA_SERVER_TEST_HTTPD"), shutil.which("apache2"), shutil.which("httpd"), *sorted(map(str, Path("C:/wamp64/bin/apache").glob("*/bin/httpd.exe")))]
    return next((Path(path) for path in known if path and Path(path).is_file()), None)


@pytest.mark.parametrize("config", BRIDGE_CONFIGS, ids=lambda p: p.name)
def test_the_owners_packs_are_for_those_who_are_signed_in(config: Path, tmp_path: Path) -> None:
    """The rule as it stands in the example, asked by a real Apache on a port of its own."""
    httpd = _httpd()
    if httpd is None:
        pytest.skip("needs Apache")
    text = config.read_text(encoding="utf-8")
    block = re.search(r'<LocationMatch "\^/assets/.*?</LocationMatch>', text, re.S)
    assert block and "Define TRYHACKX_PACKS_KEY" in text[:block.start()]
    site, key = tmp_path / "site", tmp_path / "a folder" / "packs-key"
    for name in ("avs/preset.json", "vendor/port.js", "main.js"):
        file = site / "assets" / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("x", encoding="utf-8")
    key.parent.mkdir()
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    modules = Path("/usr/lib/apache2/modules") if os.name != "nt" else httpd.parents[1] / "modules"
    wanted = ["authz_core", "authz_host", "headers"] + ([] if os.name == "nt" else ["mpm_event"])
    conf = tmp_path / "httpd.conf"
    conf.write_text("\n".join([
        f'ServerRoot "{tmp_path.as_posix()}"', f"Listen 127.0.0.1:{port}", "ServerName localhost", 'PidFile "httpd.pid"', 'ErrorLog "error.log"',
        *(f'LoadModule {name}_module "{(modules / f"mod_{name}.so").as_posix()}"' for name in wanted),
        f'Define TRYHACKX_PACKS_KEY "{key.as_posix()}"', f'DocumentRoot "{site.as_posix()}"', f'<Directory "{site.as_posix()}">', "Require local",
        '<FilesMatch "\\.(js|json)$">', 'Header always set Cache-Control "public, max-age=31536000, immutable"', "</FilesMatch>", "</Directory>", block.group(),
    ]), encoding="utf-8")
    server = subprocess.Popen([str(httpd), "-X", "-f", conf.as_posix()], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    def ask(path: str, cookie: str = "") -> tuple[int, str | None]:
        request = urllib.request.Request(f"http://127.0.0.1:{port}/assets/{path}", headers={"Cookie": cookie} if cookie else {})
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return answer.status, answer.headers["Cache-Control"]
        except urllib.error.HTTPError as refused:
            return refused.code, refused.headers["Cache-Control"]

    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                before = ask("avs/preset.json")
                break
            except urllib.error.URLError:
                assert server.poll() is None and time.monotonic() < deadline, server.stderr.read().decode("utf-8", "replace") if server.poll() is not None else "Apache did not start"
                time.sleep(0.1)
        kept = "private, max-age=31536000, immutable"
        assert before == (200, kept), "nobody has signed in yet, so there is nothing to compare with"
        key.write_text("0123456789abcdef" * 2, encoding="ascii")
        for path in ("avs/preset.json", "vendor/port.js"):
            # A refusal that a browser kept for a year would outlast the sign-in.
            assert ask(path) == ask(path, "TRYHACKXPACKS=" + "f" * 32) == (403, "no-store")
            assert ask(path, "one=1; TRYHACKXPACKS=" + "0123456789abcdef" * 2 + "; two=2") == (200, kept)
        assert ask("main.js") == (200, "public, max-age=31536000, immutable")
    finally:
        server.kill()
        server.communicate(timeout=10)
