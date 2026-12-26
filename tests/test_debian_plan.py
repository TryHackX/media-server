"""What the Debian installer plans: the firewall, the folders and every change it announces."""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest
from debian_harness import (
    ANSWERS,
    INSTALLER,
    NFT_DOCKER,
    NFT_FAIL2BAN,
    NFT_OWN_RULES,
    NFT_STOCK,
    PASSWORD,
    VPS_ACCESS,
    Machine,
    _answers,
    _plan,
    _said,
)

from installer.setup_helper import apacheconf, debian, flat
from installer.setup_helper import cli as helper_cli

# -- the firewall -----------------------------------------------------------------------------


def _rules(**options: object) -> list[str]:
    return [" ".join(rule) for rule in debian.firewall_rules(**options)]  # type: ignore[arg-type]


def test_the_firewall_of_a_public_server_opens_three_things() -> None:
    assert _rules(mode="direct") == [
        "allow 22/tcp comment tryhackx-media-reach", "allow 80/tcp comment tryhackx-media", "allow 443/tcp comment tryhackx-media",
    ]
    # SSH on another port must stay reachable, or switching the firewall on ends the session it runs in.
    assert _rules(mode="direct", ssh_ports=(2222,))[0] == "allow 2222/tcp comment tryhackx-media-reach"
    assert "allow 8080/tcp comment tryhackx-media" in _rules(mode="direct", extra_ports=("8080/tcp",))
    # A firewall that was already on gets only the application's ports.
    assert _rules(mode="direct", ufw_active=True) == [
        "allow 80/tcp comment tryhackx-media", "allow 443/tcp comment tryhackx-media",
    ]


def test_behind_a_vps_port_443_is_for_the_vps_and_the_home_network_stays_as_it_was() -> None:
    rules = _rules(mode="vps", vps_addresses=("203.0.113.10", "2001:db8::10"), lan_subnets=("192.168.1.0/24",))
    assert rules == [
        "allow from 192.168.1.0/24 comment tryhackx-media-reach",
        "allow proto tcp from 203.0.113.10 to any port 443 comment tryhackx-media",
        "allow proto tcp from 2001:db8::10 to any port 443 comment tryhackx-media",
    ]
    assert not any(rule.startswith(("allow 443/tcp", "allow 80/tcp", "allow 22/tcp")) for rule in rules)
    # The home network not trusted wholesale: SSH from it, 443 from it only when asked for.
    narrow = _rules(mode="vps", vps_addresses=("203.0.113.10",), lan_subnets=("192.168.1.0/24",), trust_lan=False)
    assert narrow == [
        "allow proto tcp from 192.168.1.0/24 to any port 22 comment tryhackx-media-reach",
        "allow proto tcp from 203.0.113.10 to any port 443 comment tryhackx-media",
    ]
    with_lan = _rules(mode="vps", vps_addresses=("203.0.113.10",), lan_subnets=("192.168.1.0/24",), trust_lan=False, allow_lan=True)
    assert "allow proto tcp from 192.168.1.0/24 to any port 443 comment tryhackx-media" in with_lan
    # Somebody else's firewall: nothing but the application's own rule.
    assert _rules(mode="vps", vps_addresses=("203.0.113.10",), lan_subnets=("192.168.1.0/24",), ufw_active=True) == [
        "allow proto tcp from 203.0.113.10 to any port 443 comment tryhackx-media",
    ]
    with pytest.raises(apacheconf.ApacheConfError, match="adresu VPS"):
        _rules(mode="vps", lan_subnets=("192.168.1.0/24",))


def test_switching_the_firewall_on_never_locks_the_administrator_out() -> None:
    # The session comes from outside the home network (a VPN, another site).
    outside = _rules(mode="lan", lan_subnets=("192.168.1.0/24",), ssh_client="203.0.113.77", ssh_ports=(2222,))
    assert "allow proto tcp from 203.0.113.77 to any port 2222 comment tryhackx-media-reach" in outside
    inside = _rules(mode="lan", lan_subnets=("192.168.1.0/24",), ssh_client="192.168.1.5")
    assert inside == ["allow from 192.168.1.0/24 comment tryhackx-media-reach"]
    # Nothing is known about the network at all: SSH stays open rather than the machine becoming unreachable.
    assert "allow 22/tcp comment tryhackx-media-reach" in _rules(mode="vps", vps_addresses=("203.0.113.10",))
    assert _rules(mode="local") == []
    assert _rules(mode="lan", lan_subnets=("192.168.1.0/24",), ufw_active=True) == [
        "allow proto tcp from 192.168.1.0/24 to any port 80 comment tryhackx-media",
    ]


