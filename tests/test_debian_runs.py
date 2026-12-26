"""``install-debian.sh`` against a stand-in machine: install, change, undo on failure, resume, rotate, uninstall."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
from debian_harness import (
    ANSWERS,
    ENTRY,
    EXAMPLES,
    INSTALLER,
    MUTATING,
    NFT_DOCKER,
    NFT_FAIL2BAN,
    NFT_OWN_RULES,
    NFT_STOCK,
    PASSWORD,
    PROJECT_ROOT,
    STUBS,
    VPS_ACCESS,
    Machine,
    _answers,
    _openssl,
    _plan,
    _real_certificate,
    _said,
    _setup_script,
)

from installer.setup_helper import answers, debian, vpsbundle
from installer.setup_helper import cli as helper_cli

pytestmark = pytest.mark.slow


def _install(
    machine: Machine, shape: str, *arguments: str, env: dict[str, str] | None = None, password: bool = True
) -> subprocess.CompletedProcess[str]:
    given = {"TRYHACKX_ADMIN_PASSWORD": PASSWORD} if password else {}
    return machine.install(*arguments, "--answers", ANSWERS[shape].as_posix(), env={**given, **(env or {})})


def test_an_uninstall_names_what_it_leaves_behind(tmp_path: Path) -> None:
    # What stays is said before the confirmation, with commands that can be typed as given.
    machine = Machine(tmp_path)
    assert _install(machine, "S").returncode == 0
    running = {"THX_STUB_ACTIVE": "apache2 mariadb tryhackx-media-transfer", "THX_STUB_UFW": "active"}
    copy = machine.path("/var/backups/tryhackx-media-server/database/media_server-20260101-000000.sql.gz")
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(b"stand-in")
    removed = machine.install("--uninstall", "--answers", _answers(machine, "uninstall.toml", 'flow = "uninstall"\n\n[uninstall]\nremove_data = true\n'), env=running)
    assert removed.returncode == 0, _said(removed)
    # The copies of the database hold the accounts and the history: they go only when they are asked for by name.
    assert copy.exists() and [path.name for path in copy.parents[1].iterdir()] == ["database"]
    assert "Zostają kopie bazy (1) z kontami i historią: /var/backups/tryhackx-media-server/database" in removed.stdout
    assert "Zostają foldery: /etc/tryhackx-media-server" in removed.stdout
    summary = removed.stdout[: removed.stdout.index("Co zostanie usunięte") + 2000]
    assert "Zostaje baza „media_server” razem z kontami media_server i media_server_ddl" in summary
    assert "sudo certbot delete --cert-name media.example.org" in summary and "tę-samą-nazwę" not in removed.stdout
    assert not [line for line in machine.commands if "DROP DATABASE" in line or "DROP USER" in line]


@pytest.mark.parametrize(("machine_env", "other"), [
    ({"THX_STUB_NFT_RULESET": NFT_OWN_RULES}, "nftables"),
    ({"THX_STUB_ACTIVE": "apache2 mariadb firewalld"}, "firewalld"),
    ({"THX_STUB_NFT_RULESET": NFT_STOCK}, ""),
    ({"THX_STUB_NFT_RULESET": NFT_FAIL2BAN}, ""),
], ids=["own-nftables", "firewalld", "debian-stock-nftables", "fail2ban-only"])
def test_a_machine_with_a_firewall_of_its_own_gets_no_ufw(tmp_path: Path, machine_env: dict, other: str) -> None:
    # Debian's stock nftables.conf and fail2ban's table filter nothing.
    machine = Machine(tmp_path)
    result = _install(machine, "S", "--dry-run", password=False, env=machine_env)
    assert result.returncode == 0, _said(result)
    packages_line = next(line for line in result.stdout.splitlines() if "Pakiety Debiana" in line)
    assert ("ufw" in packages_line.split()) is not bool(other)
    assert ("(dry-run) ufw --force enable" in result.stdout) is not bool(other)
    assert (f"ten komputer ma już własną zaporę ({other})" in result.stdout) is bool(other)


def test_an_apache_with_php_fpm_gets_no_php_module(tmp_path: Path) -> None:
    # libapache2-mod-php would switch such a server to prefork.
    machine = Machine(tmp_path)
    conf = machine.path("/etc/apache2/conf-enabled/php8.4-fpm.conf")
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text('<FilesMatch ".+\\.ph(?:ar|p|tml)$">\n</FilesMatch>\n', encoding="utf-8", newline="\n")
    result = _install(machine, "C", env={"THX_STUB_NO_PHP_MODULE": "1"})
    assert result.returncode == 0, _said(result)
    assert "PHP: przez działające PHP-FPM 8.4" in result.stdout
    install = next(line for line in machine.commands if line.startswith("apt-get install"))
    assert "libapache2-mod-php" not in install and "php8.4-mysql" in install and "php-mysql" not in install
    assert "systemctl reload php8.4-fpm" in machine.commands
    assert "a2enmod -q proxy_fcgi" in machine.commands
    assert not [line for line in machine.commands if line.startswith("a2enmod") and " php" in line]
    # Without PHP-FPM the same machine gets its PHP module back, as before.
    other = Machine(tmp_path / "mod-php")
    assert _install(other, "C", env={"THX_STUB_NO_PHP_MODULE": "1"}).returncode == 0
    assert "a2enmod -q php8.4" in other.commands and "systemctl reload php8.4-fpm" not in other.commands


def test_without_a_terminal_ssh_stays_open_for_whoever_is_connected(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    result = _install(machine, "D", "--dry-run", password=False,
                      env={"THX_STUB_NO_TTY": "1", "THX_STUB_SSH_PEERS": "203.0.113.50:51234 [::ffff:192.168.1.7]:40000"})
    assert result.returncode == 0, _said(result)
    assert "(dry-run) ufw allow proto tcp from 203.0.113.50 to any port 22 comment tryhackx-media-reach" in result.stdout
    assert "from 192.168.1.7 " not in result.stdout, "the home network is let in already"
    assert "SSH spoza sieci domowej zostanie otwarte dla adresów połączonych teraz: 203.0.113.50" in result.stdout


def test_a_fail2ban_that_runs_already_is_reloaded_not_restarted(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    result = _install(machine, "S", env={"THX_STUB_ACTIVE": "apache2 mariadb fail2ban"})
    assert result.returncode == 0, _said(result)
    assert "systemctl reload fail2ban" in machine.commands and "systemctl restart fail2ban" not in machine.commands


def test_root_leaves_no_bytecode_in_the_unpacked_package() -> None:
    # The helper started by root leaves no __pycache__ in the unpacked package.
    common = (INSTALLER / "debian" / "lib" / "common.sh").read_text(encoding="utf-8")
    steps = (INSTALLER / "debian" / "lib" / "steps-config.sh").read_text(encoding="utf-8")
    assert '"$PYTHON" -I -B -X utf8 "$THX_INSTALLER/helper.py"' in common, "-I ignores PYTHONDONTWRITEBYTECODE"
    assert 'arguments=(-B "$INSTALL_PY" --config-only' in steps


def test_an_uninstall_where_nothing_was_installed_asks_nothing(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    result = machine.install("--uninstall")
    assert result.returncode == 0, _said(result)
    assert "nie ma czego odinstalować" in result.stdout
    assert machine.mutations() == []


def test_the_vps_script_installs_only_what_is_missing(tmp_path: Path) -> None:
    # On a VPS serving other sites, `apt-get install apache2` would upgrade Apache mid-script.
    machine = Machine(tmp_path)
    script = _setup_script(machine, _real_certificate(machine))
    present = machine.script(script, "--dry-run", env={"THX_STUB_INSTALLED": "apache2 certbot curl openssl ca-certificates"})
    assert present.returncode == 0, _said(present)
    assert "apt-get" not in present.stdout and "Wszystkie sa juz zainstalowane" in present.stdout
    partial = machine.script(script, "--dry-run", env={"THX_STUB_INSTALLED": "apache2 curl openssl ca-certificates"})
    assert "(dry-run) env DEBIAN_FRONTEND=noninteractive apt-get install -y certbot\n" in partial.stdout


def test_a_firewall_already_open_on_443_is_not_described_as_letting_in_the_vps_only(tmp_path: Path) -> None:
    # ufw was on before, with "Apache Full" letting anybody reach 443: the guide must say so.
    machine = Machine(tmp_path)
    result = _install(machine, "P", env={"THX_STUB_UFW": "active", "THX_STUB_UFW_RULES": "Apache Full                ALLOW       Anywhere"})
    assert result.returncode == 0, _said(result)
    guide = machine.read(f"{debian.BUNDLE_DIR}/VPS-GUIDE.pl.md")
    assert "**nie wpuszcza tylko VPS-a**" in guide and "Zaporę (`ufw`) instalator już ustawił" not in guide


def test_a_service_answering_over_udp_is_named_before_the_firewall_closes_it(tmp_path: Path) -> None:
    # A WireGuard on 51820/udp: a firewall switched on by the installer closes it too.
    machine = Machine(tmp_path)
    result = _install(machine, "S", "--dry-run", password=False, env={"THX_STUB_UDP_LISTENERS": "51820"})
    assert result.returncode == 0, _said(result)
    assert "port 51820/udp przestanie być osiągalny" in result.stdout


@pytest.mark.parametrize("shape", ["S", "P", "D", "C"])
def test_a_dry_run_shows_every_change_and_makes_none(tmp_path: Path, shape: str) -> None:
    machine = Machine(tmp_path)
    before = machine.digest()
    # The example file as it is shipped, and no password anywhere: a dry run creates no account.
    result = _install(machine, shape, "--dry-run", password=False)
    transcript = result.stdout
    assert result.returncode == 0, transcript + result.stderr
    assert machine.digest() == before, "tryb próbny nie może zapisać ani jednego pliku"
    assert machine.mutations() == [], "tryb próbny nie może uruchomić ani jednego polecenia zmieniającego system"
    assert "TRYB PRÓBNY" in transcript and "Tryb próbny zakończony: niczego nie zmieniono." in transcript
    assert PASSWORD not in transcript
    for expected in (
        "(dry-run) env DEBIAN_FRONTEND=noninteractive apt-get install -y python3 python3-venv apache2 libapache2-mod-php",
        "(dry-run) MEDIA_SERVER_DB_PASSWORD=******** ", "--config-only --non-interactive",
        "(dry-run) mariadb --protocol=socket   <<< CREATE DATABASE media_server; konta media_server (dane) i media_server_ddl",
        "--migrate --migrate-config", "--no-service --no-health",
        "(dry-run) zapis /etc/systemd/system/tryhackx-media-transfer.service (tryb 0644, właściciel root:root)",
        "      | ExecStart=/opt/tryhackx-media-server/current/.venv/bin/python -m media_server serve",
        "(dry-run) systemctl enable --now tryhackx-media-maintenance.timer tryhackx-media-digest.timer",
        "roots sync --disable-unconfigured --kind", "account-create --username jan --role super_admin --password-stdin",
        "(dry-run) apache2ctl configtest", "(dry-run) systemctl start --no-block tryhackx-media-maintenance.service",
        "(dry-run) zapis /etc/tryhackx-media-server/installer.json",
    ):
        assert expected in transcript, expected
    per_shape = {
        "S": ["Sposób dostępu: Własna domena (S)", "certbot certonly --webroot -w /var/www/tryhackx-media -d media.example.org",
              "--non-interactive --agree-tos -m admin@example.org", "(dry-run) a2ensite -q tryhackx-media-ssl",
              "(dry-run) ufw allow 22/tcp comment tryhackx-media-reach", "(dry-run) ufw allow 443/tcp comment tryhackx-media",
              "(dry-run) ufw --force enable", "/etc/fail2ban/jail.d/tryhackx-media.conf", "--base-url https://media.example.org/",
              "      |     Header always set Strict-Transport-Security \"max-age=31536000\""],
        "P": ["Sposób dostępu: Przez VPS (P)", "--proxy-trusted 203.0.113.10", "(dry-run) openssl req -x509 -newkey ec",
              "      | CN = origin", "      | basicConstraints = critical, CA:FALSE",
              "(dry-run) ufw allow proto tcp from 203.0.113.10 to any port 443 comment tryhackx-media",
              "(dry-run) ufw allow from 192.168.1.0/24 comment tryhackx-media-reach", "      |     ServerName origin.invalid",
              "      |         Require ip 203.0.113.10", "vps-setup.sh, VPS-GUIDE.pl.md",
              "scp /etc/tryhackx-media-server/vps-bundle/vps-setup.sh root@203.0.113.10:",
              "przekieruj port TCP 443 z zewnątrz na 192.168.1.20", "ma wskazywać na VPS (203.0.113.10)"],
        "D": ["Sposób dostępu: Sieć domowa (D)", "require_https=0", "(dry-run) a2dissite -q 000-default",
              "(dry-run) ufw allow from 192.168.1.0/24 comment tryhackx-media-reach", "W sieci domowej: http://192.168.1.20/"],
        "C": ["Sposób dostępu: Tylko ten komputer (C)", "Zapora: bez zmian", "      |         Require local", "Na tym komputerze: http://localhost/"],
    }[shape]
    for expected in per_shape:
        assert expected in transcript, expected
    if shape in "DC":
        assert "certbot" not in transcript and "openssl req" not in transcript
    if shape == "C":
        assert "(dry-run) ufw" not in transcript
    if shape == "P":
        assert "media.example.org" not in transcript.split("zapis /etc/apache2/sites-available/tryhackx-media-ssl.conf", 1)[1].split("a2ensite", 1)[0]
    # The log of a dry run is kept outside the machine it did not touch.
    assert list(machine.tmp.glob("tryhackx-media-setup-*.log"))


@pytest.fixture(scope="module")
def lifecycle(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """One stand-in machine through its whole life: install (P), change folders, a change that fails, rotate, uninstall."""
    machine = Machine(tmp_path_factory.mktemp("lifecycle"))
    story: dict = {"machine": machine}
    media_before = (machine.root / "srv/media/music/utwor.flac").read_bytes()
    story["media"] = media_before

    story["install"] = _install(machine, "P")
    story["install_commands"] = machine.commands
    story["state_after_install"] = json.loads(machine.read(debian.STATE_FILE)) if machine.path(debian.STATE_FILE).exists() else {}
    story["config_after_install"] = machine.read(debian.CONFIG) if machine.path(debian.CONFIG).exists() else ""
    story["site_after_install"] = machine.read(f"{debian.SITES_AVAILABLE}/{debian.HTTPS_SITE}.conf")
    quiet = machine.path("/etc/apache2/conf-available/tryhackx-media-quiet.conf")
    story["quiet_after_install"] = quiet.read_text(encoding="utf-8") if quiet.exists() else ""
    story["log_after_install"] = "".join(path.read_text(encoding="utf-8") for path in machine.path("/var/log").glob("tryhackx-media-setup-*.log"))
    running = {"THX_STUB_ACTIVE": "apache2 mariadb tryhackx-media-transfer", "THX_STUB_UFW": "active", "TRYHACKX_ADMIN_PASSWORD": PASSWORD}

    machine.forget_commands()
    folders = _answers(machine, "folders.toml", 'flow = "folders"\n\n[[folders]]\npath = "/srv/media/music"\nkind = "music"\n\n'
                       '[[folders]]\npath = "/srv/media/seriale"\nkind = "movies"\n')
    story["folders"] = machine.install("--reconfigure", "folders", "--answers", folders, env=running)
    story["folders_commands"] = machine.commands
    story["config_after_folders"] = machine.read(debian.CONFIG)

    machine.forget_commands()
    access = _answers(machine, "access.toml", 'flow = "access"\n\n[access]\nmode = "direct"\nhost_name = "media.example.org"\n'
                      'certificate = "selfsigned"\n')
    story["config_before_access"] = machine.read(debian.CONFIG)
    story["broken_access"] = machine.install("--reconfigure", "access", "--answers", access, env={**running, "THX_STUB_CONFIGTEST": "1"})
    story["broken_access_commands"] = machine.commands
    story["config_after_broken_access"] = machine.read(debian.CONFIG)
    story["site_after_broken_access"] = machine.read(f"{debian.SITES_AVAILABLE}/{debian.HTTPS_SITE}.conf")
    story["sites_after_broken_access"] = sorted(path.name for path in machine.path("/etc/apache2/sites-enabled").iterdir())
    story["state_after_broken_access"] = json.loads(machine.read(debian.STATE_FILE))

    machine.forget_commands()
    (machine.root / "root/.ssh").mkdir(parents=True)
    (machine.root / "root/.ssh/id_ed25519").write_text("stand-in\n", encoding="ascii")
    rotate = _answers(machine, "rotate.toml", 'flow = "rotate"\n\n[vps]\nrun = "ssh"\nssh_identity_file = "/root/.ssh/id_ed25519"\n'
                      'ssh_host_fingerprint = "SHA256:StandInFingerprintOfTheVpsForTestsOnly00000"\n')
    story["certificate_before_rotation"] = machine.read(debian.ORIGIN_CERT)
    # First an attempt the VPS refuses (stage 1): the bundle must not stay built around the new certificate.
    story["failed_rotate"] = machine.install("--rotate", "--answers", rotate, env={**running, "THX_STUB_SSH": "1"})
    story["bundle_script_after_failed_rotate"] = machine.read(f"{debian.BUNDLE_DIR}/vps-setup.sh")
    story["certificate_after_failed_rotate"] = machine.read(debian.ORIGIN_CERT)
    machine.forget_commands()
    story["rotate"] = machine.install("--rotate", "--answers", rotate, env=running)
    story["rotate_commands"] = machine.commands
    story["certificate_after_rotation"] = machine.read(debian.ORIGIN_CERT)
    story["bundle_certificate"] = machine.read(f"{debian.BUNDLE_DIR}/origin.crt")
    story["origin_files"] = sorted(path.name for path in machine.path(debian.CONFIG_DIR + "/origin").iterdir())

    # The database is copied before anything migrates, and the generated files are compared with the new version's.
    machine.forget_commands()
    copies = machine.path("/var/backups/tryhackx-media-server/database")
    copies.mkdir(parents=True, exist_ok=True)
    for month in range(1, 7):
        old = copies / f"media_server-20260{month}01-000000.sql.gz"
        old.write_bytes(b"stand-in")
        os.utime(old, (1_760_000_000 + month, 1_760_000_000 + month))
    update = _answers(machine, "update.toml", 'flow = "update"\n')
    story["update"] = machine.install("--reconfigure", "update", "--answers", update, env=running)
    story["update_commands"] = machine.commands
    story["backups_after_update"] = sorted(path.name for path in machine.path("/var/backups/tryhackx-media-server/database").glob("*.sql.gz"))

    machine.forget_commands()
    logs_before = sorted(path.name for path in machine.path("/var/log").glob("tryhackx-media-setup-*.log"))
    story["status"] = machine.install("--status", env=running)
    story["status_logs"] = (logs_before, sorted(path.name for path in machine.path("/var/log").glob("tryhackx-media-setup-*.log")))

    machine.forget_commands()
    refused = _answers(machine, "uninstall-refused.toml", 'flow = "uninstall"\n\n[uninstall]\ndrop_database = true\nconfirm_database = "media"\n')
    story["uninstall_refused"] = machine.install("--uninstall", "--answers", refused, env=running)
    story["uninstall_refused_commands"] = machine.commands
    machine.forget_commands()
    uninstall = _answers(machine, "uninstall.toml", 'flow = "uninstall"\n\n[uninstall]\ndrop_database = true\n'
                         'confirm_database = "media_server"\nremove_data = true\nremove_copies = true\n')
    story["uninstall"] = machine.install("--uninstall", "--answers", uninstall, env=running)
    story["uninstall_commands"] = machine.commands
    story["left"] = sorted(machine.digest())

    # Over what an uninstall kept, with the administrator's account still in the database: picked up, not refused.
    machine.forget_commands()
    story["reinstall"] = _install(machine, "P", env={"THX_STUB_DB_USERS": "1"})
    story["reinstall_commands"] = machine.commands
    return story


def test_the_private_shape_installs_in_the_order_that_works(lifecycle: dict) -> None:
    result = lifecycle["install"]
    assert result.returncode == 0, _said(result)
    assert "Gotowe. Serwer jest zainstalowany." in result.stdout and "[x]" not in result.stdout
    commands: list[str] = lifecycle["install_commands"]

    def at(fragment: str, start: int = 0) -> int:
        for index, line in enumerate(commands):
            if index >= start and fragment in line:
                return index
        raise AssertionError(f"brak polecenia: {fragment}\n" + "\n".join(commands))

    # The planning may read a kept database before anything is installed.
    order = [
        at("apt-get install -y"), at("systemctl enable --now mariadb"), at("a2enmod -q proxy_http"),
        at("mariadb --protocol=socket --batch --skip-column-names -e", at("a2enmod -q proxy_http")),
        at("release-debian.sh"), at("systemctl daemon-reload"), at("systemctl restart tryhackx-media-transfer.service"),
        at("roots sync --disable-unconfigured --kind music=music --kind films=movies"), at("account-create --username jan"),
        at("ufw allow proto tcp from 203.0.113.10 to any port 443"), at("ufw --force enable"), at("a2ensite -q tryhackx-media-ssl"),
        at("apache2ctl configtest"), at("systemctl restart apache2"), at("systemctl enable --now tryhackx-media-maintenance.timer"),
        at("systemctl start --no-block tryhackx-media-maintenance.service"),
    ]
    assert order == sorted(order), "kroki w innej kolejności, niż wymaga tego instalacja"
    # The accounts exist before the release applies the migrations with one of them.
    statements = [index for index, line in enumerate(commands) if line == "mariadb --protocol=socket --batch --skip-column-names"]
    assert len(statements) == 1 and statements[0] < at("release-debian.sh")
    release = commands[at("release-debian.sh")]
    assert "--migrate --migrate-config" in release and "--no-service --no-health" in release and "--build-frontend" not in release
    # Behind a VPS nothing is asked of Let's Encrypt at home, and port 80 is not opened.
    assert not [line for line in commands if line.startswith(("certbot", "ssh ", "scp ")) or "80/tcp" in line]
    assert at("ufw allow from 192.168.1.0/24") < at("ufw --force enable"), "najpierw reguły, potem włączenie zapory"


def test_the_installation_leaves_marked_files_a_private_configuration_and_a_record(lifecycle: dict) -> None:
    state = lifecycle["state_after_install"]
    assert state["install_completed"] is True and state["managed_by"] == debian.MARKER_TEXT and state["admin"] == "jan"
    assert state["access"]["mode"] == "vps" and state["access"]["vps_addresses"] == ["203.0.113.10"]
    assert state["access"]["certificate_file"] == debian.ORIGIN_CERT and state["bundle_dir"] == debian.BUNDLE_DIR
    assert state["database"] == {"name": "media_server", "user": "media_server", "ddl_user": "media_server_ddl",
                                 "created_by_installer": True, "account_by_installer": True}
    assert state["firewall"] == {"managed": True, "manage": True, "enabled_by_installer": True, "trust_lan": True, "lan_subnets": [], "extra_ports": [], "rules": [
        "allow from 192.168.1.0/24 comment tryhackx-media-reach", "allow proto tcp from 203.0.113.10 to any port 443 comment tryhackx-media"]}
    assert state["apache"] == {"sites": [debian.HTTPS_SITE], "disabled_sites": []}
    assert {f"{debian.SYSTEMD_DIR}/{unit}" for unit in debian.UNITS} <= set(state["files"])
    assert f"{debian.SITES_AVAILABLE}/{debian.HTTPS_SITE}.conf" in state["files"] and {"ssl", "proxy_http", "headers"} <= set(state["modules_enabled"])
    assert "password" not in json.dumps(state).lower() and "secret" not in json.dumps(state).lower()

    config = tomllib.loads(lifecycle["config_after_install"])
    assert config["app"] == {"base_url": "https://media.example.org/"} and config["proxy"] == {"trusted": "203.0.113.10"}
    assert config["roots"] == {"music": {"path": "/srv/media/music"}, "films": {"path": "/srv/media/films"}}
    assert config["database"]["user"] == "media_server" and len(config["database"]["password"]) >= 40

    site = lifecycle["site_after_install"]
    assert site.splitlines()[0] == debian.MARKER_LINE and "media.example.org" not in site
    assert "Require ip 203.0.113.10" in site and f'SSLCertificateFile "{debian.ORIGIN_CERT}"' in site


def test_no_secret_reaches_the_screen_the_log_or_a_command_line(lifecycle: dict) -> None:
    config = tomllib.loads(lifecycle["config_after_install"])
    secrets_ = [PASSWORD, config["database"]["password"], config["security"]["transfer_key"]]
    haystacks = {"transcript": _said(lifecycle["install"]), "log": lifecycle["log_after_install"],
                 "commands": "\n".join(lifecycle["install_commands"])}
    for name, text in haystacks.items():
        for secret in secrets_:
            assert secret not in text, name
    assert "MEDIA_SERVER_DB_PASSWORD=********" in haystacks["transcript"]
    assert "(hasło administratora - przez standardowe wejście)" in haystacks["transcript"]
    assert lifecycle["log_after_install"], "zapis przebiegu trafia do /var/log"


def test_the_home_certificate_is_a_server_certificate_and_the_owner_is_told_what_to_do_with_it(lifecycle: dict) -> None:
    machine: Machine = lifecycle["machine"]
    result = lifecycle["install"]
    # The two commands for the VPS, with the real values in them.
    assert "scp /etc/tryhackx-media-server/vps-bundle/vps-setup.sh root@203.0.113.10:" in result.stdout
    assert "ssh -t root@203.0.113.10 'bash vps-setup.sh --lang pl'" in result.stdout
    assert "ma wskazywać na VPS (203.0.113.10)" in result.stdout and "na 192.168.1.20, port 443" in result.stdout
    fingerprint = result.stdout.split("Odcisk certyfikatu serwera domowego (SHA-256): ", 1)[1].splitlines()[0]
    assert fingerprint == vpsbundle.certificate_fingerprint(lifecycle["certificate_before_rotation"])
    # The certificate the installer really made (OpenSSL ran for real): a server's, naming nobody.
    made = machine.base / "made-by-the-installer.pem"
    made.write_text(lifecycle["certificate_before_rotation"], encoding="ascii", newline="\n")
    printed = _openssl(machine, "x509", "-in", made.as_posix(), "-noout", "-text").stdout
    assert "CA:FALSE" in printed and "TLS Web Server Authentication" in printed and "Authority Key Identifier" in printed
    assert "Subject: CN=origin" in printed.replace(" = ", "=") and "media.example.org" not in printed
    # The bundle holds addresses: it is made root's own.
    assert any(line.startswith("chown -R root:root ") and line.endswith("/vps-bundle") for line in lifecycle["install_commands"])


def test_folders_change_in_the_configuration_only_and_the_catalogue_is_told(lifecycle: dict) -> None:
    result = lifecycle["folders"]
    assert result.returncode == 0, _said(result)
    assert "[roots.films] usunięte" in result.stdout and "[roots.seriale] dodane: /srv/media/seriale" in result.stdout
    before, after = tomllib.loads(lifecycle["config_after_install"]), tomllib.loads(lifecycle["config_after_folders"])
    assert after["roots"] == {"music": {"path": "/srv/media/music"}, "seriale": {"path": "/srv/media/seriale"}}
    assert {k: v for k, v in after.items() if k != "roots"} == {k: v for k, v in before.items() if k != "roots"}
    commands = lifecycle["folders_commands"]
    restart = next(i for i, line in enumerate(commands) if line == "systemctl restart tryhackx-media-transfer.service")
    sync = next(i for i, line in enumerate(commands) if "roots sync --disable-unconfigured --kind music=music --kind seriale=movies" in line)
    assert restart < sync, "usługa musi znać nowe foldery, zanim katalog je zarejestruje"
    assert any(line == "systemctl start --no-block tryhackx-media-maintenance.service" for line in commands)
    # Nothing about Apache, the firewall or packages is touched by a change of folders.
    assert not [line for line in commands if line.startswith(("apt-get", "a2", "ufw allow", "ufw delete", "certbot"))]


def test_a_change_of_access_that_apache_refuses_is_undone_everywhere(lifecycle: dict) -> None:
    result = lifecycle["broken_access"]
    assert result.returncode == 1
    said = _said(result)
    assert "Apache odrzucił nową konfigurację" in said and "Przywracam poprzednią konfigurację dostępu" in said
    assert lifecycle["config_after_broken_access"] == lifecycle["config_before_access"], "konfiguracja wróciła co do bajtu"
    assert lifecycle["site_after_broken_access"] == lifecycle["site_after_install"], "plik Apache wrócił co do bajtu"
    assert lifecycle["sites_after_broken_access"] == ["000-default.conf", f"{debian.HTTPS_SITE}.conf"]
    assert lifecycle["state_after_broken_access"]["access"]["mode"] == "vps", "zapis stanu nie twierdzi, że zmiana weszła"
    commands = lifecycle["broken_access_commands"]
    opened = next(i for i, line in enumerate(commands) if line == "ufw allow 443/tcp comment tryhackx-media")
    closed = next(i for i, line in enumerate(commands) if line == "ufw delete allow 443/tcp comment tryhackx-media")
    restored = next(i for i, line in enumerate(commands) if line == "ufw allow proto tcp from 203.0.113.10 to any port 443 comment tryhackx-media"
                    and i > opened)
    assert opened < restored < closed, "zapora wraca do reguł poprzedniego kształtu, a nowe znikają dopiero potem"
    assert not [line for line in commands if line.startswith(("systemctl reload apache2", "systemctl restart apache2"))], \
        "Apache nie jest przeładowywany z odrzuconą konfiguracją"


def test_the_home_certificate_is_rotated_in_four_steps_without_a_gap(lifecycle: dict) -> None:
    result = lifecycle["rotate"]
    assert result.returncode == 0, _said(result)
    commands = lifecycle["rotate_commands"]
    remote = [line for line in commands if line.startswith("ssh ") and "bash vps-setup.sh" in line]
    assert len(remote) == 2 and remote[0].endswith("--rotate-start") and remote[1].endswith("--rotate-finish")
    for line in remote:
        # Only the confirmed key of the VPS is trusted, and nobody is there to type a password.
        assert "StrictHostKeyChecking=yes" in line and "UserKnownHostsFile=" in line and "BatchMode=yes" in line and " -t " not in f" {line} "
    start = commands.index(remote[0])
    switch = next(i for i, line in enumerate(commands) if line == "systemctl reload apache2")
    check = next(i for i, line in enumerate(commands) if line.startswith("curl") and "--resolve media.example.org:443:203.0.113.10" in line)
    finish = commands.index(remote[1])
    assert start < switch < check < finish, "ufaj obu → przełącz dom → sprawdź przez VPS → ufaj tylko nowemu"
    assert commands.index("apache2ctl configtest") < switch
    assert lifecycle["certificate_after_rotation"] != lifecycle["certificate_before_rotation"]
    assert lifecycle["bundle_certificate"].strip() == lifecycle["certificate_after_rotation"].strip()
    assert lifecycle["origin_files"] == ["origin-cert.pem", "origin-key.pem"], "po udanej wymianie nie zostają kopie kluczy"
    assert "VPS ufa już wyłącznie nowemu certyfikatowi" in result.stdout


def test_a_rotation_the_vps_refuses_leaves_the_bundle_with_the_certificate_in_use(lifecycle: dict) -> None:
    failed = lifecycle["failed_rotate"]
    assert failed.returncode == 1 and "paczka dla VPS-a wraca do starego certyfikatu" in _said(failed)
    # The home server still serves the old certificate, and the bundle pins exactly that one again.
    assert lifecycle["certificate_after_failed_rotate"] == lifecycle["certificate_before_rotation"]
    expected = vpsbundle.certificate_fingerprint(lifecycle["certificate_after_failed_rotate"])
    assert f"EXPECTED_FINGERPRINT='{expected}'" in lifecycle["bundle_script_after_failed_rotate"]


def test_an_update_copies_the_database_first_and_brings_the_generated_files_along(lifecycle: dict) -> None:
    result = lifecycle["update"]
    assert result.returncode == 0, _said(result)
    out = result.stdout
    # The copy comes before the release, which is what migrates.
    assert out.index("Kopia bazy przed migracjami") < out.index("Wydanie programu")
    assert "--no-backup" in next(line for line in lifecycle["update_commands"] if line.startswith("release-debian.sh")), "jedna kopia wystarczy"
    # The new copy and the four before it; the older two went once the update had worked.
    copies = lifecycle["backups_after_update"]
    assert len(copies) == 5 and copies[0] == "media_server-20260301-000000.sql.gz", copies
    # The same package: the sites and the VPS bundle come out the same, and nothing is reloaded for them.
    assert "Strony Apache bez zmian" in out and "To, co działa na VPS-ie, się nie zmieniło" in out
    assert "systemctl reload apache2" not in lifecycle["update_commands"]


def test_the_bundle_goes_to_the_vps_again_only_for_what_the_vps_runs(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "P").returncode == 0
    script = machine.path(f"{debian.BUNDLE_DIR}/vps-setup.sh")
    written = script.read_text(encoding="utf-8")
    running = {"THX_STUB_ACTIVE": "apache2 mariadb tryhackx-media-transfer", "TRYHACKX_ADMIN_PASSWORD": PASSWORD}
    for older, again in ((written.replace("#!/usr/bin/env bash\n", "#!/usr/bin/env bash\n# As version 1.6.0 said it.\n", 1), False), (written.replace("CHANGED=0", "CHANGED=9", 1), True)):
        assert older != written
        script.write_text(older, encoding="utf-8", newline="\n")
        result = machine.install("--reconfigure", "update", "--answers", _answers(machine, "update.toml", 'flow = "update"\n'), env=running)
        assert result.returncode == 0, _said(result)
        assert ("ma nową treść - wgraj ją" in _said(result)) is again, _said(result)


def test_an_update_whose_database_copy_fails_stops_before_the_release(tmp_path: Path) -> None:
    # mariadb-dump fails, gzip does not: half a copy is removed, not kept.
    machine = Machine(tmp_path)
    assert _install(machine, "C").returncode == 0
    machine.forget_commands()
    running = {"THX_STUB_ACTIVE": "apache2 mariadb tryhackx-media-transfer", "TRYHACKX_ADMIN_PASSWORD": PASSWORD,
               "THX_STUB_DUMP_FAILS": "1"}
    result = machine.install("--reconfigure", "update", "--answers", _answers(machine, "update.toml", 'flow = "update"\n'), env=running)
    assert result.returncode != 0
    said = _said(result)
    assert "Kopia bazy media_server się nie udała - migracje nie zostały uruchomione" in said
    assert "Wydanie programu" not in said
    assert not [line for line in machine.commands if "release-debian.sh" in line]
    assert not list(machine.path("/var/backups/tryhackx-media-server/database").glob("*.sql.gz"))


def _without_node(tmp_path: Path) -> dict[str, str]:
    """The PATH of a machine where Node.js is not installed."""
    names = ("node", "node.exe", "npm", "npm.cmd")
    folders = []
    for number, folder in enumerate(folder for folder in os.environ.get("PATH", "").split(os.pathsep) if folder):
        if any((Path(folder) / name).exists() for name in names):
            if os.name == "nt":
                continue
            # Debian's own node lies in /usr/bin, beside everything else.
            rest = tmp_path / f"path-{number}"
            rest.mkdir()
            for file in Path(folder).iterdir():
                if file.name not in names:
                    (rest / file.name).symlink_to(file)
            folder = str(rest)
        folders.append(folder)
    return {"PATH": os.pathsep.join(folders)}


@pytest.mark.parametrize("layout", ["clone", "built-clone"])
def test_an_update_from_a_clone_builds_the_interface_in_the_new_release(tmp_path: Path, layout: str) -> None:
    # The release is built from what was pulled, also when an earlier build lies in the clone.
    machine = Machine(tmp_path)
    assert _install(machine, "C").returncode == 0
    machine.forget_commands()
    running = {"THX_STUB_ACTIVE": "apache2 mariadb tryhackx-media-transfer", "TRYHACKX_ADMIN_PASSWORD": PASSWORD,
               "TRYHACKX_SOURCE_LAYOUT": layout, **_without_node(tmp_path)}
    result = machine.install("--reconfigure", "update", "--answers", _answers(machine, "update.toml", 'flow = "update"\n'), env=running)
    assert result.returncode == 0, _said(result)
    out = result.stdout
    assert out.index("Kopia bazy przed migracjami") < out.index("Node.js i npm do zbudowania interfejsu") < out.index("Wydanie programu")
    commands = machine.commands
    install = next(index for index, line in enumerate(commands) if line.startswith("apt-get install"))
    release = next(index for index, line in enumerate(commands) if line.startswith("release-debian.sh"))
    assert commands[install] == "apt-get install -y nodejs npm" and install < release
    assert "--build-frontend" in commands[release]


def test_an_update_from_a_clone_builds_with_the_node_that_is_there(tmp_path: Path) -> None:
    # NodeSource's nodejs carries its own npm and conflicts with Debian's package: nothing is installed beside it.
    machine = Machine(tmp_path)
    stub = (STUBS / "system-command.sh").read_bytes().replace(b"\r\n", b"\n")
    for name in ("node", "npm"):
        (machine.bin / name).write_bytes(stub)
        (machine.bin / name).chmod(0o755)
    assert _install(machine, "C").returncode == 0
    machine.forget_commands()
    running = {"THX_STUB_ACTIVE": "apache2 mariadb tryhackx-media-transfer", "TRYHACKX_ADMIN_PASSWORD": PASSWORD,
               "TRYHACKX_SOURCE_LAYOUT": "clone"}
    result = machine.install("--reconfigure", "update", "--answers", _answers(machine, "update.toml", 'flow = "update"\n'), env=running)
    assert result.returncode == 0, _said(result)
    assert "Node.js i npm do zbudowania interfejsu" in result.stdout
    assert not [line for line in machine.commands if line.startswith("apt-get")]
    assert "--build-frontend" in next(line for line in machine.commands if line.startswith("release-debian.sh"))


def test_an_update_from_a_package_builds_nothing_and_installs_no_node(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "C").returncode == 0
    machine.forget_commands()
    running = {"THX_STUB_ACTIVE": "apache2 mariadb tryhackx-media-transfer", "TRYHACKX_ADMIN_PASSWORD": PASSWORD}
    result = machine.install("--reconfigure", "update", "--answers", _answers(machine, "update.toml", 'flow = "update"\n'), env=running)
    assert result.returncode == 0, _said(result)
    assert "Node.js i npm do zbudowania interfejsu" not in result.stdout
    assert not [line for line in machine.commands if line.startswith("apt-get")]
    assert "--build-frontend" not in next(line for line in machine.commands if line.startswith("release-debian.sh"))


def test_behind_a_vps_apache_stops_naming_its_version_and_the_uninstall_takes_that_back(lifecycle: dict) -> None:
    quiet = lifecycle["quiet_after_install"]
    assert "TRYHACKX-MEDIA-SERVER-MANAGED" in quiet and "ServerTokens Prod" in quiet and "ServerSignature Off" in quiet
    assert "Header always unset X-Powered-By" in quiet
    assert "a2enconf -q tryhackx-media-quiet" in lifecycle["install_commands"]
    assert "a2disconf -q tryhackx-media-quiet" in lifecycle["uninstall_commands"]
    assert "etc/apache2/conf-available/tryhackx-media-quiet.conf" not in lifecycle["left"]


def test_what_an_uninstall_kept_is_used_by_the_next_installation(lifecycle: dict) -> None:
    result = lifecycle["reinstall"]
    assert result.returncode == 0, _said(result)
    assert "Konfiguracja i klucze z poprzedniej instalacji zostały zachowane" in result.stdout
    assert "Konto jan już jest w bazie - zostaje ze swoim dotychczasowym hasłem" in result.stdout
    assert not [line for line in lifecycle["reinstall_commands"] if "account-create" in line]


def test_status_says_what_is_installed_and_asks_nothing(lifecycle: dict) -> None:
    result = lifecycle["status"]
    assert result.returncode == 0, _said(result)
    before, after = lifecycle["status_logs"]
    assert before and after == before, "a status only reads: no log of its own in /var/log (seen on a real Debian 13)"
    for expected in ("Stan instalacji", "Sposób dostępu: Przez VPS", "Domena: media.example.org",
                     "tryhackx-media-transfer: działa (port 8765)", "music: /srv/media/music  [Muzyka]", "seriale: /srv/media/seriale  [Filmy]"):
        assert expected in result.stdout, expected


def test_the_database_is_dropped_only_when_its_name_is_typed(lifecycle: dict) -> None:
    refused = lifecycle["uninstall_refused"]
    assert refused.returncode == 1 and "wymaga potwierdzenia jej nazwą (media_server)" in _said(refused)
    changed = [line for line in lifecycle["uninstall_refused_commands"] if line.startswith(MUTATING) and "roots list" not in line]
    assert changed == [], "odmowa przed pierwszą zmianą"


def test_uninstall_removes_what_the_installer_made_and_never_the_media(lifecycle: dict) -> None:
    machine: Machine = lifecycle["machine"]
    result = lifecycle["uninstall"]
    assert result.returncode == 0, _said(result)
    assert "pliki z mediami zostały nietknięte" in result.stdout
    commands = lifecycle["uninstall_commands"]
    assert "systemctl disable --now tryhackx-media-maintenance.timer tryhackx-media-digest.timer" in commands
    assert "a2dissite -q tryhackx-media-ssl" in commands and "systemctl reload apache2" in commands
    assert "ufw delete allow proto tcp from 203.0.113.10 to any port 443 comment tryhackx-media" in commands
    assert "ufw disable" not in commands, "zapora zostaje włączona, dopóki ktoś nie zdecyduje inaczej"
    # ufw stays on, so the rule that lets the home network in stays with it.
    assert not [line for line in commands if line.startswith("ufw delete") and "tryhackx-media-reach" in line]
    assert "zostaje reguła dostępu: allow from 192.168.1.0/24 comment tryhackx-media-reach" in result.stdout
    assert "mariadb --protocol=socket --batch --skip-column-names" in commands
    assert not [line for line in commands if line.startswith("apt-get")], "pakiety zostają"
    left: list[str] = lifecycle["left"]
    gone = ("etc/systemd/system/tryhackx-media", "etc/apache2/sites-available/tryhackx-media", "etc/apache2/sites-enabled/tryhackx-media",
            "opt/tryhackx-media-server", "var/backups/tryhackx-media-server", "etc/tryhackx-media-server/installer.json")
    assert not [name for name in left if name.startswith(gone)], left
    # Not asked for: the configuration and the keys stay, so a new installation can pick them up.
    assert "etc/tryhackx-media-server/config.local.toml" in left and "etc/tryhackx-media-server/origin/origin-key.pem" in left
    assert "etc/apache2/sites-enabled/000-default.conf" in left
    assert (machine.root / "srv/media/music/utwor.flac").read_bytes() == lifecycle["media"]


def test_a_standalone_server_gets_its_certificate_before_its_https_host(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    result = _install(machine, "S")
    assert result.returncode == 0, _said(result)
    order = [machine.position(part) for part in (
        "ufw allow 80/tcp", "ufw --force enable", "a2ensite -q tryhackx-media", "apache2ctl configtest",
        "certbot certonly --webroot -w /var/www/tryhackx-media -d media.example.org", "a2ensite -q tryhackx-media-ssl",
        "systemctl restart fail2ban")]
    assert order == sorted(order), "port 80 otwarty i obsłużony → certbot → host 443 → fail2ban"
    certbot = machine.commands[machine.position("certbot certonly")]
    for part in ("--non-interactive", "--agree-tos", "-m admin@example.org", "--keep-until-expiring"):
        assert part in certbot, part
    for path in (debian.FAIL2BAN_FILTER, debian.FAIL2BAN_JAIL, debian.RENEW_HOOK, f"{debian.SITES_AVAILABLE}/{debian.HTTP_SITE}.conf",
                 f"{debian.SITES_AVAILABLE}/{debian.HTTPS_SITE}.conf"):
        assert debian.MARKER_TEXT in machine.read(path), path
    assert machine.path("/var/www/tryhackx-media/.well-known/acme-challenge").is_dir()
    site = machine.read(f"{debian.SITES_AVAILABLE}/{debian.HTTPS_SITE}.conf")
    assert 'SSLCertificateFile "/etc/letsencrypt/live/media.example.org/fullchain.pem"' in site and "Require all granted" in site
    state = json.loads(machine.read(debian.STATE_FILE))
    assert state["access"]["certificate"] == "letsencrypt" and state["fail2ban"] == {"installed": True}
    assert state["firewall"]["rules"] == ["allow 22/tcp comment tryhackx-media-reach", "allow 80/tcp comment tryhackx-media",
                                          "allow 443/tcp comment tryhackx-media"]
    assert "proxy" not in tomllib.loads(machine.read(debian.CONFIG))


def test_without_a_certificate_nothing_is_left_half_enabled(tmp_path: Path) -> None:
    """Unattended, Let's Encrypt refuses (DNS not ready): no temporary certificate is made behind the owner's back."""
    machine = Machine(tmp_path)
    result = _install(machine, "S", env={"THX_STUB_CERTBOT": "1"})
    assert result.returncode == 1 and "Let's Encrypt nie wydał certyfikatu dla media.example.org" in _said(result)
    assert sorted(path.name for path in machine.path("/etc/apache2/sites-enabled").iterdir()) == ["000-default.conf"]
    assert not machine.path(f"{debian.SITES_AVAILABLE}/{debian.HTTPS_SITE}.conf").exists()
    assert not machine.path(debian.SELF_CERT).exists()
    # The run is remembered as unfinished, and the next one — with DNS in place — completes it.
    stopped = json.loads(machine.read(debian.STATE_FILE))
    assert stopped["install_completed"] is False
    # The firewall step comes before Let's Encrypt: its rules are on record already.
    assert stopped["firewall"]["enabled_by_installer"] is True
    assert "allow 22/tcp comment tryhackx-media-reach" in stopped["firewall"]["rules"]
    # Somebody who answers by hand finds the folders of the first attempt on their page.
    typed = "\n".join(["4", "", "", "jan", "", PASSWORD, PASSWORD, "n"]) + "\n"
    asked = _said(machine.install(env={"TRYHACKX_UI": "plain"}, stdin=typed))
    for expected in ("Folder: /srv/media/music  [Muzyka]  identyfikator: music", "Folder: /srv/media/films  [Filmy]  identyfikator: films", "Niczego nie zmieniono"):
        assert expected in asked, asked
    machine.forget_commands()
    # The first attempt had put its folders into the catalogue: the same folders are the same libraries.
    catalogue = {"THX_STUB_DB_ROOTS": "music\\t/srv/media/music\nfilmy\\t/srv/media/films"}
    again = _install(machine, "S", env=catalogue)
    assert again.returncode == 0, _said(again)
    assert "Znaleziono niedokończoną instalację" in again.stdout and "Konfiguracja już istnieje i nie zostanie nadpisana" in again.stdout
    assert sorted(tomllib.loads(machine.read(debian.CONFIG))["roots"]) == ["films", "music"]
    assert "Konto jan z poprzedniego podejścia ma teraz hasło podane w tym" in again.stdout
    accounts_touched = [line.split("config.local.toml ")[1] for line in machine.commands if " account-" in line]
    assert accounts_touched == ["account-password --username jan --password-stdin"], "konto z pierwszego podejścia nie jest zakładane drugi raz"
    assert json.loads(machine.read(debian.STATE_FILE))["install_completed"] is True
    # And once it is complete, installing again is refused instead of repeated.
    third = _install(machine, "S")
    assert third.returncode == 1 and "Serwer jest już zainstalowany" in _said(third)


RUNNING = {"THX_STUB_ACTIVE": "apache2 mariadb tryhackx-media-transfer", "TRYHACKX_ADMIN_PASSWORD": PASSWORD}


def _change(machine: Machine, topic: str, text: str, **env: str) -> subprocess.CompletedProcess[str]:
    """``--reconfigure TOPIC`` (or ``--rotate``, ``--uninstall``) with an answers file, on a machine whose service runs."""
    machine.forget_commands()
    arguments = [topic] if topic.startswith("--") else ["--reconfigure", topic]
    return machine.install(*arguments, "--answers", _answers(machine, "change.toml", text), env={**RUNNING, **env})


def _changed(machine: Machine) -> list[str]:
    """What the last run did to the machine; asking the catalogue for its folders changes nothing."""
    return [line for line in machine.mutations() if not line.endswith("roots list")]


def _enabled(machine: Machine) -> list[str]:
    return sorted(path.stem for path in machine.path("/etc/apache2/sites-enabled").iterdir())


def _state(machine: Machine) -> dict:
    return json.loads(machine.read(debian.STATE_FILE))


ACCESS = 'flow = "access"\n\n[access]\n'


def test_a_refused_certificate_leaves_the_firewall_off_and_the_next_shape_answers_itself(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "C").returncode == 0
    before = _state(machine)
    assert _enabled(machine) == [debian.HTTP_SITE] and before["apache"]["disabled_sites"] == ["000-default"]

    public = ACCESS + 'mode = "direct"\nhost_name = "media.example.org"\nacme_agree_tos = true\n'
    refused = _change(machine, "access", public, THX_STUB_CERTBOT="1")
    assert refused.returncode == 1 and "Let's Encrypt nie wydał certyfikatu" in _said(refused)
    firewall = [line for line in machine.commands if line.startswith("ufw ") and line != "ufw status"]
    enabled, disabled = firewall.index("ufw --force enable"), firewall.index("ufw disable")
    assert enabled < disabled, "zapora włączona w tym przebiegu gaśnie przy cofaniu"
    assert not [line for line in firewall[:disabled] if line.startswith("ufw delete")], "reguła SSH nie znika przy włączonej zaporze"
    after = _state(machine)
    assert after["firewall"] == {"rules": [], **before["firewall"]} and after["access"] == before["access"]
    assert _enabled(machine) == [debian.HTTP_SITE]

    # C -> D -> D: Debian's default page is read first, so it stays off every time, not every other time.
    for _again in range(2):
        changed = _change(machine, "access", ACCESS + 'mode = "lan"\n')
        assert changed.returncode == 0, _said(changed)
        assert _enabled(machine) == [debian.HTTP_SITE] and _state(machine)["apache"]["disabled_sites"] == ["000-default"]
        assert "Strona odpowiada: http://127.0.0.1/" in changed.stdout
    foreign = _change(machine, "access", ACCESS + 'mode = "lan"\n', THX_STUB_FOREIGN_PAGE="1")
    assert foreign.returncode == 0 and "odpowiada inna strona, nie serwer multimediów" in foreign.stdout

    removed = _change(machine, "--uninstall", 'flow = "uninstall"\n', THX_STUB_FREE_MB="900")
    assert removed.returncode == 0, "mało miejsca nie zatrzymuje odinstalowania: " + _said(removed)
    assert _enabled(machine) == ["000-default"]


@pytest.mark.parametrize("shape", ["C", "D"])
def test_the_first_installation_answers_itself_on_a_machine_without_apache(tmp_path: Path, shape: str) -> None:
    """The default site comes with the package, after the plan was made."""
    machine = Machine(tmp_path)
    for folder in ("sites-enabled", "sites-available"):
        machine.path(f"/etc/apache2/{folder}/000-default.conf").unlink()
    result = _install(machine, shape, env={"THX_STUB_FRESH": "1"})
    assert result.returncode == 0, _said(result)
    assert _enabled(machine) == [debian.HTTP_SITE] and _state(machine)["apache"]["disabled_sites"] == ["000-default"]


def test_a_change_of_access_never_leaves_ssh_without_its_rule(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    for folder in ("sites-enabled", "sites-available"):
        machine.path(f"/etc/apache2/{folder}/inna-ssl.conf").write_text("<VirtualHost *:443>\n</VirtualHost>\n", encoding="utf-8")
    private = 'mode = "vps"\nhost_name = "media.example.org"\nvps_addresses = ["203.0.113.10"]\nhome_address = "%s"\n'
    install = ('flow = "install"\n\n[access]\n' + private % "198.51.100.7" + 'disable_existing_https = true\n\n[[folders]]\n'
               'path = "/srv/media/music"\nkind = "music"\n\n[admin]\nusername = "jan"\n\n[firewall]\ntrust_lan = false\n')
    first = machine.install("--answers", _answers(machine, "install.toml", install), env={"TRYHACKX_ADMIN_PASSWORD": PASSWORD})
    assert first.returncode == 0, _said(first)
    assert _enabled(machine) == ["000-default", debian.HTTPS_SITE]
    reach = [rule for rule in _state(machine)["firewall"]["rules"] if "tryhackx-media-reach" in rule]
    assert reach, "sieć domowa ma regułę dla SSH"

    # Another home address, the rest as it was: the other site on 443 stays off and nothing is taken out of the firewall.
    active = {"THX_STUB_UFW": "active"}
    moved = _change(machine, "access", ACCESS + private % "198.51.100.8" + "\n[firewall]\ntrust_lan = false\n", **active)
    assert moved.returncode == 0, _said(moved)
    assert _enabled(machine) == ["000-default", debian.HTTPS_SITE] and _state(machine)["apache"]["disabled_sites"] == ["inna-ssl"]
    assert not [line for line in machine.commands if line.startswith("ufw delete")]

    # Public now: the new rules are there before the ones for the VPS go.
    public = ACCESS + 'mode = "direct"\nhost_name = "media.example.org"\ncertificate = "selfsigned"\n'
    opened = _change(machine, "access", public, **active)
    assert opened.returncode == 0, _said(opened)
    firewall = [line for line in machine.commands if line.startswith("ufw ") and line != "ufw status"]
    added = [index for index, line in enumerate(firewall) if line.startswith("ufw allow")]
    dropped = [index for index, line in enumerate(firewall) if line.startswith("ufw delete")]
    assert added and dropped and max(added) < min(dropped), firewall
    assert "ufw allow 22/tcp comment tryhackx-media-reach" in firewall and "ufw disable" not in firewall
    assert _state(machine)["firewall"]["rules"] == ["allow 22/tcp comment tryhackx-media-reach", "allow 80/tcp comment tryhackx-media",
                                                    "allow 443/tcp comment tryhackx-media"]


def test_a_change_is_stopped_only_by_what_it_needs(tmp_path: Path) -> None:
    """A clone without a built interface, a port another program holds, a disk that is not plugged in, little space."""
    machine = Machine(tmp_path)
    assert _install(machine, "P").returncode == 0
    shutil.rmtree(machine.path("/srv/media/music"))
    machine.path("/root/.ssh").mkdir(parents=True)
    machine.path("/root/.ssh/id_ed25519").write_text("stand-in\n", encoding="ascii")
    ssh = ('[vps]\nrun = "ssh"\nssh_identity_file = "/root/.ssh/id_ed25519"\n'
           'ssh_host_fingerprint = "SHA256:StandInFingerprintOfTheVpsForTestsOnly00000"\n')
    trouble = {"TRYHACKX_SOURCE_LAYOUT": "clone", "THX_STUB_UFW": "active", "THX_STUB_UNAVAILABLE": "music", "THX_STUB_FREE_MB": "900"}
    away = "folder /srv/media/music jest teraz niedostępny"
    folders = ('flow = "folders"\n\n[[folders]]\npath = "/srv/media/music"\nkind = "music"\n\n'
               '[[folders]]\npath = "/srv/media/seriale"\nkind = "movies"\n')
    access = ('flow = "access"\n\n[access]\nmode = "vps"\nhost_name = "media.example.org"\nvps_addresses = ["203.0.113.10"]\n'
              'home_address = "198.51.100.9"\n')
    for topic, text, port80 in (
        ("admin", 'flow = "admin"\n\n[admin]\nusername = "ola"\n', "nginx"),
        ("folders", folders, "nginx"),
        ("vps", 'flow = "vps"\n\n' + ssh, "nginx"),
        ("--rotate", 'flow = "rotate"\n\n' + ssh, "nginx"),
        ("access", access, ""),
    ):
        result = _change(machine, topic, text, **trouble, THX_STUB_PORT80=port80)
        assert result.returncode == 0, f"{topic}: {_said(result)}"
        assert result.stdout.split("Ostrzeżenia z tego przebiegu", 1)[1].count(away) == 1, topic
        if topic == "folders":
            sync = machine.commands[machine.position("roots sync")]
            assert "--kind seriale=movies" in sync and "music" not in sync, "jeden brakujący folder odrzuciłby całe polecenie"
    roots = tomllib.loads(machine.read(debian.CONFIG))["roots"]
    assert roots == {"music": {"path": "/srv/media/music"}, "seriale": {"path": "/srv/media/seriale"}}
    status = machine.install("--status", env={**RUNNING, **trouble})
    assert "music: /srv/media/music  [Muzyka]  niedostępny" in status.stdout
    assert "seriale: /srv/media/seriale  [Filmy]\n" in status.stdout

    # A new folder still has to be there, and an update still needs its space.
    missing = _change(machine, "folders", folders.replace("seriale", "nie-ma"), **trouble)
    assert missing.returncode == 2 and "folder /srv/media/nie-ma nie istnieje" in missing.stdout and away not in missing.stdout.split("[x]", 1)[1]
    update = _change(machine, "update", 'flow = "update"\n', **trouble)
    assert update.returncode == 2 and "tylko 900 MB wolne" in update.stdout and _changed(machine) == []


def test_only_a_folder_that_is_not_there_is_forgiven(tmp_path: Path) -> None:
    """One the service may not read, or an answer that is no list, still stops the change."""
    machine = Machine(tmp_path)
    (machine.root / "srv/media/music/utwor.flac").unlink()
    machine.path("/srv/media/music").rmdir()
    script = machine.base / "away.sh"
    script.write_text(
        "set -euo pipefail\n"
        "THX_INSTALLER=" + (PROJECT_ROOT / "installer").as_posix().join("''") + "\n"
        "SYS=" + machine.root.as_posix().join("''") + "\ndeclare -A A=()\n"
        'for library in common steps-system; do source "$THX_INSTALLER/debian/lib/$library.sh"; done\n'
        "A[folders.count]=2; A[folders.0.id]=music; A[folders.0.path]=/srv/media/music; A[folders.1.id]=films; A[folders.1.path]=/srv/media/films\n"
        'while IFS= read -r answer; do if only_away_folders "$answer"; then echo yes; else echo no; fi; done\n',
        encoding="utf-8", newline="\n",
    )
    answers_ = ['{"status":"not_ready","unavailable_roots":["music"]}', '{"status":"not_ready","unavailable_roots":["films"]}',
                '{"status":"not_ready","unavailable_roots":["music", "films"]}', '{"status":"not_ready","unavailable_roots":[]}', "Bad gateway", ""]
    result = machine.script(script, stdin="\n".join(answers_) + "\n")
    assert result.stdout.split() == ["yes", "no", "no", "no", "no", "no"], _said(result)


def test_an_older_package_is_refused_and_the_question_names_both_versions(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "C").returncode == 0
    recorded, state = machine.path(debian.STATE_FILE), _state(machine)
    here = state["product_version"]
    recorded.write_text(json.dumps({**state, "product_version": "9.9.9"}), encoding="utf-8")
    refused = _change(machine, "update", 'flow = "update"\n')
    assert refused.returncode == 2 and f"Ta paczka jest starsza ({here}) niż zainstalowany serwer (9.9.9)" in refused.stdout
    assert "release-debian.sh --rollback" in refused.stdout and _changed(machine) == []

    recorded.write_text(json.dumps({**state, "product_version": "0.9.0"}), encoding="utf-8")
    asked = machine.install("--reconfigure", "update", env={**RUNNING, "TRYHACKX_UI": "plain"}, stdin="n\n")
    assert asked.returncode == 1 and f"Zainstalowana wersja: 0.9.0. Wersja w tej paczce: {here}." in asked.stdout
    # The release that runs is asked first: the record misses an update made with release-debian.sh alone.
    machine.path(debian.PREFIX + "/current/pyproject.toml").write_text('[project]\nversion = "9.9.9"\n', encoding="utf-8")
    assert _change(machine, "update", 'flow = "update"\n').returncode == 2


def test_a_dropped_connection_undoes_a_half_made_change(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "P").returncode == 0
    before, state = machine.digest(), _state(machine)
    public = ACCESS + 'mode = "direct"\nhost_name = "media.example.org"\nacme_agree_tos = true\n'
    dropped = _change(machine, "access", public, THX_STUB_CERTBOT_SIGNAL="HUP", THX_STUB_UFW="active")
    assert dropped.returncode == 129, _said(dropped)
    after = machine.digest()
    changed = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
    kept = ("var/log/", "var/backups/", "etc/tryhackx-media-server/config.backup-", "etc/tryhackx-media-server/installer.json")
    assert not {name for name in changed if not name.startswith(kept)}
    now = _state(machine)
    assert {key: now[key] for key in ("access", "apache")} == {key: state[key] for key in ("access", "apache")}
    assert now["firewall"] == state["firewall"]
    log = "".join(path.read_text(encoding="utf-8") for path in machine.path("/var/log").glob("tryhackx-media-setup-*.log"))
    assert "Przywracam poprzednią konfigurację dostępu" in log


def test_an_answers_file_changes_only_what_it_says(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    install = ('flow = "install"\n\n[access]\nmode = "lan"\n\n[[folders]]\npath = "/srv/media/music"\nkind = "music"\n\n'
               '[admin]\nusername = "jan"\n\n[firewall]\nmanage = false\n')
    first = machine.install("--answers", _answers(machine, "install.toml", install), env={"TRYHACKX_ADMIN_PASSWORD": PASSWORD})
    assert first.returncode == 0, _said(first)
    # The running service holds 8765; the next free port is no answer to a question nobody asked.
    busy = {"THX_STUB_BUSY": "8765"}
    changed = _change(machine, "access", ACCESS + 'mode = "direct"\nhost_name = "media.example.org"\ncertificate = "selfsigned"\n', **busy)
    assert changed.returncode == 0, _said(changed)
    assert not [line for line in machine.commands if line.startswith("ufw ") and line not in ("ufw status", "ufw show added")]
    assert "http://127.0.0.1:8765/" in machine.read(f"{debian.SITES_AVAILABLE}/{debian.HTTPS_SITE}.conf")
    assert _state(machine)["firewall"]["manage"] is False

    folders = 'flow = "folders"\n\n[[folders]]\npath = "/srv/media/films"\nkind = "movies"\n\n[options]\nservice_port = %s\n'
    same = _change(machine, "folders", folders % 8765, **busy)
    assert same.returncode == 0 and "http://127.0.0.1:8765/health/ready" in same.stdout
    other = _change(machine, "folders", folders % 9000, **busy)
    assert other.returncode == 2 and "port usługi jest ustalony przy instalacji (8765)" in other.stdout and _changed(machine) == []


def test_enter_through_a_change_keeps_what_was_set(tmp_path: Path) -> None:
    """Another domain, and Enter for the rest: an extra port, a refused fail2ban and a refused firewall stay as they were."""
    machine = Machine(tmp_path)
    install = ('flow = "install"\n\n[access]\n%s\n[[folders]]\npath = "/srv/media/music"\nkind = "music"\n\n[admin]\nusername = "jan"\n\n%s')
    public = install % ('mode = "direct"\nhost_name = "media.example.org"\nacme_agree_tos = true\n',
                        '[firewall]\nextra_ports = ["8080/tcp"]\n\n[options]\nfail2ban = false\n')
    assert machine.install("--answers", _answers(machine, "install.toml", public), env={"TRYHACKX_ADMIN_PASSWORD": PASSWORD}).returncode == 0
    keys = "\n".join(["", "film.example.org", "", "", "", "", "", ""]) + "\n"
    machine.forget_commands()
    changed = machine.install("--reconfigure", "access", env={**RUNNING, "TRYHACKX_UI": "plain", "THX_STUB_UFW": "active"}, stdin=keys)
    assert changed.returncode == 0, _said(changed)
    state = _state(machine)
    assert state["access"]["host_name"] == "film.example.org" and state["fail2ban"] == {"installed": False}
    assert state["firewall"]["extra_ports"] == ["8080/tcp"] and "allow 8080/tcp comment tryhackx-media" in state["firewall"]["rules"]
    assert not [line for line in machine.commands if line.startswith("ufw delete")]
    # A record from before the ports were kept in it: read off the rules.
    old = {**state, "firewall": {key: state["firewall"][key] for key in ("managed", "enabled_by_installer", "rules")}}
    machine.path(debian.STATE_FILE).write_text(json.dumps(old), encoding="utf-8")
    again = machine.install("--reconfigure", "access", env={**RUNNING, "TRYHACKX_UI": "plain", "THX_STUB_UFW": "active"}, stdin=keys)
    assert again.returncode == 0 and _state(machine)["firewall"]["extra_ports"] == ["8080/tcp"], _said(again)

    private = Machine(tmp_path / "private")
    vps = install % ('mode = "vps"\nhost_name = "media.example.org"\nvps_addresses = ["203.0.113.10"]\nhome_address = "198.51.100.7"\nallow_lan = true\n',
                     "[firewall]\nmanage = false\n")
    assert private.install("--answers", _answers(private, "install.toml", vps), env={"TRYHACKX_ADMIN_PASSWORD": PASSWORD}).returncode == 0
    private.forget_commands()
    keys = "\n".join(["", "", "", "198.51.100.8", "", "", "", "", "", ""]) + "\n"
    moved = private.install("--reconfigure", "access", env={**RUNNING, "TRYHACKX_UI": "plain"}, stdin=keys)
    assert moved.returncode == 0, _said(moved)
    state = _state(private)
    assert state["access"]["home_address"] == "198.51.100.8" and state["access"]["allow_lan"] is True and state["firewall"]["manage"] is False
    assert "ufw --force enable" not in private.commands


def test_the_owners_firewall_rules_survive_an_uninstall(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    own = {"THX_STUB_UFW": "active", "THX_STUB_UFW_ADDED": "ufw allow 80/tcp"}
    installed = _install(machine, "S", env=own)
    assert installed.returncode == 0 and "ufw allow 80/tcp - taką regułę dodał już ktoś wcześniej" in installed.stdout
    assert "ufw allow 443/tcp comment tryhackx-media" in machine.commands and "ufw allow 80/tcp comment tryhackx-media" not in machine.commands
    removed = _change(machine, "--uninstall", 'flow = "uninstall"\n', **own)
    assert removed.returncode == 0, _said(removed)
    assert [line for line in machine.commands if line.startswith("ufw delete")] == ["ufw delete allow 443/tcp comment tryhackx-media"]


def test_ssh_stays_open_on_every_port_it_answers_on(tmp_path: Path) -> None:
    """`sshd -T` reads the file; the sshd that runs may still hold the port the file had before."""
    machine = Machine(tmp_path)
    result = _install(machine, "S", "--dry-run", password=False, env={"THX_STUB_SSH_PORT": "22", "THX_STUB_SSHD_LISTENS": "2222",
                                                                      "SSH_CONNECTION": "198.51.100.4 50000 203.0.113.80 2200"})
    for port in (22, 2200, 2222):
        assert f"(dry-run) ufw allow {port}/tcp comment tryhackx-media-reach" in result.stdout, port


def test_open_internal_routes_are_an_error_not_a_remark(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    result = _install(machine, "C", env={"THX_STUB_HTTP_INTERNAL": "200"})
    assert result.returncode == 1 and "Gotowe. Serwer jest zainstalowany." not in result.stdout
    assert "sprawdzenie wykazało błąd" in result.stdout and "odpowiada 200 zamiast 403" in result.stdout
    assert _state(machine)["install_completed"] is True


FOLDERS = 'flow = "folders"\n\n[[folders]]\npath = "/srv/media/music"\nkind = "music"\n\n[[folders]]\npath = "/srv/media/seriale"\nkind = "movies"\n'


def test_folders_the_service_does_not_accept_are_taken_back(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "C").returncode == 0
    before = machine.read(debian.CONFIG)
    # The service cannot read the new folder; a disk that is not there would be another matter.
    failed = _change(machine, "folders", FOLDERS, THX_STUB_UNAVAILABLE="seriale", TRYHACKX_SERVICE_WAIT="0")
    assert failed.returncode == 1 and "Przywracam poprzednią listę folderów" in failed.stdout
    assert machine.read(debian.CONFIG) == before
    assert machine.commands.count("systemctl restart tryhackx-media-transfer.service") == 2
    assert not [line for line in machine.commands if "roots sync" in line]


def test_a_file_edited_by_hand_survives_an_update(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "S").returncode == 0
    jail, site = machine.path(debian.FAIL2BAN_JAIL), machine.path(f"{debian.SITES_AVAILABLE}/{debian.HTTP_SITE}.conf")
    jail.write_text(jail.read_text(encoding="utf-8") + "ignoreip = 198.51.100.4\n", encoding="utf-8", newline="\n")
    kept = _change(machine, "update", 'flow = "update"\n', THX_STUB_UFW="active")
    assert kept.returncode == 0, _said(kept)
    assert "ignoreip = 198.51.100.4" in jail.read_text(encoding="utf-8") and "zmieniono ręcznie, więc zostaje" in kept.stdout
    assert "ignoreip = 198" not in jail.with_name(jail.name + ".new").read_text(encoding="utf-8")
    assert "systemctl reload fail2ban" not in machine.commands

    # A file nobody edited follows the new version: as if the last one had written another line.
    old = site.read_text(encoding="utf-8").replace("ServerName", "# starsza wersja\n    ServerName", 1)
    site.write_text(old, encoding="utf-8", newline="\n")
    recorded = _state(machine)
    entry = next(item for item in recorded["sums"] if item["path"].endswith(site.name))
    entry["sum"] = hashlib.sha256(site.read_bytes()).hexdigest()
    machine.path(debian.STATE_FILE).write_text(json.dumps(recorded), encoding="utf-8")
    followed = _change(machine, "update", 'flow = "update"\n', THX_STUB_UFW="active")
    assert followed.returncode == 0 and "starsza wersja" not in site.read_text(encoding="utf-8"), _said(followed)


def test_a_change_finishes_an_installation_that_stopped(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "S", env={"THX_STUB_CERTBOT": "1"}).returncode == 1
    alone = _change(machine, "access", ACCESS + 'mode = "lan"\n')
    assert alone.returncode == 1 and "Instalacja nie doszła do końca" in _said(alone) and _changed(machine) == []
    keys = "\n".join(["3", "", "", "", "jan", "", PASSWORD, PASSWORD, "", ""]) + "\n"
    machine.forget_commands()
    finished = machine.install("--reconfigure", "access", env={**RUNNING, "TRYHACKX_UI": "plain"}, stdin=keys)
    assert finished.returncode == 0, _said(finished)
    assert "najpierw ją dokończę" in finished.stdout and _state(machine)["install_completed"] is True
    assert "systemctl enable --now tryhackx-media-maintenance.timer tryhackx-media-digest.timer" in machine.commands


def test_an_uninstall_without_the_configuration_still_knows_the_database(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    drop = 'flow = "uninstall"\n\n[uninstall]\ndrop_database = true\nconfirm_database = "media_server"\n'
    assert _install(machine, "C").returncode == 0
    record = machine.read(debian.STATE_FILE)
    machine.path(debian.CONFIG).unlink()
    machine.path(debian.STATE_FILE).unlink()
    unknown = _change(machine, "--uninstall", drop)
    assert unknown.returncode == 1 and "nie wiadomo, jak nazywa się baza" in _said(unknown) and _changed(machine) == []
    machine.path(debian.STATE_FILE).write_text(record, encoding="utf-8")
    removed = _change(machine, "--uninstall", drop)
    assert removed.returncode == 0, _said(removed)
    assert "DROP DATABASE IF EXISTS `media_server`;" in machine.sql and len([line for line in machine.sql if line.startswith("DROP USER")]) == 4
    assert not machine.path(debian.PREFIX).exists()


def test_a_database_that_was_there_before_is_pointed_out_and_stays(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    found = {"THX_STUB_DB_EXISTS": "1", "THX_STUB_DB_TABLES": "48", "THX_STUB_DB_ACCOUNT": "1"}
    installed = _install(machine, "C", env=found)
    assert installed.returncode == 0, _said(installed)
    before_the_change = installed.stdout[: installed.stdout.index("--- [1/")]
    assert "baza „media_server” już istnieje i ma tabele (48)" in before_the_change and "konto bazy „media_server” już istnieje" in before_the_change
    assert _state(machine)["database"]["created_by_installer"] is False and _state(machine)["database"]["account_by_installer"] is False
    drop = "[uninstall]\ndrop_database = true\nconfirm_database = \"media_server\"\n"
    refused = _change(machine, "--uninstall", drop)
    assert refused.returncode == 1 and "nie założył ten instalator, więc zostaje" in _said(refused) and _changed(machine) == []
    removed = _change(machine, "--uninstall", "[uninstall]\nremove_data = false\n")
    assert removed.returncode == 0 and machine.sql == [] and 'sudo mariadb -e "DROP DATABASE media_server"' in removed.stdout


def test_an_account_that_was_there_before_outlives_the_database(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "C", env={"THX_STUB_DB_ACCOUNT": "1"}).returncode == 0
    removed = _change(machine, "--uninstall", '[uninstall]\ndrop_database = true\nconfirm_database = "media_server"\n')
    assert removed.returncode == 0, _said(removed)
    assert [line.split()[4] for line in machine.sql if line.startswith("DROP USER")] == ["'media_server_ddl'@'localhost';", "'media_server_ddl'@'127.0.0.1';"]


def test_a_password_is_measured_in_characters(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    short = _install(machine, "C", env={"TRYHACKX_ADMIN_PASSWORD": "żółwżółwżół", "LC_ALL": "C"})
    assert short.returncode == 2 and "at least 12 characters" in short.stdout, _said(short)
    assert _install(machine, "C", env={"TRYHACKX_ADMIN_PASSWORD": "żółwżółwżółw", "LC_ALL": "C"}).returncode == 0


def test_an_update_narrows_the_rights_an_older_version_gave(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "C").returncode == 0
    nothing = _change(machine, "update", "")
    assert nothing.returncode == 0 and machine.sql == [] and "Prawa kont w bazie" in nothing.stdout, _said(nothing)
    narrowed = _change(machine, "update", "", THX_STUB_DB_OLD_RIGHTS="4", THX_STUB_ROOTS_LIST="0")
    assert narrowed.returncode == 0 and "ma prawa tylko do swojej bazy" in narrowed.stdout, _said(narrowed)
    assert machine.sql == debian.rights_sql(name="media_server", user="media_server", ddl_user="media_server_ddl").splitlines()
    # The account cannot open its database after the change: the old rights come back, and the update goes on.
    returned = _change(machine, "update", "", THX_STUB_DB_OLD_RIGHTS="4", THX_STUB_ROOTS_LIST="1")
    assert returned.returncode == 0 and "zostają takie, jak były" in returned.stdout, _said(returned)
    assert machine.sql[8:] == debian.rights_sql(name="media_server", user="media_server", ddl_user="media_server_ddl", back=True).splitlines()
    literal = _change(machine, "update", "", THX_STUB_DB_OLD_RIGHTS="4", THX_STUB_DB_LITERAL="partial_revokes\tON\n")
    assert literal.returncode == 0 and machine.sql == [], _said(literal)


def test_a_second_administrator_does_not_replace_the_first_in_the_record(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "C").returncode == 0
    assert _change(machine, "admin", 'flow = "admin"\n\n[admin]\nusername = "ola"\n').returncode == 0
    assert _state(machine)["admin"] == "jan"


@pytest.mark.skipif(os.name == "nt", reason="dowiązania")
def test_a_link_into_a_home_folder_is_seen_through(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    (machine.root / "home/jan/films").mkdir()
    (machine.root / "mnt/dysk/films").mkdir(parents=True)
    for name, target in (("dom", "home/jan/films"), ("dysk", "mnt/dysk/films"), ("drugi", "mnt/dysk/films")):
        (machine.root / "srv/media" / name).symlink_to(machine.root / target)
    sysroot = machine.root.as_posix()
    assert debian.linked_folder_problems(["/srv/media/dysk"], sysroot) == []
    assert debian.linked_folder_problems(["/srv/media/dom"], sysroot) == [answers.problem("folder.link", "/srv/media/dom", "/home/jan/films")]
    assert [entry["code"] for entry in debian.linked_folder_problems(["/srv/media/dysk", "/srv/media/drugi"], sysroot)] == ["folder.duplicate"]
    text = 'flow = "install"\n\n[access]\nmode = "local"\n\n[[folders]]\npath = "/srv/media/dom"\nkind = "movies"\n\n[admin]\nusername = "jan"\n'
    refused = machine.install("--answers", _answers(machine, "link.toml", text), env={"TRYHACKX_ADMIN_PASSWORD": PASSWORD})
    assert refused.returncode == 2 and "to dowiązanie do /home/jan/films" in refused.stdout


def test_the_configuration_is_replaced_whole_and_five_copies_stay(tmp_path: Path) -> None:
    config = tmp_path / "config.local.toml"
    config.write_text('[server]\nport = 8765\n[roots.a]\npath = "/srv/0"\n', encoding="utf-8")
    if os.name != "nt":
        config.chmod(0o640)
    seen = config.stat().st_ino
    for number in range(1, 8):
        answer = helper_cli.run("config-roots", {"config": str(config), "project_root": str(PROJECT_ROOT), "roots": [{"id": "a", "path": f"/srv/{number}"}]})
        assert answer["ok"] and answer["changed"], answer
    copies = sorted(tmp_path.glob("config.backup-*.local.toml"))
    assert len(copies) == 5 and not list(tmp_path.glob(".*.tmp"))
    assert {re.search(r"/srv/(\d)", copy.read_text(encoding="utf-8"))[1] for copy in copies} == {"2", "3", "4", "5", "6"}
    assert tomllib.loads(config.read_text(encoding="utf-8"))["roots"] == {"a": {"path": "/srv/7"}}
    if os.name != "nt":
        assert config.stat().st_mode & 0o777 == 0o640 and config.stat().st_ino != seen


@pytest.mark.parametrize(("address", "reach"), [
    ("192.168.1.20", "private"), ("10.8.0.2", "private"), ("fd00::1", "private"), ("100.64.3.4", "cgnat"),
    ("100.128.0.1", ""), ("198.51.100.7", ""), ("2001:db8::7", ""), ("dom.example.org", ""),
])
def test_a_home_address_nobody_outside_reaches_is_pointed_out(address: str, reach: str) -> None:
    assert vpsbundle.home_reach(address) == reach
    _plan_p, problems, warnings = _plan({**VPS_ACCESS, "home_address": address})
    assert problems == [] and [code for code in warnings if code.startswith("plan.home_")] == ([f"plan.home_{reach}"] if reach else [])


def test_back_shows_the_page_before_with_what_was_typed(tmp_path: Path) -> None:
    machine = Machine(tmp_path, with_whiptail=True)
    replies = machine.base / "replies.txt"
    replies.write_text("\n".join([
        "direct", "media.example.org", "letsencrypt", "to-nie-adres", "admin@example.org", "<yes>", "<yes>",
        "<cancel>",                                                          # folders: back
        "direct", "media.example.org", "letsencrypt", "", "<yes>", "<yes>",
        "add", "/srv/media/music", "music", "done", "jan", "", PASSWORD, PASSWORD, "<yes>", "<yes>",
    ]) + "\n", encoding="utf-8", newline="\n")
    result = machine.install("--dry-run", env={"TRYHACKX_UI": "whiptail", "THX_STUB_WHIPTAIL": replies.as_posix()})
    assert result.returncode == 0, _said(result)
    calls = [line for line in machine.commands if line.startswith("whiptail ")]
    assert sum("Skąd serwer ma być osiągalny?" in line for line in calls) == 2
    assert sum("nie wygląda na adres e-mail" in line for line in calls) == 1
    # What was typed the first time is what the field holds the second time.
    names = [line for line in machine.log.read_text(encoding="utf-8").split("whiptail ") if "--inputbox" in line and "Domena" in line.split("--inputbox")[0]]
    assert len(names) == 2 and names[1].rstrip().endswith("media.example.org")


def test_what_stands_in_the_way_is_said_right_after_the_choice(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    busy = machine.install("--dry-run", env={"TRYHACKX_UI": "plain", "THX_STUB_PORT80": "nginx"}, stdin="4\n0\n")
    assert busy.returncode == 1 and "port 80 jest zajęty przez program „nginx”" in busy.stdout
    assert "Foldery z mediami" not in busy.stdout and "Przerwano. Niczego nie zmieniono." in busy.stdout

    machine.path("/etc/apache2/sites-enabled/inna-ssl.conf").write_text("<VirtualHost *:443>\n</VirtualHost>\n", encoding="utf-8")
    other = machine.install("--dry-run", env={"TRYHACKX_UI": "plain"}, stdin="2\nn\n0\n")
    assert "Na porcie 443 odpowiada już inna strona tego komputera (inna-ssl" in other.stdout and "Domena" not in other.stdout.split("Wyłączyć ją?", 1)[1]


def test_a_clone_is_built_when_nobody_says_otherwise(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    keys = ["", "4", "1", "/srv/media/music", "", "", "jan", "", PASSWORD, PASSWORD, ""]
    result = machine.install("--dry-run", env={"TRYHACKX_UI": "plain", "TRYHACKX_SOURCE_LAYOUT": "clone"}, stdin="\n".join(keys) + "\n")
    assert result.returncode == 0, _said(result)
    assert result.stdout.index("Budowanie interfejsu") < result.stdout.index("Skąd serwer ma być osiągalny?") and "--build-frontend" in result.stdout


def test_the_vps_commands_can_be_pasted_as_they_are(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "P").returncode == 0
    key = machine.path("/home/jan/.ssh/id_ed25519")
    key.parent.mkdir(parents=True)
    key.write_text("stand-in\n", encoding="ascii")
    environment = {**RUNNING, "TRYHACKX_UI": "plain", "SUDO_USER": "jan"}
    # Over SSH, on another port, with the key of the person behind sudo offered by itself; the sending fails.
    asked = machine.install("--reconfigure", "vps", env={**environment, "THX_STUB_SSH": "255"}, stdin="1\nadmin\n2222\n\nt\n")
    assert asked.returncode == 0, _said(asked)
    script = f"{debian.BUNDLE_DIR}/vps-setup.sh"
    assert f"sudo scp -P 2222 -i /home/jan/.ssh/id_ed25519 {script} admin@203.0.113.10:" in asked.stdout
    assert "sudo ssh -t -p 2222 -i /home/jan/.ssh/id_ed25519 admin@203.0.113.10 'sudo bash vps-setup.sh --lang pl'" in asked.stdout
    assert "Serwer w domu jest gotowy, VPS jeszcze nie." in asked.stdout and "\nGotowe.\n" not in asked.stdout
    sent = next(line for line in machine.commands if line.startswith("scp "))
    assert "/home/jan/.ssh/id_ed25519" in sent and "BatchMode" not in sent and sent.endswith("admin@203.0.113.10:vps-setup.sh")
    # Without a person the code says it, the way vps-setup.sh does.
    ssh = ('[vps]\nrun = "ssh"\nssh_identity_file = "/home/jan/.ssh/id_ed25519"\n'
           'ssh_host_fingerprint = "SHA256:StandInFingerprintOfTheVpsForTestsOnly00000"\n')
    alone = _change(machine, "vps", ssh, THX_STUB_SSH="1")
    assert alone.returncode == 3 and "VPS jeszcze nie" in alone.stdout and "BatchMode=yes" in " ".join(machine.commands)
    down = _change(machine, "vps", ssh, THX_STUB_VPS_DOWN="1")
    assert down.returncode == 1 and "203.0.113.10" in _said(down) and not [line for line in machine.commands if line.startswith("scp ")], _said(down)
    assert _change(machine, "vps", ssh).returncode == 0
    mismatched = _change(machine, "vps", 'flow = "access"\n\n' + ssh)
    assert mismatched.returncode == 2 and 'plik jest dla flow = "access", a polecenie mówi: vps' in mismatched.stdout


def test_leaving_a_shape_says_what_stays_behind(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    two = _answers(machine, "two.toml", (EXAMPLES / "answers-private-vps.toml").read_text(encoding="utf-8").replace(
        '["203.0.113.10"]', '["203.0.113.10", "2001:db8::10"]'))
    installed = machine.install("--answers", two, env={"TRYHACKX_ADMIN_PASSWORD": PASSWORD})
    assert installed.returncode == 0, _said(installed)
    assert "rekord DNS typu A dla media.example.org ma wskazywać na VPS (203.0.113.10)" in installed.stdout
    assert "rekord DNS typu AAAA dla media.example.org ma wskazywać na VPS (2001:db8::10)" in installed.stdout
    same = _change(machine, "access", '[access]\nhome_address = "198.51.100.8"\n')
    assert same.returncode == 0 and "vps-setup.sh --remove" not in same.stdout, _said(same)
    public = _change(machine, "access", '[access]\nmode = "direct"\nacme_agree_tos = true\n')
    assert public.returncode == 0 and public.stdout.count("sudo bash vps-setup.sh --remove") == 2, "przed zgodą i na końcu"
    assert machine.path(debian.RENEW_HOOK).exists()
    home = _change(machine, "access", '[access]\nmode = "lan"\n')
    assert home.returncode == 0 and "sudo certbot delete --cert-name media.example.org" in home.stdout
    assert not machine.path(debian.RENEW_HOOK).exists()


def test_an_uninstall_without_ufw_takes_fail2ban_files_too(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "S", env={"THX_STUB_NFT_RULESET": NFT_OWN_RULES}).returncode == 0
    (machine.bin / "ufw").unlink()
    assert machine.path(debian.FAIL2BAN_JAIL).exists()
    removed = _change(machine, "--uninstall", "[uninstall]\nremove_data = false\n", THX_STUB_ACTIVE="apache2 mariadb fail2ban")
    assert removed.returncode == 0, _said(removed)
    assert not machine.path(debian.FAIL2BAN_JAIL).exists() and not machine.path(debian.FAIL2BAN_FILTER).exists()
    assert "systemctl reload fail2ban" in machine.commands


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="test uruchomiony jako root")
def test_a_run_without_root_leaves_no_lock_behind(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    lock = machine.path("/run/tryhackx-media-setup.lock")
    refused = _install(machine, "C", env={"TRYHACKX_ASSUME_ROOT": "0"})
    assert refused.returncode == 2 and "instalator trzeba uruchomić jako root" in refused.stdout
    assert not lock.exists() and "flock" not in " ".join(machine.commands)

    busy = _install(machine, "C", env={"THX_STUB_FLOCK": "1"})
    assert busy.returncode == 1 and "Instalator już działa w innym oknie" in _said(busy) and machine.mutations() == []
    lock.unlink()
    lock.mkdir()
    closed = _install(machine, "C")
    assert closed.returncode == 1 and "Nie można założyć pliku blokady" in _said(closed)
    assert "tryhackx-media-setup.lock" in _said(closed) and "common.sh" not in _said(closed)


def test_an_answers_file_with_a_password_or_a_typo_stops_before_anything_is_looked_at(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    bad = _answers(machine, "bad.toml", 'flow = "install"\n\n[access]\nmode = "lan"\nhost = "x"\n\n[[folders]]\npath = "/home/jan/music"\n'
                   'kind = "music"\n\n[admin]\nusername = "jan"\npassword = "hunter2hunter2"\n')
    result = machine.install("--answers", bad)
    assert result.returncode == 2
    for expected in ("zawiera błędy", "nieznany klucz „access.host”", "leży w /home", "hasła nie podaje się w pliku odpowiedzi"):
        assert expected in result.stdout, expected
    assert "hunter2hunter2" not in _said(result)
    assert machine.commands == []
    # The file may name the language of the run; --lang on the command line wins over it.
    english = _answers(machine, "english.toml", 'flow = "install"\nlanguage = "en"\n\n[access]\nmode = "lan"\nhost = "x"\n')
    result = machine.install("--answers", english)
    assert result.returncode == 2 and "has errors" in result.stdout and 'unknown key "access.host"' in result.stdout
    result = machine.install("--answers", english, "--lang", "pl")
    assert result.returncode == 2 and "zawiera błędy" in result.stdout and "nieznany klucz „access.host”" in result.stdout
    missing = machine.install("--answers", (machine.base / "no-such.toml").as_posix())
    assert missing.returncode == 1 and "Nie można odczytać pliku odpowiedzi" in _said(missing)


@pytest.mark.parametrize(("shape", "failure", "code", "sentence"), [
    ("S", {"THX_STUB_PORT443": "nginx"}, 2, "port 443 jest zajęty przez program „nginx”"),
    ("C", {"THX_STUB_FREE_MB": "200"}, 2, "tylko 200 MB wolne"),
    ("C", {"THX_STUB_PHP_MISSING": "pdo_mysql "}, 1, "PHP nie ma rozszerzeń, bez których aplikacja nie działa: pdo_mysql"),
    ("C", {"THX_STUB_DB_FAILS": "1"}, 1, "Nie udało się utworzyć bazy albo kont"),
    ("C", {"THX_STUB_RELEASE_FAILS": "1"}, 1, "Wydanie nie powiodło się"),
    ("C", {"THX_STUB_HEALTH": "1", "TRYHACKX_SERVICE_WAIT": "1"}, 1, "Usługa nie odpowiada na porcie 8765"),
    ("C", {"THX_STUB_RUNUSER": "1"}, 1, "Nie udało się zapisać rodzajów folderów w katalogu"),
    ("C", {"THX_STUB_OFFLINE": "1"}, 0, "nie udało się rozwiązać nazwy deb.debian.org"),
    ("S", {"THX_STUB_LISTENERS": "8123"}, 0, "8123/tcp"),
], ids=["port-443", "disk", "php", "database", "release", "service", "catalogue", "offline", "another-service"])
def test_every_failure_is_named_and_leaves_no_site_half_made(tmp_path: Path, shape: str, failure: dict, code: int, sentence: str) -> None:
    machine = Machine(tmp_path)
    result = _install(machine, shape, env=failure)
    assert result.returncode == code and sentence in _said(result), _said(result)
    if code:
        assert [path.name for path in machine.path("/etc/apache2/sites-enabled").iterdir()] == ["000-default.conf"]
    if code == 2:
        assert machine.mutations() == [], "przeszkoda widoczna z góry zatrzymuje przed pierwszą zmianą"


def test_the_commands_of_the_readme_work_after_an_installation(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    foreign = machine.path("/usr/local/sbin/media-server")
    foreign.parent.mkdir(parents=True)
    foreign.write_text("#!/bin/sh\necho somebody else's\n", encoding="utf-8", newline="\n")
    kept = _install(machine, "C")
    assert kept.returncode == 0 and "somebody else's" in foreign.read_text(encoding="utf-8") and "/usr/local/sbin/media-server nie ma znacznika" in kept.stdout
    foreign.unlink()
    assert _change(machine, "update", 'flow = "update"\n').returncode == 0
    command = foreign.read_text(encoding="utf-8")
    assert command.startswith("#!/bin/sh\n" + debian.MARKER_LINE) and debian.CURRENT in command and debian.CONFIG_DIR in command
    # As root it is the account of the service; the one command that changes tables gets the other configuration.
    program = machine.base / "command.sh"
    program.write_text(command.replace('"$(id -u)" -ne 0', '"${THX_UID:-0}" -ne 0').replace("exec runuser", "echo runuser").replace('exec "$release', 'echo "$release'),
                       encoding="utf-8", newline="\n")
    for arguments, expected in ((["check", "--database"], "runuser -u www-data -- /opt/tryhackx-media-server/current/.venv/bin/python -m media_server "
                                                          "--config /etc/tryhackx-media-server/config.local.toml check --database"),
                                (["migrate"], "/opt/tryhackx-media-server/current/.venv/bin/python -m media_server --config /etc/tryhackx-media-server/config.migrate.toml migrate")):
        said = subprocess.run([machine.bash, program.as_posix(), *arguments], capture_output=True, text=True, check=True).stdout
        assert said.splitlines()[0] == expected
    refused = subprocess.run([machine.bash, program.as_posix(), "check"], capture_output=True, text=True, check=False, env={**os.environ, "THX_UID": "1000"})
    assert refused.returncode == 1 and refused.stderr.strip() == "sudo media-server check"
    assert _change(machine, "--uninstall", 'flow = "uninstall"\n').returncode == 0 and not foreign.exists()


def test_every_switch_of_the_stand_ins_has_a_test() -> None:
    switches: set[str] = set()
    for stand_in in (PROJECT_ROOT / "tests" / "debian_stubs").iterdir():
        switches.update(re.findall(r"THX_STUB_[A-Z0-9_]+", stand_in.read_text(encoding="utf-8")))
    tests = "".join(path.read_text(encoding="utf-8") for path in Path(__file__).parent.glob("test_*.py"))
    # The log is the harness's own.
    assert sorted(switch for switch in switches - {"THX_STUB_LOG"} if switch not in tests) == []


def test_whoever_installs_from_outside_the_home_keeps_ssh(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "P", env={"THX_STUB_SSH_CLIENT": "198.51.100.9"}).returncode == 0
    assert machine.position("ufw allow proto tcp from 198.51.100.9 to any port 22") < machine.position("ufw --force enable")


def test_migrations_alone_come_after_a_copy_of_the_database(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert _install(machine, "C").returncode == 0
    migrated = _change(machine, "migrate", 'flow = "migrate"\n')
    assert migrated.returncode == 0, _said(migrated)
    commands = machine.commands
    assert machine.position("mariadb-dump --protocol=socket") < next(index for index, line in enumerate(commands) if line.endswith(" migrate"))
    failed = _change(machine, "migrate", 'flow = "migrate"\n', THX_STUB_DUMP_FAILS="1")
    assert failed.returncode == 1 and not [line for line in machine.commands if line.endswith(" migrate")], _said(failed)


def test_a_machine_that_cannot_take_the_installation_is_told_so_first(tmp_path: Path) -> None:
    other = Machine(tmp_path / "fedora", os_release='PRETTY_NAME="Fedora Linux 43"\nID=fedora\nVERSION_ID=43\n')
    refused = _install(other, "C")
    assert refused.returncode == 2 and "to nie jest Debian" in refused.stdout and other.mutations() == []

    older = Machine(tmp_path / "bookworm", os_release='PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\nID=debian\nVERSION_ID="12"\n')
    asked = _install(older, "C")
    assert asked.returncode == 1 and "options.allow_unsupported_os = true" in _said(asked) and older.mutations() == []

    busy = Machine(tmp_path / "busy")
    taken = _install(busy, "S", env={"THX_STUB_PORT80": "nginx"})
    assert taken.returncode == 2 and "port 80 jest zajęty przez program „nginx”" in taken.stdout and busy.mutations() == []

    nothing = Machine(tmp_path / "nothing")
    status = nothing.install("--status")
    assert status.returncode == 0 and "nie ma instalacji" in status.stdout
    assert nothing.install("--reconfigure", "kolory").returncode == 2


def test_a_person_is_led_through_the_questions_and_wrong_answers_are_explained(tmp_path: Path) -> None:
    """The plain-prompt wizard (no whiptail): the answers arrive on standard input, as typed."""
    machine = Machine(tmp_path)
    typed = [
        "2",                        # access: P
        "media",                    # not a domain
        "media.example.org",
        "vps.example.org",          # a name where an address is needed
        "203.0.113.10",
        "203.0.113.10",             # home = VPS
        "198.51.100.7",
        "n",                        # no direct access from the home network
        "",                         # no e-mail for Let's Encrypt
        "t",                        # terms accepted
        "2",                        # the VPS by hand
        "1", "/home/jan/music",    # add a folder: refused
        "/srv/media/music", "",    # ...accepted, kind guessed from the name
        "1", "/srv/media/films", "2",
        "",                         # done (the default once there is a folder)
        "",                         # Filmweb may be asked
        "j",                        # too short a name
        "jan", "",
        "krotkie",                  # too short a password
        PASSWORD, "inne-haslo-administratora",
        PASSWORD, PASSWORD,
        "",                         # firewall: yes
        "",                         # start
    ]
    before = machine.digest()
    result = machine.install("--dry-run", env={"TRYHACKX_UI": "plain"}, stdin="\n".join(typed) + "\n")
    said = _said(result)
    assert result.returncode == 0, said
    for expected in ("== Sposób dostępu", "nie jest poprawną nazwą hosta", "nie jest adresem IP", "to muszą być dwie różne maszyny",
                     "leży w /home", "Co zawiera /srv/media/music?", "  * 1) Muzyka", "3-32 znaki", "co najmniej 12 znaków",
                     "Hasła nie są takie same", "Co zostanie zrobione", "Sposób dostępu: Przez VPS (P)",
                     "Folder: /srv/media/music  [Muzyka]  identyfikator: music", "Folder: /srv/media/films  [Filmy]  identyfikator: films",
                     "Konto administratora: jan", "Tryb próbny zakończony"):
        assert expected in said, expected
    assert PASSWORD not in said and "krotkie" not in said
    assert machine.digest() == before and machine.mutations() == []
    # Backing out at the first question changes nothing and is not an error message.
    cancelled = machine.install("--dry-run", env={"TRYHACKX_UI": "plain"}, stdin="")
    assert cancelled.returncode == 1 and "Przerwano. Niczego nie zmieniono." in _said(cancelled)


def test_an_english_run_says_nothing_in_polish(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    typed = ["2", "media", "media.example.org", "300.1.1.1", "203.0.113.10", "203.0.113.10", "198.51.100.7", "n", "", "y", "2",
             "1", "/srv/media/music", "", "", "jan", "", PASSWORD, PASSWORD, "", ""]
    asked = machine.install("--dry-run", "--lang", "en", env={"TRYHACKX_UI": "plain"}, stdin="\n".join(typed) + "\n")
    said = _said(asked)
    assert asked.returncode == 0 and '"media" is not a valid host name' in said and '"300.1.1.1" is not an IP address' in said, said
    help_text = _said(machine.install("--lang", "en", "--help"))
    # A dry run shows the files it would write; their own comments are Polish.
    for text in (re.sub(r"(?m)^ +\| .*$", "", said), help_text):
        assert re.findall(r".*[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ].*", text) == []
    # One spelling of every option in both languages.
    for text in (help_text, _said(machine.install("--lang", "pl", "--help"))):
        assert "--reconfigure" in text and not re.search(r"--(?:zmien|odnow|odinstaluj|jezyk)", text), text


@pytest.mark.parametrize(("system", "asked", "polish"), [
    ({"LANG": "pl_PL.UTF-8"}, [], True),
    ({"LANG": "en_US.UTF-8"}, [], False),
    ({"LANG": "de_DE.UTF-8"}, [], False),
    ({"LANG": ""}, [], False),
    ({"LANG": "pl_PL.UTF-8", "LC_ALL": "C.UTF-8"}, [], False),
    ({"LANG": "en_US.UTF-8", "LC_MESSAGES": "pl_PL.UTF-8"}, [], True),
    ({"LANG": "pl_PL.UTF-8"}, ["--lang", "en"], False),
    ({"LANG": "en_US.UTF-8"}, ["--lang", "pl"], True),
])
def test_the_installer_speaks_the_language_of_the_system(tmp_path: Path, system: dict[str, str], asked: list[str], polish: bool) -> None:
    said = _said(Machine(tmp_path).install(*asked, "--help", env=system))
    assert ("instalator dla Debiana" in said) is polish and ("the installer for Debian" in said) is not polish, said


def test_an_answers_file_without_a_language_leaves_the_one_of_the_system(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    file = _answers(machine, "bad.toml", 'flow = "install"\n\n[access]\nmode = "lan"\nhost = "x"\n')
    assert 'unknown key "access.host"' in machine.install("--answers", file, env={"LANG": "en_US.UTF-8"}).stdout
    assert "nieznany klucz „access.host”" in machine.install("--answers", file).stdout


@pytest.mark.parametrize(("system", "asked", "expected", "foreign"), [
    ("pl_PL.UTF-8", "en", ["Checking this computer", "The private configuration: ", "== Copying the program", "Done. The server is installed."],
     r".*[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ].*|== (?:Kopia bazy|Migracje|Gotowe)|Sprawdzenie komputera|Pakiety"),
    ("en_US.UTF-8", "pl", ["Sprawdzenie komputera", "Prywatna konfiguracja: ", "== Kopiowanie drzewa", "Gotowe. Serwer jest zainstalowany."],
     r"Checking this computer|== (?:Copying|Migrations|Done)|Packages|Done\."),
], ids=["en", "pl"])
def test_one_language_from_the_beginning_of_an_installation_to_its_end(
    tmp_path: Path, system: str, asked: str, expected: list[str], foreign: str
) -> None:
    machine = Machine(tmp_path)
    release, languages = machine.base / "release.sh", machine.base / "languages.txt"
    release.write_text(f'bash "{(PROJECT_ROOT / "scripts" / "release-debian.sh").as_posix()}" --dry-run "$@" || exit 1\n'
                       f'exec bash "{(STUBS / "release-stub.sh").as_posix()}" "$@"\n', encoding="utf-8", newline="\n")
    (machine.bin / "python3").write_text("#!/bin/sh\nexit 0\n", encoding="ascii", newline="\n")
    (machine.bin / "python3").chmod(0o755)
    result = _install(machine, "P", "--lang", asked, env={
        "LANG": system, "TRYHACKX_RELEASE_SCRIPT": release.as_posix(), "THX_STUB_LANGUAGES": languages.as_posix()})
    said = _said(result)
    assert result.returncode == 0, said
    places = [said.index(sentence) for sentence in expected]
    assert places == sorted(places) and re.findall(foreign, said) == []
    started = [line.split() for line in languages.read_text(encoding="utf-8").splitlines()]
    assert {language for _name, language in started} == {asked} and {"apt-get", "mariadb", "systemctl", "runuser", "ufw"} <= {name for name, _language in started}


def test_the_polish_options_of_older_notes_still_work(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    assert "the installer for Debian" in _said(machine.install("--jezyk", "en", "--pomoc"))
    for old in (["--zmien", "dostep"], ["--odnow"]):
        refused = machine.install(*old, "--na-probe", "--bez-okien")
        assert refused.returncode == 1 and "nie ma" in _said(refused), _said(refused)
    # No topic of this name: told in the spellings the guides use.
    assert "folders, access, admin, update, migrate, vps" in _said(machine.install("--zmien", "kolory"))


def test_every_option_and_topic_of_the_guides_is_one_the_script_takes() -> None:
    source = ENTRY.read_text(encoding="utf-8")
    options = set(re.findall(r"(?<![\w-])(--[a-z-]+)(?=[|)])", source))
    topics = set(re.findall(r"[a-z]+", " ".join(re.findall(r"^    ([a-z|]+)\) TOPIC=", source, re.M))))
    for guide in (PROJECT_ROOT / "README.md", PROJECT_ROOT / "docs" / "INSTALL-DEBIAN.md", INSTALLER / "debian" / "lang" / "en.sh", INSTALLER / "debian" / "lang" / "pl.sh"):
        for call in re.findall(r"install-debian\.sh((?: \[?--[a-z-]+(?: (?!sudo|bash)[a-z]+)?)+)", guide.read_text(encoding="utf-8")):
            assert set(re.findall(r"--[a-z-]+", call)) <= options, (guide.name, call)
            assert set(re.findall(r"--(?:zmien|reconfigure) ([a-z]+)", call)) <= topics, (guide.name, call)


def test_the_same_questions_are_asked_through_whiptail_when_it_is_there(tmp_path: Path) -> None:
    machine = Machine(tmp_path, with_whiptail=True)
    replies = machine.base / "replies.txt"
    replies.write_text("\n".join([
        "direct", "media.example.org", "letsencrypt", "admin@example.org", "<yes>", "<yes>",
        "add", "/srv/media/music", "music", "done", "jan", "", PASSWORD, PASSWORD, "<yes>", "<yes>",
    ]) + "\n", encoding="utf-8", newline="\n")
    # A firewall somebody already switched on (and a ufw that answers in the system's language).
    result = machine.install("--dry-run", "--lang", "en", env={
        "TRYHACKX_UI": "whiptail", "THX_STUB_WHIPTAIL": replies.as_posix(), "THX_STUB_UFW": "active", "THX_STUB_NFT_RULESET": NFT_DOCKER})
    assert result.returncode == 0, _said(result)
    assert replies.read_text(encoding="utf-8") == "", "każda odpowiedź została zużyta przez swoje okno"
    dialogs = [line for line in machine.commands if line.startswith("whiptail ")]
    kinds = [next(option for option in ("--msgbox", "--menu", "--inputbox", "--passwordbox", "--yesno") if option in line) for line in dialogs]
    assert kinds == ["--msgbox", "--menu", "--inputbox", "--menu", "--inputbox", "--yesno", "--yesno", "--menu", "--inputbox", "--menu",
                     "--menu", "--inputbox", "--inputbox", "--passwordbox", "--passwordbox", "--yesno", "--yesno"]
    assert PASSWORD not in "\n".join(dialogs), "hasło nie jest argumentem żadnego okna"
    # What the plan warns of stands at the top of the window that asks for consent (its text spans lines in the log).
    calls = machine.log.read_text(encoding="utf-8")
    consent = calls[calls.rindex("--title What will be done"):]
    assert consent.index("- Docker runs on this computer") < consent.index("What will be done:") < consent.index("Access: Own domain (S)")
    assert "certbot certonly --webroot -w /var/www/tryhackx-media -d media.example.org" in result.stdout
    assert machine.mutations() == []
    # Asked for in English, everything a person reads is English: the windows and the transcript.
    assert "--title How the server is reached" in dialogs[1] and "--yes-button Yes --no-button No" in dialogs[5]
    for expected in ("DRY RUN: nothing will be changed", "Checking this computer", "--- [1/", "Packages",
                     "(dry-run) write /etc/systemd/system/tryhackx-media-transfer.service", "Dry run finished: nothing was changed.",
                     "Next: the DNS A record for media.example.org"):
        assert expected in result.stdout, expected
    assert "Tryb próbny" not in result.stdout and "Sprawdzenie komputera" not in result.stdout
    # A firewall that was already on gets the server's two ports and nothing else.
    assert "(dry-run) ufw allow 80/tcp comment tryhackx-media" in result.stdout
    assert "(dry-run) ufw allow 443/tcp comment tryhackx-media" in result.stdout
    assert "ufw --force enable" not in result.stdout and "ufw allow 22/tcp" not in result.stdout
