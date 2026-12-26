"""The helper of both installers as they call it, and what it says in two languages."""
from __future__ import annotations

import ast
import json
import re
import string
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from setup_harness import (
    CERTS,
    HAND_EDITED_TAIL,
    HTTPD_CONF,
    PROJECT_ROOT,
    SECURE_HOST,
    STOCK_VHOSTS,
    WAMP_EXAMPLE,
    _generated_config,
    _render,
)

from installer.setup_helper import apacheconf, texts, tomledit
from installer.setup_helper import cli as helper_cli
from scripts import install

# -- the language of the installer -------------------------------------------------------------

POLISH = re.compile("[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ„”]")
HELPER = [path for path in sorted((PROJECT_ROOT / "installer" / "setup_helper").rglob("*.py")) if path.name not in {"texts.py", "flat.py"}]


@pytest.mark.parametrize(("files", "function", "english"), [
    (HELPER, "say", texts.ENGLISH), ([PROJECT_ROOT / "scripts" / "install.py"], "_say", install.ENGLISH),
], ids=["helper", "install.py"])
def test_every_sentence_has_its_english_and_none_is_left_over(files: list[Path], function: str, english: dict[str, str]) -> None:
    said: set[str] = set()
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        translated: set[ast.AST] = set()
        for call in ast.walk(tree):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == function:
                said.add(ast.literal_eval(call.args[0]))
                translated.update(ast.walk(call))
        for statement in ast.walk(tree):
            if isinstance(statement, ast.Raise):
                loose = [part.value for part in ast.walk(statement) if isinstance(part, ast.Constant) and part not in translated]
                assert not [text for text in loose if isinstance(text, str) and POLISH.search(text)], (path.name, statement.lineno)
    assert said == set(english)
    for polish, text in english.items():
        places = [{name for _, name, _, _ in string.Formatter().parse(sentence) if name} for sentence in (polish, text)]
        assert places[0] == places[1] and not POLISH.search(text), text


def test_a_refusal_comes_in_the_language_of_the_installer(monkeypatch) -> None:
    asked = [("validate-access", {"host_name": "media"}), ("validate-access", {"vps_addresses": ["300.1.1.1"]}),
             ("validate-access", {"home_address": "127.0.0.1"}), ("no-such-command", {})]
    before, after = '[roots.films]\npath = "/srv/films"\n', '[roots.music]\npath = "/srv/music"\n'
    said: dict[str, list[str]] = {}
    for language in ("pl", "en"):
        monkeypatch.setenv("MEDIA_SERVER_LANGUAGE", language)
        said[language] = [helper_cli.run(command, request)["error"] for command, request in asked] + tomledit.describe_change(before, after)
    assert said["pl"][0].startswith("„media” nie jest") and said["pl"][-2:] == ["[roots.films] usunięte", "[roots.music] dodane: /srv/music"]
    assert said["en"][0].startswith('"media" is not') and said["en"][-2:] == ["[roots.films] removed", "[roots.music] added: /srv/music"]
    assert not set(said["pl"]) & set(said["en"]) and not POLISH.search(" ".join(said["en"]))


# -- the helper as the wizard calls it ---------------------------------------------------------


def test_requests_are_answered_not_crashed_on(tmp_path: Path) -> None:
    assert helper_cli.run("no-such-command", {}) == {"ok": False, "error": "Nieznane polecenie: no-such-command"}
    missing = helper_cli.run("config-summary", {})
    assert missing["ok"] is False and "config" in missing["error"]
    refused = helper_cli.run("validate-access", {"host_name": "media", "vps_addresses": []})
    assert refused["ok"] is False and "nazwą hosta" in refused["error"]
    fine = helper_cli.run("validate-access", {"host_name": "Media.Example.org", "vps_addresses": ["203.0.113.10"],
                                              "home_address": "198.51.100.7"})
    assert fine == {"ok": True, "host_name": "media.example.org", "vps_addresses": ["203.0.113.10"],
                    "home_target": "198.51.100.7", "home_kind": "ipv4", "home_reach": ""}