def test_what_the_terminal_names_is_used_only_when_it_is_an_address() -> None:
    # `who am i` also says "(:0)" or "(mosh [4321])": no rule for it, and SSH stays open.
    for terminal in (":0", "tmux(1234).%0", "mosh [4321]", "host.example.org"):
        rules = _rules(mode="vps", vps_addresses=("203.0.113.10",), ssh_client=terminal)
        assert not any(terminal in rule for rule in rules) and "allow 22/tcp comment tryhackx-media-reach" in rules
    assert debian.usable_address("fe80::1%eth0") == "fe80::1" and debian.usable_address("[2001:db8::7]") == "2001:db8::7"
    # The plan says what the firewall will let in instead of guessing quietly.
    assert "plan.ssh_client_unknown" in _plan({"mode": "lan"}, {"ssh_client": "tmux(1234).%0"})[2]
    assert "plan.ssh_client_only" in _plan({"mode": "lan"}, {"ssh_client": "203.0.113.77"})[2]
    assert not {"plan.ssh_client_unknown", "plan.ssh_client_only"} & set(_plan({"mode": "lan"})[2])


def test_a_site_read_before_ours_on_port_80_is_named_in_the_home_shapes() -> None:
    # Apache reads sites-enabled in name order.
    assert "plan.http_site_first" in _plan({"mode": "lan"}, {"http_sites": ["blog"]})[2]
    assert "plan.http_site_first" not in _plan({"mode": "lan"}, {"http_sites": ["zz-other"]})[2]
    assert "plan.http_site_first" not in _plan({"mode": "vps", "host_name": "media.example.org",
                                                "vps_addresses": ["203.0.113.10"], "home_address": "198.51.100.7"},
                                               {"http_sites": ["blog"]})[2]


def test_an_uninstall_that_leaves_ufw_on_knows_which_rules_keep_the_machine_reachable() -> None:
    # Marked apart: the access rules stay with a firewall that stays on.
    rules = _rules(mode="direct")
    assert [rule for rule in rules if rule.endswith(f"comment {debian.FIREWALL_REACH_COMMENT}")] == [
        "allow 22/tcp comment tryhackx-media-reach"]
    assert all(rule.endswith(("comment tryhackx-media", "comment tryhackx-media-reach")) for rule in rules)


def test_the_home_network_is_read_from_the_machines_own_addresses() -> None:
    assert debian.lan_networks(["192.168.1.20/24", "fd00:1::5/64", "fe80::1/64", "203.0.113.5/24", "127.0.0.1/8", "junk"]) == [
        "192.168.1.0/24", "fd00:1::/64",
    ]


# -- folders ----------------------------------------------------------------------------------


def test_a_media_folder_is_checked_the_way_the_service_will_meet_it() -> None:
    there = {"/srv/media/filmy", "/srv/media/filmy/2024", "/mnt/dysk/Muzyka"}

    def exists(path: str) -> bool:
        return path in there

    assert debian.folder_problems("/srv/media/filmy/", exists=exists) == ("/srv/media/filmy", [])
    assert debian.folder_problems("/srv/media/brak", exists=exists)[1][0]["code"] == "folder.missing"
    assert debian.folder_problems("/home/jan/Muzyka", exists=lambda _p: True)[1][0] == {
        "code": "folder.home", "args": ["/home/jan/Muzyka", "/home"]}
    nested = debian.folder_problems("/srv/media/filmy/2024", ["/srv/media/filmy"], exists=exists)[1]
    assert nested == [{"code": "folder.nested", "args": ["/srv/media/filmy/2024", "/srv/media/filmy"]}]
    assert debian.guess_kind("/mnt/dysk/Muzyka") == "music" and debian.guess_kind("/srv/Filmy i seriale") == "movies"
    assert debian.guess_kind("/srv/media/archiwum") == "mixed"


