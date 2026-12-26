"""The packages and the Apache modules one installation needs."""
from __future__ import annotations

import re

from ..apacheconf import required_modules
from .layout import _need_mode

# What the code needs, read from the code:
#   python3, python3-venv       scripts/install.py builds a private environment (pyproject: >= 3.11)
#   apache2, libapache2-mod-php the bridge is one PHP file served by Apache
#   php-cli                     /usr/bin/php: the digest unit and `account-create` (password_hash)
#   php-mysql                   PDO (pdo_mysql) — every query of the bridge
#   php-mbstring                mb_* in every catalogue and sign-in path
#   php-curl                    curl_* in calls to the transfer service and to CAPTCHA providers
#   php-xml                     XMLReader in the XSPF playlist import
#   mariadb-server, -client     the one database; the client is how root creates it
#   ffmpeg                      thumbnails, durations, subtitles, the compatibility stream
#   curl                        the smoke test of scripts/release-debian.sh and of the installer
#   openssl                     the home server's certificate
# (openssl, iconv, ctype, json, session and hash are part of PHP's own packages on Debian.)
BASE_PACKAGES = (
    "python3", "python3-venv", "apache2", "libapache2-mod-php", "php-cli", "php-mysql", "php-mbstring",
    "php-curl", "php-xml", "mariadb-server", "mariadb-client", "ffmpeg", "curl", "openssl", "ca-certificates",
)
PHP_EXTENSIONS = ("pdo_mysql", "mbstring", "curl", "xmlreader", "openssl")
_PHP_VERSION = re.compile(r"[0-9]\.[0-9]{1,2}")


def php_fpm_version(value: object) -> str:
    """The PHP version an Apache already serves through PHP-FPM ("8.4"), or ''."""
    text = str(value or "").strip()
    return text if _PHP_VERSION.fullmatch(text) else ""


def packages(
    mode: str,
    *,
    certificate: str = "",
    fail2ban: bool = False,
    manage_firewall: bool = True,
    build_frontend: bool = False,
    php_fpm: str = "",
) -> list[str]:
    """The apt packages one installation needs.

    An Apache that hands PHP to PHP-FPM keeps doing so, and gets the extensions of that PHP version:
    ``libapache2-mod-php`` would switch the whole server to prefork.
    """
    _need_mode(mode)
    wanted = list(BASE_PACKAGES)
    version = php_fpm_version(php_fpm)
    if version:
        wanted = [
            f"php{version}-{name.removeprefix('php-')}" if name.startswith("php-") else name
            for name in wanted
            if name != "libapache2-mod-php"
        ]
    if mode == "direct" and certificate == "letsencrypt":
        wanted.append("certbot")
    if manage_firewall and mode != "local":
        wanted.append("ufw")
    if fail2ban and mode == "direct":
        wanted.append("fail2ban")
    if mode == "vps":
        # scp and ssh, for carrying the bundle to the VPS.
        wanted.append("openssh-client")
    if build_frontend:
        wanted += ["nodejs", "npm"]
    return wanted


def apache_modules(mode: str, *, php_fpm: str = "") -> list[str]:
    """Names for ``a2enmod``.

    Behind PHP-FPM ``proxy_fcgi`` too: without it Apache would serve the bridge's source as a file.
    """
    _need_mode(mode)
    names = [name.removesuffix("_module") for name in required_modules(mode)]
    # Compression of the site's own files; Debian has both on, unless somebody switched them off.
    names += ["deflate", "filter"]
    if php_fpm_version(php_fpm):
        names += [name for name in ("proxy_fcgi", "setenvif") if name not in names]
    return names
