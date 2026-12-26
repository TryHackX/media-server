"""``vps-setup.sh`` against a stand-in VPS."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from debian_harness import MUTATING, Machine, _make_certificate, _real_certificate, _setup_script

from installer.setup_helper import debian, vpsbundle

pytestmark = pytest.mark.slow


def test_the_vps_script_parses_and_explains_itself(tmp_path: Path, origin_certificate: str) -> None:
    machine = Machine(tmp_path)
    script = _setup_script(machine, origin_certificate)
    subprocess.run([machine.bash, "-n", script.as_posix()], check=True, capture_output=True)
    shown = machine.script(script, "--help")
    assert shown.returncode == 0 and "--rotate-start" in shown.stdout and "--dry-run" in shown.stdout and "--odnow" not in shown.stdout
    assert vpsbundle.SCRIPT_MARKER not in shown.stdout
    assert machine.script(script, "--no-such-option").returncode == 2
    assert machine.commands == [], "pomoc niczego nie uruchamia"


def test_a_dry_run_on_the_vps_changes_nothing(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    script = _setup_script(machine, _real_certificate(machine))
    before = machine.digest()
    result = machine.script(script, "--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr
    assert machine.digest() == before
    for expected in ("(dry-run) env DEBIAN_FRONTEND=noninteractive apt-get install -y apache2 certbot",
                     "(dry-run) a2enmod -q proxy_http", "(dry-run) a2ensite -q tryhackx-media-ssl", "(dry-run) apache2ctl configtest",
                     "(dry-run) certbot certonly --webroot -w", "--non-interactive --agree-tos -m admin@example.org"):
        assert expected in result.stdout, expected
    assert not [line for line in machine.commands if line.startswith(MUTATING)]
    assert "media.example.org wskazuje na ten serwer" in result.stdout
    elsewhere = machine.script(script, "--dry-run", env={"THX_STUB_ADDRESSES": "198.51.100.1"})
    assert "media.example.org wskazuje na: 203.0.113.80 - a ten serwer ma adresy: 198.51.100.1" in elsewhere.stdout, elsewhere.stdout


def test_the_vps_script_installs_checks_and_can_be_run_again(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    script = _setup_script(machine, _real_certificate(machine))
    result = machine.script(script)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Gotowe." in result.stdout and "odcisk zgodny" in result.stdout
    for site in ("tryhackx-media", "tryhackx-media-ssl"):
        text = machine.read(f"/etc/apache2/sites-available/{site}.conf")
        assert text.splitlines()[0] == f"# {vpsbundle.SCRIPT_MARKER}"
        assert machine.path(f"/etc/apache2/sites-enabled/{site}.conf").exists()
    assert machine.read("/etc/apache2/tryhackx-media/origin.crt") == (machine.base / "bundle" / "origin.crt").read_text(encoding="ascii")
    assert "Serwer jest chwilowo niedostępny" in machine.read("/var/www/tryhackx-media/maintenance.html")
    assert machine.read("/etc/letsencrypt/renewal-hooks/deploy/tryhackx-media-reload.sh").splitlines()[-1] == "systemctl reload apache2"
    # Port 80 answers the challenge before certbot is asked, and the 443 host is enabled only afterwards.
    order = [machine.position(part) for part in ("apt-get install", "a2enmod -q proxy", "a2ensite -q tryhackx-media", "certbot certonly",
                                                 "a2ensite -q tryhackx-media-ssl")]
    assert order == sorted(order)
    assert machine.position("apache2ctl configtest") < machine.position("certbot certonly")
    assert any(line.startswith("curl ") and "--resolve media.example.org:443:127.0.0.1" in line for line in machine.commands)

    # Nothing is switched on twice, and Apache is reloaded, so connections stay.
    machine.forget_commands()
    again = machine.script(script, env={"THX_STUB_MODULES": "proxy proxy_http ssl headers setenvif"})
    assert again.returncode == 0, again.stdout + again.stderr
    assert not [line for line in machine.commands if line.startswith("a2enmod")]
    assert "systemctl reload apache2" in machine.commands and "systemctl restart apache2" not in machine.commands
    assert machine.read("/etc/apache2/sites-available/tryhackx-media-ssl.conf").count(vpsbundle.SCRIPT_MARKER) == 1


def test_a_home_with_a_dynamic_name_is_looked_up_again(tmp_path: Path) -> None:
    """Apache keeps the address of a name until it is reloaded; a home line gets another one overnight."""
    machine = Machine(tmp_path)
    certificate = _real_certificate(machine)
    named = _setup_script(machine, certificate, home_address="dom.example.org")
    assert machine.script(named).returncode == 0
    site = machine.read("/etc/apache2/sites-available/tryhackx-media-ssl.conf")
    proxied = [line for line in site.splitlines() if line.strip().startswith("ProxyPass /") and "https://" in line]
    assert len(proxied) == 2 and all(line.endswith(" addressttl=300") for line in proxied)
    timer = machine.path("/etc/systemd/system/tryhackx-media-reload.timer")
    assert not timer.exists()

    # An Apache that does not know the parameter would not start with it: a timer reloads it instead.
    machine.forget_commands()
    assert machine.script(named, env={"THX_STUB_OLD_APACHE": "1"}).returncode == 0
    assert "addressttl" not in machine.read("/etc/apache2/sites-available/tryhackx-media-ssl.conf")
    assert "OnUnitActiveSec=15min" in timer.read_text(encoding="utf-8")
    assert "systemctl enable --now tryhackx-media-reload.timer" in machine.commands

    # A fixed address needs neither, and what an earlier run set for the name goes away.
    assert machine.script(_setup_script(machine, certificate)).returncode == 0
    assert not timer.exists() and "addressttl" not in machine.read("/etc/apache2/sites-available/tryhackx-media-ssl.conf")
    named = _setup_script(machine, certificate, home_address="dom.example.org")
    assert machine.script(named, env={"THX_STUB_OLD_APACHE": "1"}).returncode == 0 and timer.exists()
    assert machine.script(named, "--remove").returncode == 0 and not timer.exists()


def test_a_silent_home_is_reported_and_the_vps_stays_configured(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    script = _setup_script(machine, _real_certificate(machine))
    result = machine.script(script, env={"THX_STUB_HTTP": "503"})
    assert result.returncode == 3, result.stdout + result.stderr
    assert "nie odpowiada" in result.stdout and "przekierowanie portu 443" in result.stdout
    assert machine.path("/etc/apache2/sites-enabled/tryhackx-media-ssl.conf").exists(), "dom można naprawić bez wracania na VPS"
    # The same in English, for somebody who asked for it.
    english = machine.script(script, "--lang", "en", env={"THX_STUB_HTTP": "403"})
    assert english.returncode == 3 and "The home server refuses (403)" in english.stdout


def test_a_refused_configuration_is_undone_on_the_vps(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    script = _setup_script(machine, _real_certificate(machine))
    before = machine.digest()
    result = machine.script(script, env={"THX_STUB_CONFIGTEST": "1"})
    assert result.returncode == 1
    assert "Cofanie zmian" in result.stdout + result.stderr
    after = {name: digest for name, digest in machine.digest().items() if not name.startswith("var/backups/")}
    assert after == before, "po nieudanej próbie VPS wygląda jak przed nią"
    # A site that worked and stopped working after an update goes back as well.
    assert machine.script(script).returncode == 0
    working = machine.read("/etc/apache2/sites-available/tryhackx-media-ssl.conf")
    moved = _setup_script(machine, (machine.base / "bundle" / "origin.crt").read_text(encoding="ascii"), home_address="198.51.100.99")
    answers_of_the_site = machine.base / "http-queue.txt"
    answers_of_the_site.write_text("200\n503\n", encoding="ascii", newline="\n")
    broken = machine.script(moved, env={"THX_STUB_HTTP_QUEUE": answers_of_the_site.as_posix()})
    assert broken.returncode == 1, broken.stdout + broken.stderr
    assert "Przed zmiana strona dzialala, po zmianie odpowiada 503" in broken.stdout + broken.stderr
    assert machine.read("/etc/apache2/sites-available/tryhackx-media-ssl.conf") == working
    assert "198.51.100.99" not in working


def test_the_home_certificate_is_rotated_on_the_vps_in_two_steps(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    old, new = _real_certificate(machine, "old"), _real_certificate(machine, "new")
    assert machine.script(_setup_script(machine, old)).returncode == 0
    pin = "/etc/apache2/tryhackx-media/origin.crt"
    assert machine.read(pin).count("BEGIN CERTIFICATE") == 1

    script = _setup_script(machine, new)
    machine.forget_commands()
    started = machine.script(script, "--rotate-start")
    assert started.returncode == 0, started.stdout + started.stderr
    both = machine.read(pin)
    assert both.count("BEGIN CERTIFICATE") == 2 and old.strip() in both and new.strip() in both
    assert machine.position("apache2ctl configtest") < machine.position("systemctl reload apache2")
    # Asked twice, it does not pile the certificate up.
    assert machine.script(script, "--rotate-start").returncode == 0 and machine.read(pin) == both

    finished = machine.script(script, "--rotate-finish")
    assert finished.returncode == 0, finished.stdout + finished.stderr
    assert machine.read(pin) == new.strip() + "\n"
    # The home server still presents the other certificate, so finishing is undone.
    back = _setup_script(machine, old)
    assert machine.script(back, "--rotate-start").returncode == 0
    two = machine.read(pin)
    assert two.count("BEGIN CERTIFICATE") == 2
    answers_of_the_site = machine.base / "http-queue.txt"
    answers_of_the_site.write_text("200\n503\n", encoding="ascii", newline="\n")
    failed = machine.script(back, "--rotate-finish", env={"THX_STUB_HTTP_QUEUE": answers_of_the_site.as_posix()})
    assert failed.returncode == 1 and machine.read(pin) == two


def test_two_certificates_that_cannot_be_trusted_together_change_nothing(tmp_path: Path) -> None:
    """Certificates without an authority key identifier (made elsewhere): OpenSSL finds only one of the two."""
    machine = Machine(tmp_path)
    plain = debian.certificate_config("origin").replace("authorityKeyIdentifier = keyid:always\n", "")
    old = _make_certificate(machine, "old", plain).read_text(encoding="ascii")
    new = _make_certificate(machine, "new", plain).read_text(encoding="ascii")
    assert machine.script(_setup_script(machine, old)).returncode == 0
    pin = "/etc/apache2/tryhackx-media/origin.crt"
    before = machine.read(pin)
    refused = machine.script(_setup_script(machine, new), "--rotate-start")
    assert refused.returncode == 1 and "niczego nie zmieniono" in refused.stdout + refused.stderr
    assert machine.read(pin) == before


def test_the_vps_script_removes_only_what_it_wrote(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    script = _setup_script(machine, _real_certificate(machine))
    assert machine.script(script).returncode == 0
    by_hand = machine.path("/etc/apache2/sites-available/tryhackx-media.conf")
    by_hand.write_text("<VirtualHost *:80>\n    ServerName media.example.org\n</VirtualHost>\n", encoding="utf-8")
    removed = machine.script(script, "--remove")
    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert by_hand.exists() and "nie ma znacznika" in removed.stdout
    assert not machine.path("/etc/apache2/sites-available/tryhackx-media-ssl.conf").exists()
    assert not machine.path("/etc/apache2/tryhackx-media/origin.crt").exists()
    assert not machine.path("/etc/letsencrypt/renewal-hooks/deploy/tryhackx-media-reload.sh").exists()
    assert "certbot delete --cert-name media.example.org" in removed.stdout