def test_nothing_an_uninstall_may_delete_can_be_given_as_a_media_folder() -> None:
    """The uninstall removes whole directories, so none of them may ever have been accepted as a place for media."""
    flows = "\n".join((INSTALLER / "debian" / "lib" / name).read_text(encoding="utf-8") for name in ("steps-system.sh", "flow-uninstall.sh"))
    allowed = re.search(r"remove_tree\(\) \{.*?case \"\$path\" in\n\s*([^\n]*?)\) ;;", flows, re.DOTALL)
    assert allowed is not None, "remove_tree ma listę katalogów wypisaną z nazwy"
    names = re.findall(r"\$([A-Z_]+)", allowed.group(1))
    assert sorted(names) == ["ACME_WEBROOT", "CACHE_DIR", "CONFIG_DIR", "DATABASE_COPIES", "LOG_DIR", "PREFIX", "STATE_DIR"]
    # Never a path that was typed or computed.
    called = set(re.findall(r"^\s*remove_tree \"\$([A-Z_]+)\"$", flows, re.MULTILINE))
    assert called and called <= set(names)
    assert len(re.findall(r"^\s*remove_tree ", flows, re.MULTILINE)) == len(re.findall(r"^\s*remove_tree \"\$[A-Z_]+\"$", flows, re.MULTILINE))
    # DATABASE_COPIES is a folder of BACKUP_ROOT, whose other contents go too.
    for directory in [debian.BACKUP_ROOT, f"{debian.BACKUP_ROOT}/database", *(getattr(debian, name) for name in names if name != "DATABASE_COPIES")]:
        for path in (directory, f"{directory}/filmy"):
            _clean, problems = debian.folder_problems(path, exists=lambda _p: True)
            assert problems and problems[0]["code"] in {"folder.own", "folder.system"}, path


def test_a_folder_keeps_its_identifier_and_linux_tells_upper_from_lower_case() -> None:
    answer = helper_cli.run("assign-ids", {
        "case_sensitive": "1",
        "folders": [{"path": "/srv/media/Filmy", "kind": "movies", "id": ""}, {"path": "/srv/media/filmy", "kind": "movies", "id": ""},
                    {"path": "/srv/Zażółć gęślą", "kind": "music", "id": ""}],
        "existing": [{"id": "kino", "path": "/srv/media/filmy"}],
    })
    assert [root["id"] for root in answer["roots"]] == ["filmy", "kino", "zazolc_gesla"]


def test_kinds_come_from_the_catalogue_when_it_answers_and_from_the_name_when_not(tmp_path: Path) -> None:
    report = tmp_path / "roots.json"
    report.write_text(json.dumps({"status": "ok", "roots": [{"id": "a", "kind": "mixed"}, {"id": "b", "kind": None}]}), encoding="utf-8")
    request = {"roots": [{"id": "a", "path": "/srv/Muzyka"}, {"id": "b", "path": "/srv/Filmy"}]}
    known = helper_cli.run("debian-kinds", {**request, "json_file": str(report)})["roots"]
    assert known == [{"id": "a", "kind": "mixed", "known": True}, {"id": "b", "kind": "movies", "known": False}]
    report.write_text("not json", encoding="utf-8")
    guessed = helper_cli.run("debian-kinds", {**request, "json_file": str(report)})["roots"]
    assert [root["kind"] for root in guessed] == ["music", "movies"]