def test_the_access_settings_reach_the_private_file_with_a_private_backup(tmp_path: Path) -> None:
    config = tmp_path / "config.local.toml"
    config.write_text(_generated_config(tmp_path) + HAND_EDITED_TAIL, encoding="utf-8")
    request = {"config": str(config), "project_root": str(PROJECT_ROOT), "base_url": "https://media.example.org/",
               "proxy_trusted": "203.0.113.10 , 2001:db8::10", "require_https": True}

    preview = helper_cli.run("config-access", {**request, "dry_run": True})
    assert preview["ok"] and preview["changed"] and preview["backup"] is None
    assert "[roots" not in "".join(preview["changes"])

    done = helper_cli.run("config-access", request)
    assert done["ok"] and Path(done["backup"]).is_file()
    data = tomllib.loads(config.read_text(encoding="utf-8"))
    assert data["app"] == {"base_url": "https://media.example.org/"}
    assert data["proxy"] == {"trusted": "203.0.113.10, 2001:db8::10"}
    assert data["session"] == {"name": "MOJASESJA"} and data["mail"]["host"] == "smtp.example.org"
    assert "secret" not in json.dumps(done)

    # Back to a home network without TLS: the two public values go, the exception comes.
    lan = helper_cli.run("config-access", {**request, "base_url": None, "proxy_trusted": None, "require_https": False})
    data = tomllib.loads(config.read_text(encoding="utf-8"))
    assert lan["ok"] and "app" not in data and "proxy" not in data
    assert data["session"] == {"name": "MOJASESJA", "require_https": False}

    bad = helper_cli.run("config-access", {**request, "proxy_trusted": "vps.example.org"})
    assert bad["ok"] is False and "nie jest adresem IP" in bad["error"]


def test_wamps_files_are_edited_byte_for_byte(tmp_path: Path) -> None:
    # A comment in a legacy code page: not UTF-8, and none of our business.
    original = b"# G\xe9n\xe9r\xe9 par Wampserver\r\n" + STOCK_VHOSTS.encode("ascii")
    source = tmp_path / "httpd-vhosts.conf"
    source.write_bytes(original)
    output = tmp_path / "out" / "httpd-vhosts.conf"

    answer = helper_cli.run("apache-vhosts-set", {
        "path": str(source), "document_root": r"C:\TryHackX\MediaServer\public\assets\build", "output": str(output),
    })
    assert answer["ok"] and answer["changed"] and answer["written"] == str(output)
    assert source.read_bytes() == original, "the original is the wizard's to replace, not the helper's"
    edited = output.read_bytes()
    assert edited.startswith(b"# G\xe9n\xe9r\xe9 par Wampserver\r\n")
    assert b'DocumentRoot "C:/TryHackX/MediaServer/public/assets/build"' in edited

    back = tmp_path / "back.conf"
    undone = helper_cli.run("apache-vhosts-restore", {"path": str(output), "output": str(back)})
    assert undone["ok"] and undone["restored_document_root"] and back.read_bytes() == original

    refused = helper_cli.run("apache-vhosts-set", {
        "path": str(source), "document_root": "C:\\Użytkownicy\\media\\build", "output": str(output),
    })
    assert refused["ok"] is False and "ASCII" in refused["error"]


