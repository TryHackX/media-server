"""Folders, an installation that is already there, and the plan of a run."""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..answers import Problem, check_folder_path, nesting_problems, problem
from ..flat import flag
from ..vpsbundle import home_reach
from .database import migrate_user
from .firewall import _inside, _ufw_words, firewall_rules, lan_networks, usable_address
from .layout import (
    DHCP_CLIENT_PORTS,
    FORBIDDEN_FOLDERS,
    HTTP_SITE,
    HTTPS_SITE,
    LETTERS,
    ORIGIN_CERT,
    ORIGIN_KEY,
    SELF_CERT,
    SELF_KEY,
    _need_mode,
)
from .packages import apache_modules, packages, php_fpm_version


def guess_kind(path: str, identifier: str = "") -> str:
    """A first guess from a folder's name; the person confirms it."""
    name = (path.rstrip("/").rsplit("/", 1)[-1] + " " + identifier).lower()
    if re.search(r"muzy|music|audio|mp3|flac|album", name):
        return "music"
    if re.search(r"film|movie|video|wideo|serial|series|kino", name):
        return "movies"
    return "mixed"


def folder_problems(
    path: str, others: Sequence[str] = (), *, exists: Callable[[str], bool] = os.path.isdir, sysroot: str = ""
) -> tuple[str, list[Problem]]:
    """One media folder, checked the way the service will meet it."""
    clean, problems = check_folder_path(path, FORBIDDEN_FOLDERS)
    if problems:
        return clean, problems
    if not exists(clean):
        return clean, [problem("folder.missing", clean)]
    return clean, nesting_problems([*others, clean]) or linked_folder_problems([*others, clean], sysroot)


def linked_folder_problems(paths: Sequence[str], sysroot: str = "") -> list[Problem]:
    """Folders that are links into a place the service cannot see, or two ways to one folder. ``sysroot`` stands for ``/`` in the tests."""
    problems: list[Problem] = []
    real: list[str] = []
    root = os.path.realpath(sysroot) if sysroot else ""
    for path in paths:
        target = os.path.realpath(sysroot + path)
        if root and target.startswith(root):
            target = target[len(root):]
        target = target.replace(os.sep, "/") if os.sep in target and target[:1] in {"/", os.sep} else path
        if target != path:
            _clean, found = check_folder_path(target, FORBIDDEN_FOLDERS)
            if found:
                problems.append(problem("folder.link", path, target))
        real.append(target)
    if real != list(paths):
        problems += nesting_problems(real)
    return problems


def infer_access(summary: Mapping[str, Any]) -> dict[str, Any]:
    """For an installation set up by hand: what its configuration says about how it is reached."""
    access: dict[str, Any] = {"mode": "local", "host_name": "", "vps_addresses": [], "inferred": True}
    base = str(summary.get("base_url") or "")
    match = re.match(r"^https?://([^/:]+)", base)
    if match:
        access["host_name"] = match.group(1)
    trusted = str(summary.get("proxy_trusted") or "")
    if trusted:
        access["mode"] = "vps"
        access["vps_addresses"] = [entry for entry in re.split(r"[\s,]+", trusted) if entry]
    elif summary.get("require_https") is False:
        access["mode"] = "lan"
    elif base.startswith("https://"):
        access["mode"] = "direct"
    return access


def access_values(mode: str, host_name: str, vps_addresses: Sequence[str]) -> dict[str, Any]:
    """What a shape means for the private configuration (the three keys the bridge reads)."""
    _need_mode(mode)
    if mode == "vps":
        return {"base_url": f"https://{host_name}/", "proxy_trusted": ", ".join(vps_addresses), "require_https": True}
    if mode == "direct":
        return {"base_url": f"https://{host_name}/", "proxy_trusted": "", "require_https": True}
    if mode == "lan":
        return {"base_url": "", "proxy_trusted": "", "require_https": False}
    return {"base_url": "", "proxy_trusted": "", "require_https": True}