def test_whoever_does_not_want_filmweb_says_so_once(tmp_path: Path) -> None:
    """Asked at a new installation, and only when there are films; an installation that is there is not touched."""
    machine = Machine(tmp_path)
    answers_file = _answers(machine, "private.toml", ANSWERS["C"].read_text(encoding="utf-8") + "\n[options]\ntitle_lookup = false\n")
    given = {"TRYHACKX_ADMIN_PASSWORD": PASSWORD}
    assert machine.install("--answers", answers_file, env=given).returncode == 0
    assert tomllib.loads(machine.read(debian.CONFIG))["titles"] == {"enabled": False}
    asked = {}
    for kind in ("1", "2"):
        fresh = Machine(tmp_path / kind)
        typed = "\n".join(["4", "1", "/srv/media/muzyka", kind, "", *(["n"] if kind == "2" else []), "jan", "", PASSWORD, PASSWORD, ""]) + "\n"
        asked[kind] = _said(fresh.install("--dry-run", env={"TRYHACKX_UI": "plain"}, stdin=typed))
        assert "Tryb próbny zakończony" in asked[kind], asked[kind]
    assert "filmweb.pl" not in asked["1"] and "--no-title-lookup" not in asked["1"]
    assert "tytuły z nazw plików filmów" in asked["2"] and "--no-title-lookup" in asked["2"]


def test_a_library_removed_earlier_keeps_its_identifier_out_of_reach(tmp_path: Path) -> None:
    # "filmy" left the configuration a run ago; the catalogue still lists it (switched off).
    report = tmp_path / "roots.json"
    report.write_text(json.dumps({"status": "ok", "roots": [{"id": "muzyka", "kind": "music", "recorded_path": "/srv/media/muzyka"},
                                                            {"id": "filmy", "kind": "movies", "recorded_path": "/srv/media/filmy"}]}), encoding="utf-8")
    kinds = helper_cli.run("debian-kinds", {"roots": [{"id": "muzyka", "path": "/srv/media/muzyka"}],
                                            "json_file": str(report)})
    assert kinds["recorded"] == [{"id": "filmy", "path": "/srv/media/filmy"}, {"id": "muzyka", "path": "/srv/media/muzyka"}]
    # What the shell sends to assign-ids, through the flat protocol.
    request = [
        "case_sensitive=1", "folders.count=1", "folders.0.kind=movies", "folders.0.id=",
        "existing.count=1", "existing.0.id=muzyka", "existing.0.path=/srv/media/muzyka", *flat.encode({"recorded": kinds["recorded"]}),
    ]
    for path, identifier in (("/srv/nowe/Filmy", "filmy2"), ("/srv/media/filmy", "filmy")):
        assigned = helper_cli.run("assign-ids", flat.decode([*request, f"folders.0.path={path}"]))["roots"]
        assert [root["id"] for root in assigned] == [identifier]


def test_the_plan_of_a_standalone_server() -> None:
    plan, problems, warnings = _plan({"mode": "direct", "host_name": "media.example.org", "acme_agree_tos": True})
    assert problems == [] and plan["letter"] == "S"
    assert plan["sites"] == [debian.HTTP_SITE, debian.HTTPS_SITE] and plan["retired_sites"] == [] and plan["disable_sites"] == []
    assert plan["config"] == {"base_url": "https://media.example.org/", "proxy_trusted": "", "require_https": True}
    assert plan["certificate"] == {"kind": "letsencrypt", "file": "/etc/letsencrypt/live/media.example.org/fullchain.pem",
                                   "key": "/etc/letsencrypt/live/media.example.org/privkey.pem"}
    assert plan["firewall"]["enable"] is True and plan["fail2ban"] is True and "certbot" in plan["packages"]
    assert plan["addresses"] == [{"kind": "public", "url": "https://media.example.org/"}]
    # Another service of this machine would be cut off by the firewall: said before, not found out after.
    assert warnings == ["plan.listener_closed"]
    temporary, _p, _w = _plan({"mode": "direct", "host_name": "media.example.org", "certificate": "selfsigned"})
    assert temporary["certificate"]["file"] == debian.SELF_CERT and "certbot" not in temporary["packages"]


