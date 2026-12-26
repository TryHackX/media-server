"""The folder for the VPS, made by both installers."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from debian_harness import VPS_TEMPLATES, _bundle
from media_tools import rules_of

from installer.setup_helper import apacheconf, debian, vpsbundle
from installer.setup_helper import cli as helper_cli


def test_both_home_systems_get_the_same_bundle_with_the_script(origin_certificate: str) -> None:
    debian_files, windows_files = _bundle(origin_certificate), _bundle(origin_certificate, platform="windows")
    assert sorted(debian_files) == sorted(windows_files) and "vps-setup.sh" in windows_files
    # What the VPS is told to do is the same on both systems: the pin, the timeouts, the page.
    assert debian_files["maintenance.html"] == windows_files["maintenance.html"]
    assert debian_files["origin.crt"] == windows_files["origin.crt"]
    for site in ("tryhackx-media.conf", "tryhackx-media-ssl.conf"):
        assert rules_of(debian_files[site]) == rules_of(windows_files[site]), site
    for name, text in debian_files.items():
        assert not re.search(r"\{\{[A-Z0-9_]+\}\}", text), name
    for guide, access, rotate in (("VPS-GUIDE.pl.md", "--reconfigure access", "--rotate"), ("VPS-GUIDE.md", "--reconfigure access", "--rotate")):
        text = debian_files[guide]
        for foreign in ("Install.cmd", "PowerShell", "powershell", "WampServer", "Windows", "config\\origin"):
            assert foreign not in text, (guide, foreign)
        for expected in ("vps-setup.sh", f"install-debian.sh {access}", rotate, "/etc/tryhackx-media-server/origin/",
                         f"scp -r {debian.BUNDLE_DIR} root@203.0.113.10:/root/tryhackx-bundle", "ufw",
                         "a2enmod proxy proxy_http ssl headers", vpsbundle.certificate_fingerprint(origin_certificate)):
            assert expected in text, (guide, expected)
        assert "install-debian" not in windows_files[guide] and "bash /root/tryhackx-bundle/vps-setup.sh" in windows_files[guide]
    # The script itself says nothing about the home system: the same words, only the guide's texts differ.
    assert "install-debian" not in windows_files["vps-setup.sh"] and "Install.cmd" not in windows_files["vps-setup.sh"]


def test_the_script_carries_the_bundles_own_files_and_nothing_it_could_say_differently(origin_certificate: str) -> None:
    files = _bundle(origin_certificate)
    script = files["vps-setup.sh"]
    assert script.startswith("#!/usr/bin/env bash\n# " + vpsbundle.SCRIPT_MARKER + "\n")
    assert "\nset -euo pipefail\n" in script and "\r" not in script
    embedded = {name: re.search(rf"<<'{delimiter}'\n(.*?)\n{delimiter}\n", script, re.DOTALL)[1] + "\n" for _place, name, delimiter in vpsbundle._PAYLOADS}
    assert embedded == {name: files[name] for name in ("tryhackx-media.conf", "tryhackx-media-ssl.conf", "maintenance.html", "origin.crt")}
    for line in ("DOMAIN='media.example.org'", "HOME_TARGET='198.51.100.7'", "ACME_EMAIL='admin@example.org'", "ACME_AGREE='1'",
                 f"EXPECTED_FINGERPRINT='{vpsbundle.certificate_fingerprint(origin_certificate)}'", "LANGUAGE='pl'"):
        assert line in script.splitlines(), line
    # The proxy's promises are the templates', and the templates' are tested in test_setup_helper.py.
    site = rules_of(embedded["tryhackx-media-ssl.conf"])
    assert "SSLProxyVerify require" in site and "SSLProxyCACertificateFile /etc/apache2/tryhackx-media/origin.crt" in site
    assert not any(line.startswith("ProxyErrorOverride") for line in site)
    assert "PRIVATE KEY" not in script
    assert _bundle(origin_certificate, language="en")["vps-setup.sh"].count("LANGUAGE='en'") == 1


def test_the_script_asks_before_it_agrees_to_anything_on_the_owners_behalf(origin_certificate: str) -> None:
    script = _bundle(origin_certificate, acme_agree=False, acme_email="")["vps-setup.sh"]
    assert "ACME_AGREE='0'" in script and "ACME_EMAIL=''" in script
    body = script.split("obtain_certificate() {", 1)[1].split("\n}\n", 1)[0]
    # --agree-tos is passed only inside the branch that checks the owner's recorded consent.
    assert body.index('if [[ "$ACME_AGREE" == "1" ]]; then') < body.index("--agree-tos")
    assert "--register-unsafely-without-email" in body


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"acme_email": "admin@example.org'; rm -rf /"}, "adres e-mail"),
        ({"platform": "amiga"}, "platforma"),
        ({"language": "de"}, "język"),
        ({"generated": "2026\n11"}, "Niedozwolone znaki"),
        ({"home_address": "203.0.113.10"}, "dwie różne maszyny"),
    ],
)
def test_a_bundle_whose_script_could_not_be_trusted_is_refused(origin_certificate: str, overrides: dict, message: str) -> None:
    with pytest.raises(vpsbundle.BundleError, match=message):
        _bundle(origin_certificate, **overrides)


def test_the_guide_does_not_claim_a_firewall_nobody_set(origin_certificate: str) -> None:
    managed = _bundle(origin_certificate)["VPS-GUIDE.pl.md"]
    assert "Zaporę (`ufw`) instalator już ustawił" in managed
    unmanaged = _bundle(origin_certificate, firewall_managed=False)
    assert "**nie wpuszcza tylko VPS-a**" in unmanaged["VPS-GUIDE.pl.md"] and "już ustawił" not in unmanaged["VPS-GUIDE.pl.md"]
    assert "does **not** admit the VPS only" in unmanaged["VPS-GUIDE.md"]
    # With a dynamic name nothing has to be redone when the home address changes.
    assert "--reconfigure access` z nowym adresem" in managed
    assert "z nowym adresem" not in _bundle(origin_certificate, home_address="dom.example.org")["VPS-GUIDE.pl.md"]


def test_the_bundle_reaches_the_disk_through_the_helper_for_either_platform(tmp_path: Path, origin_certificate: str, monkeypatch) -> None:
    monkeypatch.setenv("MEDIA_SERVER_LANGUAGE", "en")
    certificate = tmp_path / "origin-cert.pem"
    certificate.write_text(origin_certificate, encoding="ascii")
    request = {"template_dir": str(VPS_TEMPLATES), "output_dir": str(tmp_path / "bundle"), "bundle_dir": debian.BUNDLE_DIR,
               "host_name": "media.example.org", "home_address": "198.51.100.7", "vps_addresses": ["203.0.113.10"],
               "certificate": str(certificate), "platform": "debian", "acme_agree": "1", "firewall_managed": "1"}
    (tmp_path / "bundle").mkdir()
    for former in ("INSTRUKCJA-VPS.md", "INSTRUKCJA-VPS.txt", "notes.txt"):
        (tmp_path / "bundle" / former).write_text("old", encoding="utf-8")
    answer = helper_cli.run("vps-bundle", request)
    assert answer["ok"] and "vps-setup.sh" in answer["files"] and len(answer["written"]) == 7
    assert sorted(path.name for path in (tmp_path / "bundle").glob("*.txt")) == ["notes.txt"] and not (tmp_path / "bundle" / "INSTRUKCJA-VPS.md").exists()
    script = (tmp_path / "bundle" / "vps-setup.sh").read_bytes()
    assert b"\r" not in script and b"LANGUAGE='en'" in script
    assert debian.BUNDLE_DIR in (tmp_path / "bundle" / "VPS-GUIDE.md").read_text(encoding="utf-8")
    # Left out, the platform is the Windows wizard's.
    windows = helper_cli.run("vps-bundle", {key: value for key, value in request.items() if key != "platform"}
                             | {"output_dir": str(tmp_path / "windows")})
    assert windows["ok"] and "vps-setup.sh" in windows["files"] and len(windows["written"]) == 7
    written = (tmp_path / "windows" / "vps-setup.sh").read_bytes()
    assert b"\r" not in written and b"LANGUAGE='en'" in written


# -- as the Windows wizard makes it --------------------------------------------------------------


def _windows_bundle(origin_certificate: str, **overrides: object) -> dict[str, str]:
    options: dict[str, object] = {
        "host_name": "media.example.org", "home_address": "198.51.100.7", "vps_addresses": ["203.0.113.10"],
        "lan_address": "192.168.1.20", "bundle_dir": r"C:\TryHackX\MediaServer\runtime\vps-bundle",
        "certificate_pem": origin_certificate, "certificate_not_after": "2036-11-10", "generated": "2026-11-12",
    }
    options.update(overrides)
    values = vpsbundle.build_values(**options)  # type: ignore[arg-type]
    return vpsbundle.render_bundle(VPS_TEMPLATES, values, origin_certificate)


def test_the_bundle_is_complete_and_has_no_blank_to_fill_in(origin_certificate: str) -> None:
    files = _windows_bundle(origin_certificate)
    assert sorted(files) == ["VPS-GUIDE.md", "VPS-GUIDE.pl.md", "maintenance.html", "origin.crt",
                             "tryhackx-media-ssl.conf", "tryhackx-media.conf", "vps-setup.sh"]
    for name, text in files.items():
        assert "{{" not in text and "}}" not in text, name
    for guide in ("VPS-GUIDE.pl.md", "VPS-GUIDE.md"):
        text = files[guide]
        for expected in ("media.example.org", "203.0.113.10", "192.168.1.20", "198.51.100.7", "2036-11-10",
                         "a2enmod proxy proxy_http ssl headers", "certbot certonly --webroot",
                         "a2ensite tryhackx-media-ssl", "apache2ctl configtest",
                         "| `A` | `media.example.org` | `203.0.113.10` |"):
            assert expected in text, (guide, expected)
        assert vpsbundle.certificate_fingerprint(origin_certificate) in text


def test_the_proxy_verifies_the_home_server_and_writes_the_headers_itself(origin_certificate: str) -> None:
    site = rules_of(_windows_bundle(origin_certificate)["tryhackx-media-ssl.conf"])

    assert "SSLProxyVerify require" in site and "SSLProxyVerify none" not in site
    assert "SSLProxyCACertificateFile /etc/apache2/tryhackx-media/origin.crt" in site
    assert "ProxyPreserveHost On" in site and "ProxyAddHeaders Off" in site
    assert 'RequestHeader set X-Forwarded-For "expr=%{REMOTE_ADDR}"' in site
    assert 'RequestHeader set X-Forwarded-Proto "https"' in site
    assert not any(line.startswith("RequestHeader") and " append " in line for line in site)
    # Replacing the application's own error answers would break the interface.
    assert not any(line.startswith("ProxyErrorOverride") for line in site)
    assert {"ErrorDocument 502 /maintenance.html", "ErrorDocument 503 /maintenance.html",
            "ErrorDocument 504 /maintenance.html", "ProxyPass /maintenance.html !"} <= set(site)

    passes = [line for line in site if line.startswith("ProxyPass ")]
    transfer = next(i for i, line in enumerate(passes) if line.startswith("ProxyPass /media-transfer/ "))
    catch_all = next(i for i, line in enumerate(passes) if line.startswith("ProxyPass / "))
    assert transfer < catch_all, "the long timeout must be matched before the catch-all"
    assert "timeout=3600" in passes[transfer] and "nocanon" in passes[transfer]
    assert passes[transfer].split()[2] == "https://198.51.100.7/media-transfer/"
    assert passes[catch_all].split()[2] == "https://198.51.100.7/"
    assert "ProxyPassReverse / https://198.51.100.7/" in site


def test_port_80_redirects_everything_but_the_certificate_challenge(origin_certificate: str) -> None:
    site = rules_of(_windows_bundle(origin_certificate)["tryhackx-media.conf"])
    assert "ServerName media.example.org" in site
    assert ('RedirectMatch permanent "^/(?!\\.well-known/acme-challenge/)(.*)$" "https://media.example.org/$1"'
            in site)
    assert not any(line.startswith("ProxyPass") for line in site)


def test_only_the_certificate_travels_never_a_key(origin_certificate: str) -> None:
    key_block = "-----BEGIN " + "PRIVATE KEY-----\nAAAA\n-----END " + "PRIVATE KEY-----\n"
    values = vpsbundle.build_values(
        host_name="media.example.org", home_address="198.51.100.7", vps_addresses=["203.0.113.10"],
        lan_address="", bundle_dir="C:/b", certificate_pem=key_block + origin_certificate,
        certificate_not_after="", generated="",
    )
    files = vpsbundle.render_bundle(VPS_TEMPLATES, values, key_block + origin_certificate)
    assert files["origin.crt"] == origin_certificate.strip() + "\n"
    assert "PRIVATE KEY" not in "".join(files.values())


def test_the_fingerprint_is_the_one_openssl_prints(origin_certificate: str) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes

    expected = x509.load_pem_x509_certificate(origin_certificate.encode()).fingerprint(hashes.SHA256()).hex().upper()
    printed = vpsbundle.certificate_fingerprint(origin_certificate)
    assert printed.replace(":", "") == expected and printed.count(":") == 31


@pytest.mark.parametrize(
    ("address", "target", "kind"),
    [
        ("198.51.100.7", "198.51.100.7", "ipv4"),
        (" 2001:db8::7 ", "[2001:db8::7]", "ipv6"),
        ("[2001:db8::7]", "[2001:db8::7]", "ipv6"),
        ("Dom.Example.ORG", "dom.example.org", "name"),
    ],
)
def test_the_home_address_is_written_the_way_a_url_needs_it(address: str, target: str, kind: str) -> None:
    assert vpsbundle.home_target(address) == (target, kind)


def test_a_dynamic_name_changes_the_advice_not_the_files(origin_certificate: str) -> None:
    files = _windows_bundle(origin_certificate, home_address="dom.example.org", vps_addresses=["203.0.113.10", "2001:db8::10"])
    assert "ProxyPass / https://dom.example.org/ " in files["tryhackx-media-ssl.conf"]
    assert "systemctl reload apache2" in files["VPS-GUIDE.pl.md"] and "dynamic DNS" in files["VPS-GUIDE.md"]
    assert "| `AAAA` | `media.example.org` | `2001:db8::10` |" in files["VPS-GUIDE.md"]


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"home_address": "203.0.113.10"}, "dwie różne maszyny"),
        ({"home_address": "127.0.0.1"}, "nie jest adresem, pod którym"),
        ({"home_address": "not a host"}, "nie jest adresem IP ani nazwą"),
        ({"vps_addresses": []}, "co najmniej jeden adres VPS"),
        ({"vps_addresses": ["vps.example.org"]}, "nie jest adresem IP"),
        ({"certificate_pem": "nothing"}, "nie zawiera certyfikatu"),
        ({"lan_address": "{{DOMAIN}}"}, "Niedozwolone znaki"),
    ],
)
def test_a_bundle_that_could_not_work_is_refused(origin_certificate: str, overrides: dict[str, object], message: str) -> None:
    with pytest.raises((vpsbundle.BundleError, apacheconf.ApacheConfError), match=message):
        _windows_bundle(origin_certificate, **overrides)


def test_the_bundle_is_written_for_linux(tmp_path: Path, origin_certificate: str) -> None:
    written = vpsbundle.write_bundle(tmp_path / "bundle", _windows_bundle(origin_certificate))
    assert len(written) == 7
    for path in written:
        assert b"\r" not in Path(path).read_bytes(), path
