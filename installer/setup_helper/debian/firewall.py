"""The home network and the ``ufw`` rules of each way of access."""
from __future__ import annotations

import ipaddress
import re
from collections.abc import Sequence

from ..apacheconf import ApacheConfError, normalise_addresses
from ..texts import say
from .layout import FIREWALL_COMMENT, FIREWALL_REACH_COMMENT, _need_mode

# The private address space as named, not whatever a library calls "not global": that covers documentation ranges and carrier-grade NAT too.
_HOME_SPACE = tuple(ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


def lan_networks(cidrs: Sequence[str]) -> list[str]:
    """The home networks among interface addresses (``192.168.1.20/24``).

    The subnet of a public address, as on a VPS, is never one.
    """
    result: list[str] = []
    for value in cidrs:
        try:
            interface = ipaddress.ip_interface(value.strip())
        except ValueError:
            continue
        network = interface.network
        if network.prefixlen == 0:
            continue
        if not any(interface.ip.version == space.version and interface.ip in space for space in _HOME_SPACE):
            continue
        text = str(network)
        if text not in result:
            result.append(text)
    return result


def _inside(address: str, networks: Sequence[str]) -> bool:
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(parsed.version == net.version and parsed in net for net in map(ipaddress.ip_network, networks))


# What `ufw status` prints instead of a port for the profiles Debian's web servers bring along.
_UFW_HTTPS_PROFILES = frozenset({"apache full", "apache secure", "www full", "www secure", "nginx full", "nginx https"})


def ufw_opens_https(status: str) -> bool:
    """Whether a rule in ``ufw status`` lets anybody reach port 443. In doubt it does."""
    for line in status.splitlines():
        rule = re.match(r"(?P<to>\S.*?)\s+(?:ALLOW|LIMIT)(?:\s+IN)?\s+Anywhere\b", line)
        if rule is None:
            continue
        target = re.sub(r"\s+on \S+$", "", rule["to"].replace("(v6)", "").strip()).lower()
        if target in _UFW_HTTPS_PROFILES or target.startswith("anywhere"):
            return True
        ports, _slash, protocol = target.split()[-1].partition("/")
        if protocol not in {"", "tcp"}:
            continue
        for entry in ports.split(","):
            first, _colon, last = entry.partition(":")
            if first.isdigit() and int(first) <= 443 <= int(last if last.isdigit() else first):
                return True
    return False


def other_ufw_rules(added: str) -> list[str]:
    """The rules in ``ufw show added`` that this installer did not write, without their comments."""
    rules = []
    for line in added.splitlines():
        rule, _comment, comment = line.partition(" comment ")
        if rule.startswith("ufw ") and not comment.strip("'\"").startswith(FIREWALL_COMMENT):
            rules.append(_ufw_words(rule.split()[1:]))
    return rules


def _ufw_words(rule: Sequence[str]) -> str:
    """A rule the way ``ufw show added`` spells it: the protocol last."""
    words = list(rule)
    if "proto" in words:
        at = words.index("proto")
        words = words[:at] + words[at + 2:] + words[at:at + 2]
    return " ".join(words)


def _chains(ruleset: str) -> dict[str, dict[str, list[str]]]:
    """``nft list ruleset`` as table -> chain -> lines."""
    tables: dict[str, dict[str, list[str]]] = {}
    table: dict[str, list[str]] = {}
    chain: list[str] | None = None
    for raw in ruleset.splitlines():
        line = raw.strip()
        if opened := re.fullmatch(r"table (\S+ \S+) \{", line):
            table, chain = tables.setdefault(opened[1], {}), None
        elif opened := re.fullmatch(r"chain (\S+) \{", line):
            chain = table.setdefault(opened[1], [])
        elif line == "}" or line.endswith(" {"):
            chain = None
        elif chain is not None:
            chain.append(line)
    return tables


def filters_input(ruleset: str) -> bool:
    """Whether an nftables rule set keeps anybody out of this machine.

    Docker, libvirt and fail2ban load chains too, but only forward, translate or ban single addresses.
    A ufw switched off leaves its chains loaded until the next start.
    """
    def blocks(chains: dict[str, list[str]], name: str, seen: frozenset[str]) -> bool:
        if name in seen or name.startswith(("DOCKER", "LIBVIRT_", "f2b-", "ufw-", "ufw6-")):
            return False
        for line in chains.get(name, []):
            if re.search(r"\b(?:docker0|br-|virbr)", line):
                continue
            rule = re.sub(r'"[^"]*"', "", line)
            # The word alone: "jump ufw-reject-input" rejects nothing itself.
            if re.search(r"(?<![\w-])(?:drop|reject)(?![\w-])", rule):
                return True
            onward = re.search(r"\b(?:jump|goto) (\S+)", rule)
            if onward and blocks(chains, onward[1], seen | {name}):
                return True
        return False

    return any(
        blocks(chains, name, frozenset())
        for table, chains in _chains(ruleset).items() if not table.endswith(" f2b-table")
        for name, lines in chains.items() if lines and re.search(r"\bhook (?:input|prerouting)\b", lines[0])
    )


def has_docker(ruleset: str) -> bool:
    return any(name.startswith("DOCKER") for chains in _chains(ruleset).values() for name in chains)


def firewall_rules(
    *,
    mode: str,
    vps_addresses: Sequence[str] = (),
    allow_lan: bool = False,
    lan_subnets: Sequence[str] = (),
    ssh_ports: Sequence[int] = (22,),
    ssh_client: str = "",
    ufw_active: bool = False,
    trust_lan: bool = True,
    extra_ports: Sequence[str] = (),
    ssh_peers: Sequence[str] = (),
) -> list[list[str]]:
    """The ``ufw`` rules of one way of access, each as the arguments of one ``ufw`` call.

    The application's rules are as narrow as the mode allows. The ones that keep the machine reachable (SSH, a home network) are
    added only when this installer switches the firewall on.
    """
    _need_mode(mode)
    if mode == "local":
        return []
    subnets = list(dict.fromkeys(lan_subnets))
    ports = sorted({int(port) for port in ssh_ports if 1 <= int(port) <= 65535}) or [22]
    # Only an address the firewall can take: `who am i` also says "(:0)" or a host name.
    ssh_client = usable_address(ssh_client)
    # Without a terminal under sudo the session names no client; whoever is connected over SSH now stands in for it.
    clients = [ssh_client] if ssh_client else list(dict.fromkeys(filter(None, map(usable_address, ssh_peers))))
    reach: list[list[str]] = []
    rules: list[list[str]] = []
    trusted_lan = False

    if not ufw_active:
        if mode == "direct":
            reach += [["allow", f"{port}/tcp"] for port in ports]
        else:
            if trust_lan and subnets:
                reach += [["allow", "from", subnet] for subnet in subnets]
                trusted_lan = True
            else:
                reach += [
                    ["allow", "proto", "tcp", "from", subnet, "to", "any", "port", str(port)]
                    for subnet in subnets for port in ports
                ]
            outside = [client for client in clients if not _inside(client, subnets)]
            if outside:
                # The session this is running in comes from outside the home network.
                reach += [
                    ["allow", "proto", "tcp", "from", client, "to", "any", "port", str(port)]
                    for client in outside for port in ports
                ]
            elif not subnets and not clients:
                # Nothing is known about where the administrator comes from: never lock them out.
                reach += [["allow", f"{port}/tcp"] for port in ports]

    if mode == "direct":
        rules += [["allow", "80/tcp"], ["allow", "443/tcp"]]
    elif mode == "vps":
        addresses = normalise_addresses(vps_addresses)
        if not addresses:
            raise ApacheConfError(say("Tryb przez VPS wymaga co najmniej jednego adresu VPS"))
        rules += [["allow", "proto", "tcp", "from", address, "to", "any", "port", "443"] for address in addresses]
        if allow_lan and not trusted_lan:
            rules += [["allow", "proto", "tcp", "from", subnet, "to", "any", "port", "443"] for subnet in subnets]
    elif mode == "lan" and not trusted_lan:
        rules += [["allow", "proto", "tcp", "from", subnet, "to", "any", "port", "80"] for subnet in subnets]

    for entry in extra_ports:
        port, _slash, protocol = entry.partition("/")
        if mode == "direct":
            rules.append(["allow", f"{port}/{protocol}"])
        elif not trusted_lan:
            rules += [["allow", "proto", protocol, "from", subnet, "to", "any", "port", port] for subnet in subnets]

    kept: list[list[str]] = []
    unique: list[list[str]] = []
    for rule in reach:
        if rule not in kept:
            kept.append(rule)
    for rule in rules:
        if rule not in unique and rule not in kept:
            unique.append(rule)
    return ([[*rule, "comment", FIREWALL_REACH_COMMENT] for rule in kept]
            + [[*rule, "comment", FIREWALL_COMMENT] for rule in unique])


def usable_address(value: str) -> str:
    """``value`` when the firewall can take it as a source address (IPv4 or IPv6, zone id dropped), else ''."""
    candidate = str(value or "").strip().strip("[]")
    candidate = candidate.split("%", 1)[0]
    try:
        parsed = ipaddress.ip_address(candidate)
    except ValueError:
        return ""
    # An IPv4 client on a dual-stack socket shows up as ::ffff:a.b.c.d; ufw's rule is for a.b.c.d.
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return str(parsed.ipv4_mapped)
    return str(parsed)