def test_the_plan_of_a_home_server_behind_a_vps() -> None:
    access = {"mode": "vps", "host_name": "media.example.org", "vps_addresses": ["203.0.113.10"], "home_address": "198.51.100.7"}
    plan, problems, warnings = _plan(access)
    # The machine's Samba (445/tcp) stays reachable from the home network only once ufw is on.
    assert problems == [] and warnings == ["plan.listener_lan_only"] and plan["letter"] == "P"
    assert plan["sites"] == [debian.HTTPS_SITE] and plan["retired_sites"] == [debian.HTTP_SITE]
    assert plan["config"] == {"base_url": "https://media.example.org/", "proxy_trusted": "203.0.113.10", "require_https": True}
    assert plan["certificate"] == {"kind": "origin", "file": debian.ORIGIN_CERT, "key": debian.ORIGIN_KEY}
    assert plan["fail2ban"] is False and plan["migrate_user"] == "media_server_ddl"
    assert plan["firewall"]["rules"] == ["allow from 192.168.1.0/24 comment tryhackx-media-reach",
                                         "allow proto tcp from 203.0.113.10 to any port 443 comment tryhackx-media"]
    # Another host on 443 would answer in our place (ours carries a neutral name): refused unless told to switch it off.
    _plan2, conflict, _w = _plan(access, {"https_sites": ["default-ssl"]})
    assert conflict == ["plan.https_conflict"]
    resolved, none, _w = _plan({**access, "disable_existing_https": True}, {"https_sites": ["default-ssl"]})
    assert none == [] and resolved["disable_sites"] == ["default-ssl"]
    with_lan, _p, _w = _plan({**access, "allow_lan": True})
    assert {"kind": "lan_secure", "url": "https://192.168.1.20/"} in with_lan["addresses"]


def test_the_plan_of_the_two_small_shapes() -> None:
    lan, problems, _w = _plan({"mode": "lan"})
    assert problems == [] and lan["sites"] == [debian.HTTP_SITE] and lan["retired_sites"] == [debian.HTTPS_SITE]
    assert lan["config"] == {"base_url": "", "proxy_trusted": "", "require_https": False}
    # Debian's default site is read first and would answer every request made by address.
    assert lan["disable_sites"] == ["000-default"] and lan["certificate"]["kind"] == "none"
    assert lan["addresses"][0] == {"kind": "lan", "url": "http://192.168.1.20/"}
    assert _plan({"mode": "lan"}, {"lan_cidrs": []})[1] == ["plan.lan_unknown"]
    assert _plan({"mode": "lan"}, {"lan_cidrs": []}, firewall={"lan_subnets": ["10.0.0.0/24"]})[1] == []

    local, problems, _w = _plan({"mode": "local"})
    assert problems == [] and local["firewall"] == {
        "manage": False, "enable": False, "rules": [], "already": [], "subnets": ["192.168.1.0/24"]}
    assert local["config"]["require_https"] is True and "ufw" not in local["packages"]
    assert local["addresses"] == [{"kind": "local", "url": "http://localhost/"}]


def test_a_firewall_somebody_else_runs_is_left_to_them() -> None:
    # ufw on top of somebody's nftables would be a second "drop the rest".
    for access, key in (
        ({"mode": "direct", "host_name": "media.example.org", "acme_agree_tos": True}, "plan.firewall_foreign_direct"),
        ({"mode": "lan"}, "plan.firewall_foreign_lan"),
        (VPS_ACCESS, "plan.firewall_foreign_vps"),
    ):
        plan, problems, warnings = _plan(access, {"foreign_firewall": "nftables"})
        assert problems == [] and key in warnings, warnings
        assert plan["firewall"]["manage"] is False and plan["firewall"]["enable"] is False and plan["firewall"]["rules"] == []
        assert "ufw" not in plan["packages"] and not [code for code in warnings if code.startswith("plan.listener")]
    # A ufw that is already on is somebody's ufw, the case the plan knew before.
    plan, _p, warnings = _plan({"mode": "lan"}, {"foreign_firewall": "nftables", "ufw_active": "1"})
    assert "plan.firewall_foreign_lan" not in warnings and plan["firewall"]["manage"] is True


