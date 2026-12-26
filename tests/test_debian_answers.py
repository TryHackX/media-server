"""The answers file of the Debian installer."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from debian_harness import EXAMPLES, _normalise

from installer.setup_helper import answers, debian
from installer.setup_helper import cli as helper_cli


@pytest.mark.parametrize(
    ("name", "mode", "letter"),
    [
        ("answers-standalone.toml", "direct", "S"),
        ("answers-private-vps.toml", "vps", "P"),
        ("answers-lan.toml", "lan", "D"),
        ("answers-localhost.toml", "local", "C"),
    ],
)
def test_the_example_files_are_valid_and_carry_no_password(name: str, mode: str, letter: str) -> None:
    raw = answers.load(EXAMPLES / name)
    result, problems = _normalise(raw, password_in_environment=True)
    assert problems == [], name
    assert result["access"]["mode"] == mode and debian.LETTERS[mode] == letter
    assert result["folders"] and result["admin"]["username"] == "jan"
    text = (EXAMPLES / name).read_text(encoding="utf-8")
    assert not re.search(r"^\s*password\s*=", text, re.MULTILINE)
    # Without a password from a file or the environment the same file is not enough to install.
    assert _normalise(raw)[1] == ["answers.admin_password_source"]


@pytest.mark.parametrize(("name", "flow"), [
    ("answers-foldery.toml", "folders"), ("answers-dostep.toml", "access"), ("answers-odinstaluj.toml", "uninstall"),
])
def test_an_example_for_a_change_needs_no_flow_line(name: str, flow: str) -> None:
    request = {"path": str(EXAMPLES / name), "flow": flow}
    answer = helper_cli.run("debian-answers", request)
    assert answer["ok"] and answer["problems"] == [] and answer["answers"]["flow"] == flow
    # The command line says it; without one the same file is taken for an installation, as before.
    assert helper_cli.run("debian-answers", {"path": request["path"]})["answers"]["flow"] == "install"


def test_the_examples_use_documentation_addresses_only() -> None:
    for path in sorted(EXAMPLES.glob("*.toml")):
        text = path.read_text(encoding="utf-8")
        for address in re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text):
            assert address.startswith(("203.0.113.", "198.51.100.", "192.0.2.", "192.168.")), (path.name, address)
        for host in re.findall(r"[a-z0-9-]+\.[a-z0-9.-]+\.(?:org|com|net|pl)\b", text):
            assert host.endswith("example.org") or host == "letsencrypt.org", (path.name, host)


def test_answers_arrive_typed_or_as_text_and_mean_the_same() -> None:
    typed, _ = _normalise({
        "flow": "install",
        "access": {"mode": "P", "host_name": "Media.Example.ORG.", "vps_addresses": ["203.0.113.10", "2001:db8::10"],
                   "home_address": "198.51.100.7", "allow_lan": True, "acme_agree_tos": True},
        "folders": [{"path": "/srv/media/filmy/", "kind": "Movies"}],
        "admin": {"username": "jan", "password_file": "/root/haslo"},
        "firewall": {"lan_subnets": ["192.168.1.20/24"], "extra_ports": ["8080/TCP"]},
        "vps": {"ssh_port": 2222},
    })
    # The same answers as the shell sends them: every value text, lists as items or as one line.
    as_text, problems = _normalise({
        "flow": "install",
        "access": {"mode": "vps", "host_name": "media.example.org", "vps_addresses": "203.0.113.10, 2001:db8::10",
                   "home_address": "198.51.100.7", "allow_lan": "1", "acme_agree_tos": "tak"},
        "folders": [{"path": "/srv/media/filmy", "kind": "movies", "id": ""}],
        "admin": {"username": "jan", "password_file": "/root/haslo"},
        "firewall": {"lan_subnets": "192.168.1.0/24", "extra_ports": ["8080/tcp"]},
        "vps": {"ssh_port": "2222"},
    })
    assert problems == [] and typed == as_text
    assert typed["access"]["host_name"] == "media.example.org"
    assert typed["access"]["vps_addresses"] == ["203.0.113.10", "2001:db8::10"]
    assert typed["folders"] == [{"path": "/srv/media/filmy", "kind": "movies", "id": ""}]
    assert typed["firewall"]["lan_subnets"] == ["192.168.1.0/24"] and typed["vps"]["ssh_port"] == 2222
    # What a shape has no use for is not carried along.
    assert typed["access"]["certificate"] == "origin" and typed["options"]["fail2ban"] is False


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"acess": {}}, "answers.unknown_key"),
        ({"access": {"mode": "vps", "host_name": "media.example.org", "vps_adresses": ["203.0.113.10"]}}, "answers.unknown_key"),
        ({"flow": "reinstall"}, "answers.flow"),
        ({"access": {"mode": "everywhere"}}, "answers.mode"),
        ({"access": {"mode": "direct", "acme_agree_tos": True}}, "answers.host_required"),
        ({"access": {"mode": "direct", "host_name": "media", "acme_agree_tos": True}}, "answers.host_invalid"),
        ({"access": {"mode": "direct", "host_name": "media.example.org"}}, "answers.acme_tos"),
        ({"access": {"mode": "direct", "host_name": "media.example.org", "certificate": "files"}}, "answers.certificate_files"),
        ({"access": {"mode": "direct", "host_name": "media.example.org", "certificate": "magic"}}, "answers.certificate"),
        ({"access": {"mode": "vps", "host_name": "media.example.org", "home_address": "198.51.100.7"}}, "answers.vps_required"),
        ({"access": {"mode": "vps", "host_name": "media.example.org", "vps_addresses": ["vps.example.org"],
                     "home_address": "198.51.100.7"}}, "answers.vps_invalid"),
        ({"access": {"mode": "vps", "host_name": "media.example.org", "vps_addresses": ["203.0.113.10"]}}, "answers.home_required"),
        ({"access": {"mode": "vps", "host_name": "media.example.org", "vps_addresses": ["203.0.113.10"],
                     "home_address": "203.0.113.10"}}, "answers.home_is_vps"),
        ({"access": {"mode": "vps", "host_name": "media.example.org", "vps_addresses": ["203.0.113.10"],
                     "home_address": "127.0.0.1"}}, "answers.home_invalid"),
        ({"access": {"mode": "local", "acme_email": "not an address"}}, "answers.acme_email"),
        ({"folders": []}, "answers.folders_required"),
        ({"folders": [{"path": "srv/media", "kind": "music"}]}, "folder.relative"),
        ({"folders": [{"path": "/home/jan/muzyka", "kind": "music"}]}, "folder.home"),
        ({"folders": [{"path": "/root/filmy", "kind": "movies"}]}, "folder.home"),
        ({"folders": [{"path": "/tmp/filmy", "kind": "movies"}]}, "folder.tmp"),
        ({"folders": [{"path": "/var/lib/tryhackx-media-server/x", "kind": "movies"}]}, "folder.own"),
        ({"folders": [{"path": "/etc", "kind": "mixed"}]}, "folder.system"),
        ({"folders": [{"path": "/", "kind": "mixed"}]}, "folder.system"),
        ({"folders": [{"path": "/srv/a", "kind": "music"}, {"path": "/srv/a/b", "kind": "movies"}]}, "folder.nested"),
        ({"folders": [{"path": "/srv/a", "kind": "music"}, {"path": "/srv/a/", "kind": "movies"}]}, "folder.duplicate"),
        ({"folders": [{"path": "/srv/a", "kind": "audio"}]}, "answers.folder_kind"),
        ({"folders": [{"path": "/srv/a", "kind": "music", "id": "1st"}]}, "answers.folder_id"),
        ({"folders": [{"path": "/srv/a", "kind": "music", "id": "x"}, {"path": "/srv/b", "kind": "music", "id": "x"}]},
         "answers.folder_id_twice"),
        ({"admin": {"username": "j", "password_file": "/root/haslo"}}, "answers.admin_username"),
        ({"admin": {"username": "jan", "password_file": "/root/haslo", "email": "jan@"}}, "answers.admin_email"),
        ({"admin": {"username": "jan", "password": "hunter2hunter2"}}, "answers.admin_password_literal"),
        ({"admin": {"username": "jan"}}, "answers.admin_password_source"),
        ({"admin": {"username": "jan", "password_file": "haslo.txt"}}, "answers.admin_password_file"),
        ({"database": {"name": "media-server"}}, "answers.db_name"),
        ({"database": {"user": "x" * 29}}, "answers.db_user"),
        ({"firewall": {"lan_subnets": ["192.168.1.0/33"]}}, "answers.subnet"),
        ({"firewall": {"lan_subnets": ["0.0.0.0/0"]}}, "answers.subnet"),
        ({"firewall": {"extra_ports": ["http"]}}, "answers.extra_port"),
        ({"firewall": {"manage": "perhaps"}}, "answers.type"),
        ({"vps": {"run": "telnet"}}, "answers.vps_run"),
        ({"vps": {"ssh_port": 70000}}, "answers.number"),
        ({"vps": {"ssh_host_fingerprint": "MD5:aa:bb"}}, "answers.ssh_fingerprint"),
        ({"access": {"mode": "vps", "host_name": "media.example.org", "vps_addresses": ["203.0.113.10"],
                     "home_address": "198.51.100.7"}, "vps": {"run": "ssh"}}, "answers.ssh_needs_key"),
    ],
)
def test_an_answers_file_that_cannot_work_says_why(change: dict, code: str) -> None:
    raw: dict = {
        "flow": "install",
        "access": {"mode": "local"},
        "folders": [{"path": "/srv/media/filmy", "kind": "movies"}],
        "admin": {"username": "jan", "password_file": "/root/haslo"},
    }
    raw.update(change)
    _result, problems = _normalise(raw)
    assert code in problems, problems


def test_every_problem_is_reported_not_only_the_first() -> None:
    _result, problems = _normalise({
        "access": {"mode": "direct", "host_name": "nope"},
        "folders": [{"path": "/home/x", "kind": "what"}],
        "admin": {"username": "!", "password": "x"},
        "typo": 1,
    })
    assert {"answers.host_invalid", "answers.acme_tos", "folder.home", "answers.folder_kind", "answers.admin_username",
            "answers.admin_password_literal", "answers.unknown_key"} <= set(problems)


def test_a_person_at_the_keyboard_settles_two_things_on_the_spot() -> None:
    raw = {"access": {"mode": "direct", "host_name": "media.example.org"},
           "folders": [{"path": "/srv/a", "kind": "music"}], "admin": {"username": "jan"}}
    assert set(_normalise(raw)[1]) == {"answers.acme_tos", "answers.admin_password_source"}
    assert _normalise(raw, interactive=True)[1] == []


def test_a_change_of_folders_needs_no_access_and_no_administrator() -> None:
    result, problems = _normalise({"flow": "folders", "folders": [{"path": "/srv/a", "kind": "music"}]})
    assert problems == [] and result["flow"] == "folders"
    assert _normalise({"flow": "uninstall", "uninstall": {"drop_database": True, "confirm_database": "media_server"}})[1] == []


def test_an_answers_file_is_toml_or_json_and_a_broken_one_is_refused(tmp_path: Path) -> None:
    as_toml = tmp_path / "a.toml"
    as_toml.write_text('flow = "folders"\n[[folders]]\npath = "/srv/a"\nkind = "music"\n', encoding="utf-8")
    as_json = tmp_path / "a.json"
    as_json.write_text('﻿{"flow": "folders", "folders": [{"path": "/srv/a", "kind": "music"}]}', encoding="utf-8")
    assert answers.load(as_toml) == answers.load(as_json)
    broken = tmp_path / "broken.toml"
    broken.write_text("flow = \n", encoding="utf-8")
    with pytest.raises(answers.AnswersError, match="TOML"):
        answers.load(broken)
    with pytest.raises(answers.AnswersError, match="odczytać"):
        answers.load(tmp_path / "missing.toml")
    refused = helper_cli.run("debian-answers", {"path": str(broken)})
    assert refused["ok"] is False and "TOML" in refused["error"]
