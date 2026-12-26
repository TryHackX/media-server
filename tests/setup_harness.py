"""Shared by the tests of the installers' helper."""
from __future__ import annotations

import argparse
from pathlib import Path

from installer.setup_helper import apacheconf
from scripts import install

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WAMP_EXAMPLE = PROJECT_ROOT / "deploy" / "apache" / "media-next-stage-wamp.conf.example"


def _generated_config(tmp_path: Path, **overrides: object) -> str:
    """A configuration exactly as ``scripts/install.py`` writes it."""
    (tmp_path / "music").mkdir(exist_ok=True)
    (tmp_path / "films").mkdir(exist_ok=True)
    args = argparse.Namespace(
        port=8765, db_host="127.0.0.1", db_port=3306, db_name="media_server", db_user="media_server",
        ffmpeg_path="ffmpeg", base_url=None, proxy_trusted=None, no_title_lookup=False,
    )
    for key, value in overrides.items():
        setattr(args, key, value)
    return install._build_config(
        args, {"music": tmp_path / "music", "films": tmp_path / "films"}, "database-secret-value",
        tmp_path / "runtime" / "thumbnails", tmp_path / "runtime" / "subtitles",
    )


HAND_EDITED_TAIL = """
# Poczta — dopisane ręcznie przez właściciela.
[mail]
host = "smtp.example.org"
port = 587
password = "mail-secret-value"   # nie ruszać

[session]
name = "MOJASESJA"
"""


def _render(**overrides: object) -> str:
    conf = apacheconf.WampConf(**{"root": r"C:\TryHackX\MediaServer", **overrides})  # type: ignore[arg-type]
    return apacheconf.render_wamp_conf(WAMP_EXAMPLE.read_text(encoding="utf-8"), conf)


CERTS = {"certificate_file": r"C:\TryHackX\MediaServer\config\origin\origin-cert.pem",
         "certificate_key_file": r"C:\TryHackX\MediaServer\config\origin\origin-key.pem"}
STOCK_VHOSTS = """# Virtual Hosts
#
<VirtualHost _default_:80>
  ServerName localhost
  ServerAlias localhost
  DocumentRoot "${INSTALL_DIR}/www"
  <Directory "${INSTALL_DIR}/www/">
    Options +Indexes +Includes +FollowSymLinks +MultiViews
    AllowOverride All
    Require local
  </Directory>
</VirtualHost>

<VirtualHost *:80>
  ServerName shop.localhost
  DocumentRoot "c:/wamp64/www/shop"
</VirtualHost>
""".replace("\n", "\r\n")
SECURE_HOST = """
<VirtualHost _default_:443>
    ServerName old.example.org
    DocumentRoot "C:/somewhere"
    SSLEngine on
</VirtualHost>
""".replace("\n", "\r\n")
HTTPD_CONF = """ServerRoot "${SRVROOT}"
Listen 0.0.0.0:80
Listen [::0]:80
LoadModule alias_module modules/mod_alias.so
#LoadModule headers_module modules/mod_headers.so
  # LoadModule proxy_module modules/mod_proxy.so
#LoadModule ssl_module modules/mod_ssl.so
LoadModule ssl_module modules/mod_ssl.so
#LoadModule php_module "${INSTALL_DIR}/bin/php/php8.2.0/php8apache2_4.dll"
"""