NFT_LIBVIRT = """table ip filter {
	chain LIBVIRT_INP {
		iifname "virbr0" udp dport 53 counter packets 0 bytes 0 accept
	}

	chain INPUT {
		type filter hook input priority filter; policy accept;
		counter packets 90 bytes 7000 jump LIBVIRT_INP
	}

	chain LIBVIRT_FWI {
		oifname "virbr0" counter packets 0 bytes 0 reject
	}
}"""
NFT_IPTABLES_FAIL2BAN = """table ip filter {
	chain f2b-sshd {
		ip saddr 198.51.100.9 counter packets 1 bytes 60 reject
		counter packets 5 bytes 300 return
	}

	chain INPUT {
		type filter hook input priority filter; policy accept;
		tcp dport 22 counter packets 6 bytes 360 jump f2b-sshd
	}
}"""
NFT_UFW_SWITCHED_OFF = """table ip filter {
	chain ufw-reject-input {
		counter packets 0 bytes 0 reject
	}

	chain ufw-after-input {
		udp dport 137 counter packets 0 bytes 0 jump ufw-skip-to-policy-input
	}

	chain ufw-skip-to-policy-input {
		counter packets 0 bytes 0 drop
	}

	chain INPUT {
		type filter hook input priority filter; policy accept;
		counter packets 0 bytes 0 jump ufw-after-input
		counter packets 0 bytes 0 jump ufw-reject-input
	}
}"""
NFT_OWN_BY_JUMP = """table inet home {
	set trusted {
		type ipv4_addr
		elements = { 192.168.1.5,
			     192.168.1.6 }
	}

	chain incoming {
		ip saddr @trusted accept
		log prefix "accept me not" counter packets 0 bytes 0
		counter packets 0 bytes 0 drop
	}

	chain input {
		type filter hook input priority filter; policy accept;
		ct state established,related accept
		jump incoming
	}
}"""


def test_only_chains_that_keep_somebody_out_are_a_firewall() -> None:
    for ruleset, filters in ((NFT_DOCKER, False), (NFT_LIBVIRT, False), (NFT_IPTABLES_FAIL2BAN, False), (NFT_STOCK, False), (NFT_FAIL2BAN, False),
                             (NFT_UFW_SWITCHED_OFF, False),
                             ("", False), (NFT_OWN_RULES, True), (NFT_OWN_BY_JUMP, True), (NFT_DOCKER + "\n" + NFT_OWN_RULES, True)):
        assert debian.filters_input(ruleset) is filters, ruleset
    assert debian.has_docker(NFT_DOCKER) and not debian.has_docker(NFT_LIBVIRT)
    docker, _p, warnings = _plan({"mode": "lan"}, {"docker": "1"})
    assert "plan.docker" in warnings and docker["firewall"]["enable"] is True
    assert "plan.docker" not in _plan({"mode": "local"}, {"docker": "1"})[2]


@pytest.mark.parametrize(("line", "opens"), [
    ("443/tcp                    ALLOW       Anywhere", True),
    ("443                        ALLOW IN    Anywhere", True),
    ("80,443/tcp                 ALLOW       Anywhere                   # www", True),
    ("443:445/tcp                ALLOW       Anywhere", True),
    ("Nginx Full                 ALLOW       Anywhere", True),
    ("Apache Secure (v6)         ALLOW       Anywhere (v6)", True),
    ("443/tcp on eth0            LIMIT       Anywhere", True),
    ("192.168.1.20 443/tcp       ALLOW       Anywhere", True),
    ("Anywhere                   ALLOW       Anywhere", True),
    ("443/tcp                    ALLOW       203.0.113.10", False),
    ("443/udp                    ALLOW       Anywhere", False),
    ("443/tcp                    DENY        Anywhere", False),
    ("443/tcp                    ALLOW OUT   Anywhere", False),
    ("8443,9000:9100/tcp         ALLOW       Anywhere", False),
    ("Anywhere                   ALLOW       192.168.1.0/24", False),
    ("Apache                     ALLOW       Anywhere", False),
])
def test_a_rule_that_lets_anybody_reach_443_is_seen_however_it_is_written(line: str, opens: bool) -> None:
    assert debian.ufw_opens_https(f"Status: active\n\nTo                         Action      From\n--                         ------      ----\n{line}\n") is opens