def plan(answers: Mapping[str, Any], environment: Mapping[str, Any]) -> dict[str, Any]:
    """Everything the installer will do for these answers on this machine, as data. ``environment`` is what the script saw."""
    access = answers["access"]
    mode = access["mode"]
    firewall = answers["firewall"]
    options = answers["options"]
    problems: list[Problem] = []
    warnings: list[Problem] = []

    subnets = list(firewall["lan_subnets"]) or lan_networks(_text_list(environment.get("lan_cidrs")))
    ufw_active = flag(environment.get("ufw_active"))
    # A firewall this installer switched on is still ours to change.
    foreign_firewall = ufw_active and not flag(environment.get("ufw_enabled_by_installer"))
    manage = bool(firewall["manage"]) and mode != "local"
    # Another firewall already filters this machine: ufw on top of it would add a second "drop everything else". It stays the owner's,
    # and the plan says which ports to open in it.
    other_firewall = "" if ufw_active else str(environment.get("foreign_firewall") or "").strip()
    if manage and other_firewall:
        manage = False
        if mode == "vps":
            warnings.append(problem("plan.firewall_foreign_vps", other_firewall, ", ".join(access["vps_addresses"])))
        elif mode == "lan":
            warnings.append(problem("plan.firewall_foreign_lan", other_firewall))
        else:
            warnings.append(problem("plan.firewall_foreign_direct", other_firewall))
    rules: list[list[str]] = []
    if manage:
        if mode in {"lan", "vps"} and not subnets and (mode == "lan" or access["allow_lan"]):
            problems.append(problem("plan.lan_unknown"))
        ssh_ports = [int(port) for port in _text_list(environment.get("ssh_ports")) if str(port).isdigit()]
        ssh_peers = _text_list(environment.get("ssh_peers"))
        # Without a VPS address there is no rule to write yet; the answers are refused for that elsewhere.
        if mode != "vps" or access["vps_addresses"]:
            rules = firewall_rules(
                mode=mode,
                vps_addresses=access["vps_addresses"],
                allow_lan=bool(access["allow_lan"]),
                lan_subnets=subnets,
                ssh_ports=ssh_ports or [22],
                ssh_client=str(environment.get("ssh_client") or ""),
                ufw_active=foreign_firewall,
                trust_lan=bool(firewall["trust_lan"]),
                extra_ports=firewall["extra_ports"],
                ssh_peers=ssh_peers,
            )
        if not ufw_active:
            # Switching the firewall on closes whatever else answers the network, except from a trusted home network.
            lan_only = mode in {"lan", "vps"} and bool(subnets) and bool(firewall["trust_lan"])
            extra = set(firewall["extra_ports"])
            for listener in _text_list(environment.get("listeners")):
                if listener in extra or listener in DHCP_CLIENT_PORTS:
                    continue
                warnings.append(problem("plan.listener_lan_only" if lan_only else "plan.listener_closed", listener))
        if not foreign_firewall and mode in {"lan", "vps"} and subnets:
            client = str(environment.get("ssh_client") or "").strip()
            peers = [address for address in dict.fromkeys(map(usable_address, ssh_peers)) if address]
            if client and not usable_address(client):
                # `who am i` named no address (a local console, tmux, mosh), so say what the firewall will allow.
                warnings.append(problem("plan.ssh_client_unknown", client, ", ".join(subnets)))
            elif usable_address(client) and not _inside(usable_address(client), subnets):
                warnings.append(problem("plan.ssh_client_only", usable_address(client)))
            elif not client and [peer for peer in peers if not _inside(peer, subnets)]:
                outside = [peer for peer in peers if not _inside(peer, subnets)]
                warnings.append(problem("plan.ssh_peers", ", ".join(outside)))
    # A tunnel between the two machines makes such an address right; most often it is the wrong one.
    reach = home_reach(str(access["home_address"])) if mode == "vps" else ""
    if reach:
        warnings.append(problem("plan.home_cgnat" if reach == "cgnat" else "plan.home_private", access["home_address"]))
    if flag(environment.get("docker")) and mode != "local" and (manage or ufw_active):
        warnings.append(problem("plan.docker"))
    # A rule the owner added is not added again: ufw would put our comment on it, and our next change would delete it.
    theirs = set(_text_lines(environment.get("ufw_rules")))
    already = [" ".join(rule) for rule in rules if _ufw_words(rule[:rule.index("comment")]) in theirs]
    rules = [rule for rule in rules if " ".join(rule) not in already]

    other_https = _text_list(environment.get("https_sites"))
    # Switched off by an earlier run: they are not among the enabled ones above, and still in the way.
    disabled_before = _text_list(environment.get("disabled_sites"))
    disable_sites: list[str] = []
    if mode == "vps" and other_https:
        # The home host answers under a neutral name, so ours must be the first 443 host Apache reads.
        if access["disable_existing_https"]:
            disable_sites += other_https
        else:
            problems.append(problem("plan.https_conflict", ", ".join(other_https)))
    if mode == "vps":
        disable_sites += [site for site in disabled_before if site != "000-default" and site not in disable_sites]
    if mode in {"lan", "local"}:
        # Debian's default site answers every request made by address. Always on the list: on a fresh machine it arrives with apache2.
        disable_sites.append("000-default")
        # Somebody's own site on port 80, read before ours, answers http://<address>/ instead. Not ours to switch off, but said.
        for name in _text_list(environment.get("http_sites")):
            if name < HTTP_SITE:
                warnings.append(problem("plan.http_site_first", name))

    has_build = flag(environment.get("has_build"))
    has_sources = flag(environment.get("has_sources"))
    # A clone is built from its sources every time: a build left in it is the interface of an older pull.
    build_frontend = bool(options["build_frontend"]) and (has_sources or not has_build)
    if not has_build and not build_frontend:
        problems.append(problem("plan.no_build"))
    elif has_sources and not build_frontend:
        warnings.append(problem("plan.stale_build"))

    certificate = {"kind": access["certificate"], "file": "", "key": ""}
    if mode == "vps":
        certificate.update(file=ORIGIN_CERT, key=ORIGIN_KEY)
    elif mode == "direct":
        host = access["host_name"]
        if access["certificate"] == "letsencrypt":
            certificate.update(
                file=f"/etc/letsencrypt/live/{host}/fullchain.pem", key=f"/etc/letsencrypt/live/{host}/privkey.pem"
            )
        elif access["certificate"] == "selfsigned":
            certificate.update(file=SELF_CERT, key=SELF_KEY)
        else:
            certificate.update(file=access["certificate_file"], key=access["key_file"])

    lan_address = str(environment.get("lan_address") or "")
    addresses: list[dict[str, str]] = []
    if mode == "local":
        addresses.append({"kind": "local", "url": "http://localhost/"})
    elif mode == "lan":
        addresses.append({"kind": "lan", "url": f"http://{lan_address or 'ADRES-W-SIECI-DOMOWEJ'}/"})
        addresses.append({"kind": "local", "url": "http://localhost/"})
    else:
        addresses.append({"kind": "public", "url": f"https://{access['host_name']}/"})
        if mode == "vps" and access["allow_lan"] and lan_address:
            addresses.append({"kind": "lan_secure", "url": f"https://{lan_address}/"})

    sites = [HTTP_SITE, HTTPS_SITE] if mode == "direct" else [HTTPS_SITE] if mode == "vps" else [HTTP_SITE]
    php_fpm = php_fpm_version(environment.get("php_fpm"))
    return {
        "mode": mode,
        "letter": LETTERS[mode],
        "packages": packages(
            mode,
            certificate=access["certificate"],
            fail2ban=bool(options["fail2ban"]),
            manage_firewall=manage,
            # Node and npm already there are used as they are: NodeSource's nodejs carries npm and conflicts with Debian's.
            build_frontend=build_frontend and not flag(environment.get("has_node")),
            php_fpm=php_fpm,
        ),
        "php_fpm": php_fpm,
        "modules": apache_modules(mode, php_fpm=php_fpm),
        "config": access_values(mode, access["host_name"], access["vps_addresses"]),
        "sites": sites,
        "retired_sites": [site for site in (HTTP_SITE, HTTPS_SITE) if site not in sites],
        "disable_sites": disable_sites,
        "certificate": certificate,
        "firewall": {
            "manage": manage,
            "enable": manage and not ufw_active,
            "rules": [" ".join(rule) for rule in rules],
            "already": [rule.partition(" comment ")[0] for rule in already],
            "subnets": subnets,
        },
        "fail2ban": bool(options["fail2ban"]) and mode == "direct",
        "build_frontend": build_frontend,
        "addresses": addresses,
        "migrate_user": migrate_user(answers["database"]["user"]),
        "problems": problems,
        "warnings": warnings,
    }


def _text_lines(value: object) -> list[str]:
    return [str(item) for item in value if str(item)] if isinstance(value, Sequence) and not isinstance(value, str) else []


def _text_list(value: object) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [part for part in re.split(r"[\s,]+", value.strip()) if part]
    if isinstance(value, Sequence):
        return [str(item) for item in value if str(item)]
    return []
