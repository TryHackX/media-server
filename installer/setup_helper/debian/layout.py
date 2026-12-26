"""Where everything stands on Debian: the same paths as in scripts/release-debian.sh and deploy/systemd/*."""
from __future__ import annotations

from ..apacheconf import MODES, ApacheConfError
from ..texts import say
from ..vpsbundle import SCRIPT_MARKER, SITE_NAME

MARKER_TEXT = SCRIPT_MARKER
MARKER_LINE = "# " + MARKER_TEXT
PREFIX = "/opt/tryhackx-media-server"
CURRENT = f"{PREFIX}/current"
CONFIG_DIR = "/etc/tryhackx-media-server"
CONFIG = f"{CONFIG_DIR}/config.local.toml"
MIGRATE_CONFIG = f"{CONFIG_DIR}/config.migrate.toml"
STATE_FILE = f"{CONFIG_DIR}/installer.json"
ORIGIN_CERT = f"{CONFIG_DIR}/origin/origin-cert.pem"
ORIGIN_KEY = f"{CONFIG_DIR}/origin/origin-key.pem"
SELF_CERT = f"{CONFIG_DIR}/tls/selfsigned-cert.pem"
SELF_KEY = f"{CONFIG_DIR}/tls/selfsigned-key.pem"
BUNDLE_DIR = f"{CONFIG_DIR}/vps-bundle"
STATE_DIR = "/var/lib/tryhackx-media-server"
LOG_DIR = "/var/log/tryhackx-media-server"
CACHE_DIR = "/var/cache/tryhackx-media-server"
BACKUP_ROOT = "/var/backups/tryhackx-media-server"
ACME_WEBROOT = "/var/www/tryhackx-media"
SITES_AVAILABLE = "/etc/apache2/sites-available"
HTTP_SITE = SITE_NAME
HTTPS_SITE = f"{SITE_NAME}-ssl"
SYSTEMD_DIR = "/etc/systemd/system"
SERVICE = "tryhackx-media-transfer"
UNITS = (
    "tryhackx-media-transfer.service",
    "tryhackx-media-maintenance.service",
    "tryhackx-media-maintenance.timer",
    "tryhackx-media-digest.service",
    "tryhackx-media-digest.timer",
)
TIMERS = ("tryhackx-media-maintenance.timer", "tryhackx-media-digest.timer")
FAIL2BAN_FILTER = "/etc/fail2ban/filter.d/tryhackx-media-auth.conf"
FAIL2BAN_JAIL = "/etc/fail2ban/jail.d/tryhackx-media.conf"
RENEW_HOOK = "/etc/letsencrypt/renewal-hooks/deploy/tryhackx-media-reload.sh"
SERVICE_USER = "www-data"
FIREWALL_COMMENT = "tryhackx-media"
# The rules that keep the machine reachable, marked apart: an uninstall that leaves ufw on must leave them too.
FIREWALL_REACH_COMMENT = "tryhackx-media-reach"
# A DHCP client listens on these, and ufw's own before.rules let the server's replies in.
DHCP_CLIENT_PORTS = frozenset({"68/udp", "546/udp"})
LETTERS = {"direct": "S", "vps": "P", "lan": "D", "local": "C"}
# Where a media folder cannot live, and why (``folder.<reason>``): the units run with ProtectHome and PrivateTmp and do not see these places.
FORBIDDEN_FOLDERS: dict[str, tuple[str, ...]] = {
    "home": ("/home", "/root", "/run/user"),
    "tmp": ("/tmp", "/var/tmp"),
    # Everything an uninstall may delete as a whole: media can never lie inside any of it.
    "own": (PREFIX, CONFIG_DIR, STATE_DIR, LOG_DIR, CACHE_DIR, BACKUP_ROOT, ACME_WEBROOT),
    "system": ("/proc", "/sys", "/dev", "/run", "/etc", "/boot", "/bin", "/sbin", "/lib", "/lib64", "/usr",
               "/var/lib", "/var/log", "/var/cache", "/var/www"),
}


def _need_mode(mode: str) -> None:
    if mode not in MODES:
        raise ApacheConfError(say("Nieznany tryb dostępu: {mode}", mode=mode))


def marked(text: str) -> str:
    """A system file as this installer writes it: LF, and the marker where a reader of the format allows it."""
    body = text.replace("\r\n", "\n").replace("\r", "\n")
    if not body.endswith("\n"):
        body += "\n"
    if MARKER_TEXT in body:
        return body
    if body.startswith("#!"):
        first, _newline, rest = body.partition("\n")
        return f"{first}\n{MARKER_LINE}\n{rest}"
    return f"{MARKER_LINE}\n{body}"


RENEW_HOOK_TEXT = (
    "#!/bin/sh\n"
    f"{MARKER_LINE}\n"
    "# Po każdym odnowieniu certyfikatu Let's Encrypt Apache musi wczytać go od nowa.\n"
    "systemctl reload apache2\n"
)