def test_a_rule_the_owner_made_is_neither_added_nor_recorded_as_ours() -> None:
    added = ("Added user rules (see 'ufw status' for running firewall):\nufw allow 80/tcp\nufw limit 22/tcp comment 'my own'\n"
             "ufw allow 443/tcp comment 'tryhackx-media'\n")
    assert debian.other_ufw_rules(added) == ["allow 80/tcp", "limit 22/tcp"]
    plan, _p, _w = _plan({"mode": "direct", "host_name": "media.example.org", "acme_agree_tos": True},
                         {"ufw_active": "1", "ufw_rules": ["allow 80/tcp", "limit 22/tcp"]})
    assert plan["firewall"]["rules"] == ["allow 443/tcp comment tryhackx-media"] and plan["firewall"]["already"] == ["allow 80/tcp"]
    # ufw prints the protocol last, whichever way the rule was typed.
    printed = "ufw allow from 203.0.113.10 to any port 443 proto tcp\nufw allow from 203.0.113.9 to any port 443 proto tcp comment 'tryhackx-media'\n"
    assert debian.other_ufw_rules(printed) == ["allow from 203.0.113.10 to any port 443 proto tcp"]
    behind, _p, _w = _plan(VPS_ACCESS, {"ufw_active": "1", "ufw_rules": debian.other_ufw_rules(printed)})
    assert behind["firewall"]["rules"] == [] and behind["firewall"]["already"] == ["allow proto tcp from 203.0.113.10 to any port 443"]


def test_switching_ufw_on_names_what_it_closes_in_every_shape() -> None:
    listeners = {"listeners": ["6969/tcp", "6969/udp", "68/udp", "546/udp", "27015/udp"]}
    _plan_s, _p, direct = _plan({"mode": "direct", "host_name": "media.example.org", "acme_agree_tos": True}, listeners,
                                firewall={"extra_ports": ["27015/udp"]})
    assert direct == ["plan.listener_closed", "plan.listener_closed"], "6969 twice; DHCP clients and extra_ports are not closed"
    _plan_d, _p, lan = _plan({"mode": "lan"}, listeners)
    assert lan.count("plan.listener_lan_only") == 3 and "plan.listener_closed" not in lan
    _plan_p, _p, vps = _plan(VPS_ACCESS, {**listeners, "lan_cidrs": []})
    assert vps.count("plan.listener_closed") == 3, "no home network known: closed for everybody but the VPS"
    _plan_on, _p, already = _plan({"mode": "lan"}, {**listeners, "ufw_active": "1", "ufw_enabled_by_installer": "1"})
    assert not [code for code in already if code.startswith("plan.listener")], "ufw is on already: nothing new closes"


def test_without_a_terminal_whoever_is_connected_over_ssh_keeps_ssh() -> None:
    # Without a terminal under sudo the session names no client: the addresses connected now stand in for it.
    peers = {"ssh_client": "", "ssh_peers": ["203.0.113.50", "192.168.1.7", "::ffff:203.0.113.50"]}
    plan, _p, warnings = _plan({"mode": "lan"}, peers)
    assert "allow proto tcp from 203.0.113.50 to any port 22 comment tryhackx-media-reach" in plan["firewall"]["rules"]
    assert not [rule for rule in plan["firewall"]["rules"] if "192.168.1.7" in rule], "the home network is allowed already"
    assert "plan.ssh_peers" in warnings
    # A console with nobody connected: nothing to keep, nothing to say.
    console, _p, quiet = _plan({"mode": "lan"}, {"ssh_client": "", "ssh_peers": []})
    assert "plan.ssh_peers" not in quiet and console["firewall"]["rules"] == ["allow from 192.168.1.0/24 comment tryhackx-media-reach"]
    assert debian.firewall_rules(mode="lan", lan_subnets=["192.168.1.0/24"], ssh_client="203.0.113.77",
                                 ssh_peers=["198.51.100.1"]) == [
        ["allow", "from", "192.168.1.0/24", "comment", debian.FIREWALL_REACH_COMMENT],
        ["allow", "proto", "tcp", "from", "203.0.113.77", "to", "any", "port", "22", "comment", debian.FIREWALL_REACH_COMMENT],
    ], "a client the session names wins over the list of everybody connected"