def test_the_server_is_inspected_without_being_changed(tmp_path: Path) -> None:
    httpd = tmp_path / "httpd.conf"
    httpd.write_text(HTTPD_CONF, encoding="ascii")
    vhosts = tmp_path / "httpd-vhosts.conf"
    vhosts.write_bytes((STOCK_VHOSTS + SECURE_HOST).encode("ascii"))
    alias = tmp_path / "alias"
    alias.mkdir()
    (alias / "adminer.conf").write_text('Alias /adminer "c:/wamp64/apps/adminer/"\n', encoding="ascii")
    (alias / "media-next-stage.conf").write_text(WAMP_EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    ours = alias / "tryhackx-media-server.conf"
    ours.write_text(_render(mode="vps", vps_addresses=("203.0.113.10",), **CERTS, add_listen_443=True), encoding="utf-8")

    seen = helper_cli.run("apache-inspect", {"httpd_conf": str(httpd), "vhosts_conf": str(vhosts),
                                              "alias_dir": str(alias), "our_alias": str(ours)})
    assert seen["ok"] and seen["listen_443"] is False, "our own Listen must not count as somebody else's"
    assert [host["ports"] for host in seen["virtual_hosts"]] == [[80], [80], [443]]
    assert seen["virtual_hosts"][2]["server_name"] == "old.example.org"
    assert {(Path(a["file"]).name, a["managed"]) for a in seen["aliases"]} == {
        ("media-next-stage.conf", False), ("tryhackx-media-server.conf", True)}


def test_the_generated_alias_file_has_no_byte_order_mark(tmp_path: Path) -> None:
    output = tmp_path / "alias" / "tryhackx-media-server.conf"
    answer = helper_cli.run("apache-render", {
        "template": str(WAMP_EXAMPLE), "output": str(output),
        "conf": {"root": r"C:\TryHackX\MediaServer", "mode": "lan", "service_port": 8765},
    })
    assert answer["ok"] and answer["text"] is None and answer["access"][0] == "Require local"
    data = output.read_bytes()
    # Apache reads a BOM as the beginning of a directive and refuses to start.
    assert data.startswith(apacheconf.MANAGED_MARKER.encode("ascii"))
    assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")


def test_the_helper_runs_isolated_the_way_the_wizard_starts_it() -> None:
    request = {"folders": [{"path": r"E:\Muzyka", "kind": "music"}, {"path": r"E:\Filmy Żółte", "kind": "movies"}]}
    result = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", str(PROJECT_ROOT / "installer" / "helper.py"), "assign-ids"],
        input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=60, check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    answer = json.loads(result.stdout.decode("utf-8"))
    assert answer == {"ok": True, "roots": [
        {"id": "muzyka", "path": r"E:\Muzyka", "kind": "music"},
        {"id": "filmy_zolte", "path": r"E:\Filmy Żółte", "kind": "movies"},
    ]}


# -- is the database as new as the program --------------------------------------------------------


@pytest.fixture
def migrations(tmp_path: Path) -> Path:
    folder = tmp_path / "migrations"
    folder.mkdir()
    for name in ("001_first.sql", "002_second.sql", "010_tenth.sql", "notes.sql"):
        (folder / name).write_text("SELECT 1;\n", encoding="utf-8")
    return folder


def _schema_answer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, migrations: Path, answer: object) -> tuple[dict, dict]:
    config = tmp_path / "config.local.toml"
    config.write_text('[database]\nport = 3399\nname = "biblioteka"\npassword = "zażółć-gęślą"\n', encoding="utf-8")
    asked: dict[str, object] = {}

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_exc: object) -> None:
            pass

        cursor = __enter__

        def execute(self, _sql: str) -> None:
            if isinstance(answer, Exception):
                raise answer

        def fetchall(self) -> object:
            return answer

    def connect(**arguments: object) -> Connection:
        asked.update(arguments)
        return Connection()

    monkeypatch.setattr("pymysql.connect", connect)
    return helper_cli.run("schema-state", {"config": str(config), "migrations": str(migrations)}), asked


def test_the_missing_migrations_are_named(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, migrations: Path) -> None:
    answer, asked = _schema_answer(monkeypatch, tmp_path, migrations, ((1,), (2,)))
    assert answer == {"ok": True, "pending": ["010_tenth.sql"], "applied": 2, "files": 10}
    assert asked["port"] == 3399 and asked["database"] == "biblioteka" and asked["password"] == "zażółć-gęślą".encode()

    answer, _ = _schema_answer(monkeypatch, tmp_path, migrations, ((1,), (2,), (10,), (11,)))
    assert answer["pending"] == [] and answer["applied"] == 11


def test_a_database_without_the_register_has_everything_ahead(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, migrations: Path) -> None:
    import pymysql

    answer, _ = _schema_answer(monkeypatch, tmp_path, migrations, pymysql.err.ProgrammingError(1146, "Table doesn't exist"))
    assert answer["ok"] and len(answer["pending"]) == 3