def test_an_apache_that_hands_php_to_php_fpm_keeps_doing_so() -> None:
    # Debian's libapache2-mod-php switches Apache to prefork: every other site of the server would change.
    fpm = debian.packages("direct", certificate="letsencrypt", php_fpm="8.5")
    assert "libapache2-mod-php" not in fpm and not [name for name in fpm if name.startswith("php-")]
    assert {"php8.5-cli", "php8.5-mysql", "php8.5-mbstring", "php8.5-curl", "php8.5-xml"} <= set(fpm)
    assert "libapache2-mod-php" in debian.packages("direct", certificate="letsencrypt")
    assert {"proxy_fcgi", "setenvif"} <= set(debian.apache_modules("lan", php_fpm="8.5"))
    assert "proxy_fcgi" not in debian.apache_modules("lan")
    assert debian.php_fpm_version("8.5") == "8.5" and debian.php_fpm_version("8.5; reboot") == "" and debian.php_fpm_version("") == ""
    plan, _p, _w = _plan({"mode": "lan"}, {"php_fpm": "8.4"})
    assert plan["php_fpm"] == "8.4" and "php8.4-mysql" in plan["packages"] and "proxy_fcgi" in plan["modules"]


def test_the_plan_knows_whose_firewall_it_is_and_whether_there_is_a_frontend() -> None:
    access = {"mode": "vps", "host_name": "media.example.org", "vps_addresses": ["203.0.113.10"], "home_address": "198.51.100.7"}
    foreign, _p, _w = _plan(access, {"ufw_active": "1"})
    assert foreign["firewall"]["enable"] is False
    assert foreign["firewall"]["rules"] == ["allow proto tcp from 203.0.113.10 to any port 443 comment tryhackx-media"]
    # The firewall this installer switched on: the rules that keep the machine reachable are still ours to write.
    ours, _p, _w = _plan(access, {"ufw_active": "1", "ufw_enabled_by_installer": "1"})
    assert ours["firewall"]["enable"] is False and "allow from 192.168.1.0/24 comment tryhackx-media-reach" in ours["firewall"]["rules"]
    untouched, _p, _w = _plan(access, firewall={"manage": False})
    assert untouched["firewall"]["manage"] is False and untouched["firewall"]["rules"] == [] and "ufw" not in untouched["packages"]

    assert _plan({"mode": "local"}, {"has_build": "0"})[1] == ["plan.no_build"]
    building, problems, _w = _plan({"mode": "local"}, {"has_build": "0"}, options={"build_frontend": True})
    assert problems == [] and building["build_frontend"] is True and {"nodejs", "npm"} <= set(building["packages"])
    # A package that carries the build never pulls Node in, whatever the option says.
    packaged, _p, _w = _plan({"mode": "local"}, options={"build_frontend": True})
    assert packaged["build_frontend"] is False and "npm" not in packaged["packages"]


def test_a_clone_is_built_every_time_even_when_a_build_lies_in_it() -> None:
    # A build left in a clone (by an earlier run, or by hand) is the interface of an older pull.
    clone = {"has_build": "1", "has_sources": "1"}
    building, problems, warnings = _plan({"mode": "local"}, clone, options={"build_frontend": True})
    assert problems == [] and building["build_frontend"] is True and {"nodejs", "npm"} <= set(building["packages"])
    assert "plan.stale_build" not in warnings
    # An answers file that does not ask for the build: installed as it is, and said so.
    kept, problems, warnings = _plan({"mode": "local"}, clone)
    assert problems == [] and kept["build_frontend"] is False and "plan.stale_build" in warnings
    # Node and npm already there - NodeSource's nodejs carries npm and conflicts with Debian's package.
    with_node, _p, _w = _plan({"mode": "local"}, {**clone, "has_node": "1"}, options={"build_frontend": True})
    assert with_node["build_frontend"] is True and not {"nodejs", "npm"} & set(with_node["packages"])


def test_an_installation_made_by_hand_is_read_not_guessed_at() -> None:
    assert debian.infer_access({"base_url": "https://media.example.org/", "proxy_trusted": "203.0.113.10, 2001:db8::10"}) == {
        "mode": "vps", "host_name": "media.example.org", "vps_addresses": ["203.0.113.10", "2001:db8::10"], "inferred": True}
    assert debian.infer_access({"base_url": "https://media.example.org/"})["mode"] == "direct"
    assert debian.infer_access({"require_https": False})["mode"] == "lan"
    assert debian.infer_access({})["mode"] == "local"