def test_a_database_that_does_not_answer_is_said_without_the_password(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, migrations: Path) -> None:
    import pymysql

    answer, _ = _schema_answer(monkeypatch, tmp_path, migrations, pymysql.err.OperationalError(2003, "Can't connect to MySQL server"))
    assert answer == {"ok": False, "error": "Can't connect to MySQL server"}


def test_an_address_is_not_a_name_a_certificate_can_be_made_out_to() -> None:
    for address in ("203.0.113.5", "192.168.1.20", "2001:db8::1", "[2001:db8::1]"):
        refused = helper_cli.run("validate-access", {"host_name": address, "vps_addresses": []})
        assert refused["ok"] is False and "adres IP" in refused["error"], address
    assert apacheconf.normalise_host_name("203-0-113-5.example.org") == "203-0-113-5.example.org"


def test_https_in_a_file_of_its_own_is_seen_switched_off_and_given_back(tmp_path: Path) -> None:
    """WampServer's httpd-ssl.conf: with its Listen 443 unseen, Apache refused the wizard's second one."""
    httpd, vhosts, ssl = tmp_path / "httpd.conf", tmp_path / "httpd-vhosts.conf", tmp_path / "httpd-ssl.conf"
    httpd.write_bytes(b"Listen 0.0.0.0:80\r\nInclude conf/extra/httpd-ssl.conf\r\n")
    vhosts.write_bytes(STOCK_VHOSTS.encode("latin-1"))
    original = b"Listen 443\r\n<VirtualHost _default_:443>\r\n  ServerName home.example.org\r\n  # \xf3\r\n</VirtualHost>\r\n"
    ssl.write_bytes(original)
    request = {"httpd_conf": str(httpd), "vhosts_conf": str(vhosts)}
    assert helper_cli.run("apache-inspect", request)["listen_443"] is False
    seen = helper_cli.run("apache-inspect", {**request, "files": [str(httpd), str(ssl), str(tmp_path / "gone.conf")]})
    assert seen["listen_443"] is True
    assert [(host["file"], host["server_name"]) for host in seen["virtual_hosts"] if 443 in host["ports"]] == [(str(ssl), "home.example.org")]
    off = helper_cli.run("apache-hosts", {"path": str(ssl), "output": str(ssl)})
    assert off["hosts"] == ["home.example.org"] and ssl.read_bytes().startswith(b"Listen 443\r\n#TRYHACKX-OFF# <VirtualHost")
    later = helper_cli.run("apache-inspect", {**request, "files": [str(ssl)]})
    assert later["switched_off"] == [{"file": str(ssl), "server_name": "home.example.org"}]
    assert not [host for host in later["virtual_hosts"] if 443 in host["ports"]]
    assert helper_cli.run("apache-hosts", {"path": str(ssl), "restore": True, "output": str(ssl)})["hosts"] == ["home.example.org"]
    assert ssl.read_bytes() == original


def test_hosts_switched_off_for_https_come_back_with_a_mode_that_does_not_need_it(tmp_path: Path) -> None:
    vhosts = tmp_path / "httpd-vhosts.conf"
    text = STOCK_VHOSTS + "<VirtualHost *:443>\r\n  ServerName old.example.org\r\n</VirtualHost>\r\n"
    vhosts.write_bytes(text.encode("latin-1"))
    request = {"path": str(vhosts), "document_root": "C:/TryHackX/MediaServer/public/assets/build", "output": str(vhosts)}
    assert helper_cli.run("apache-vhosts-set", {**request, "disable_port": 443})["disabled_hosts"] == ["old.example.org"]
    back = helper_cli.run("apache-vhosts-set", {**request, "restore_hosts": True})
    assert back["restored_hosts"] == ["old.example.org"] and back["changed"] is True
    assert b"#TRYHACKX-OFF#" not in vhosts.read_bytes() and b"\r\n<VirtualHost *:443>" in vhosts.read_bytes()
