"""The Debian installer's own files: bytes, sentences in two languages, the lines it speaks with the helper, one set of paths."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
from debian_harness import ENTRY, INSTALLER, PROJECT_ROOT, STUBS, VPS_TEMPLATES, find_bash

from installer.setup_helper import answers, apacheconf, debian, flat, vpsbundle

LIBRARIES = sorted((INSTALLER / "debian" / "lib").glob("*.sh"))
LANGUAGES = {name: INSTALLER / "debian" / "lang" / f"{name}.sh" for name in ("pl", "en")}
SETUP_TEMPLATE = VPS_TEMPLATES / "vps-setup.sh.tmpl"
SHELL_CODE = [ENTRY, *LIBRARIES, SETUP_TEMPLATE, STUBS / "system-command.sh", STUBS / "release-stub.sh"]

# -- bytes ------------------------------------------------------------------------------------


def test_there_is_something_to_check() -> None:
    loaded = re.search(r"^for library in (.*?); do$", ENTRY.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)[1].replace("\\\n", " ").split()
    assert sorted(loaded) == sorted(path.stem for path in LIBRARIES)
    assert ENTRY.is_file() and SETUP_TEMPLATE.is_file() and all(path.is_file() for path in LANGUAGES.values())


@pytest.mark.parametrize("path", [*SHELL_CODE, *LANGUAGES.values()], ids=lambda p: p.name)
def test_shell_files_parse_and_end_their_lines_the_unix_way(path: Path) -> None:
    raw = path.read_bytes()
    assert b"\r" not in raw, f"{path.name}: CR w pliku powłoki — bash na Debianie przeczyta go jako część polecenia"
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{path.name}: BOM przed #! psuje pierwszą linię"
    assert raw.endswith(b"\n")
    raw.decode("utf-8")
    subprocess.run([find_bash(), "-n", path.as_posix()], check=True, capture_output=True)


@pytest.mark.parametrize("path", SHELL_CODE, ids=lambda p: p.name)
def test_shell_code_is_ascii_and_translated_text_lives_in_the_language_files(path: Path) -> None:
    # The scripts run before any locale is known to be sane.
    foreign = sorted({ch for ch in path.read_text(encoding="utf-8") if ord(ch) > 127})
    assert not foreign, f"{path.name}: znaki spoza ASCII {foreign!r} — teksty należą do installer/debian/lang/*.sh"


def test_the_entry_point_follows_the_house_rules_for_scripts() -> None:
    lines = ENTRY.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "#!/usr/bin/env bash" and "set -euo pipefail" in lines
    text = "\n".join(lines)
    for option in ("--dry-run", "--answers", "--reconfigure", "--rotate", "--uninstall", "--status", "--lang", "--plain"):
        assert option in text, option
    # Nothing may quietly depend on where the script was started from.
    assert 'THX_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"' in text


def test_the_scripts_never_ask_the_world_for_this_machines_address() -> None:
    """No call home: the public address is typed by the owner, not fetched from somebody's service."""
    for path in [ENTRY, *LIBRARIES, SETUP_TEMPLATE]:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"ifconfig\.|icanhazip|ipify|checkip|myip", text, re.IGNORECASE), path.name
        # The only addresses spelt out are loopback, private ones and the documentation ranges.
        for address in re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text):
            assert address == "127.0.0.1" or address.startswith(("203.0.113.", "198.51.100.", "192.0.2.", "192.168.")), (
                path.name, address)


# -- texts ------------------------------------------------------------------------------------

_ENTRY_LINE = re.compile(r"""^\s*\[([A-Za-z0-9_.]+)\]=(?:'((?:[^'])*)'|"((?:[^"\\$`]|\\n)*)")\s*$""")


def _strings(language: str) -> dict[str, str]:
    entries: dict[str, str] = {}
    inside = False
    for number, line in enumerate(LANGUAGES[language].read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if stripped == "MSG=(":
            inside = True
            continue
        if stripped == ")":
            inside = False
            continue
        if not inside or not stripped or stripped.startswith("#"):
            continue
        match = _ENTRY_LINE.match(line)
        assert match, f"{language}.sh:{number}: linia nie jest wpisem [klucz]='tekst' (albo tekst w \"…\" zawiera $ ` lub \\)"
        key = match.group(1)
        assert key not in entries, f"{language}.sh:{number}: klucz {key} występuje dwa razy"
        entries[key] = match.group(2) if match.group(2) is not None else match.group(3)
    return entries


def _asked_keys() -> set[str]:
    """Every message key the shell code asks for: literal ones, and the families put together at run time."""
    call = re.compile(
        r"(?<![A-Za-z0-9_.-])(?:t|text_of|say|ok|achieved|note|warn|fail|die_t|stop_t|step|apache_refuse|has_text)"
        r"\s+\"?([a-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)\"?"
    )
    row = re.compile(r"preflight_row\s+(?:ok|warn|error)\s+([a-z][A-Za-z0-9_.]+)")
    indirect = re.compile(r"(?:ask_acme|rotate_on_vps\s+--[a-z-]+)\s+([a-z][A-Za-z0-9_.]+)")
    warned = re.compile(r"add_warning\s+(plan\.[a-z_]+)")
    asked: set[str] = set()
    for path in [ENTRY, *LIBRARIES]:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("#"):
                continue
            for pattern in (call, row, indirect):
                asked.update(pattern.findall(line))
            asked.update(f"problem.{code}" for code in warned.findall(line))
    for mode in apacheconf.MODES:
        asked.add(f"mode.{mode}")
    for kind in ("music", "movies", "mixed"):
        asked.add(f"kind.{kind}")
    for kind in ("local", "lan", "public", "lan_secure"):
        asked.add(f"address.{kind}")
    for flow in answers.FLOWS:
        asked.add(f"finish.{flow}")
    asked.update(f"problem.{code}" for code in _problem_codes())
    return asked


def _problem_codes() -> set[str]:
    """Every problem the helper can report, read from its source."""
    codes: set[str] = set()
    helper = INSTALLER / "setup_helper"
    for module in (helper / "answers.py", helper / "cli.py", *(helper / "debian").glob("*.py")):
        source = module.read_text(encoding="utf-8")
        codes.update(re.findall(r'"((?:answers|folder|plan)\.[a-z_]+)"', source))
    codes.update(f"folder.{reason}" for reason in debian.FORBIDDEN_FOLDERS)
    return codes


def test_every_text_exists_in_both_languages_with_the_same_places() -> None:
    polish, english = _strings("pl"), _strings("en")
    assert sorted(set(polish) - set(english)) == [], "brak tłumaczeń angielskich"
    assert sorted(set(english) - set(polish)) == [], "klucze bez polskiego tekstu"
    for key, text in polish.items():
        for language, candidate in (("pl", text), ("en", english[key])):
            # bash's printf knows no numbered places, and a stray % would eat the next word.
            assert not re.search(r"%(?!s|%)", candidate), f"{language}:{key}: znak % poza %s i %%"
        assert text.count("%s") == english[key].count("%s"), f"{key}: inna liczba wartości w obu językach"


def test_every_text_the_code_asks_for_is_there_and_none_is_left_over() -> None:
    polish = _strings("pl")
    asked = _asked_keys()
    assert sorted(asked - set(polish)) == [], "kod prosi o teksty, których nie ma"
    assert sorted(set(polish) - asked) == [], "teksty, o które nikt nie prosi"


def test_every_problem_the_helper_reports_can_be_said_in_both_languages() -> None:
    codes = _problem_codes()
    assert {"answers.unknown_key", "folder.home", "plan.https_conflict", "answers.vps_invalid"} <= codes
    for language in ("pl", "en"):
        strings = _strings(language)
        assert sorted(code for code in codes if f"problem.{code}" not in strings) == [], language


# -- the line protocol between the script and the helper ----------------------------------------


def test_a_structure_survives_the_trip_through_lines() -> None:
    lines = flat.encode({"ok": True, "plan": {"sites": ["a", "b"], "none": [], "port": 8765, "empty": None, "no": False}})
    assert lines == ["ok=1", "plan.sites.count=2", "plan.sites.0=a", "plan.sites.1=b", "plan.none.count=0",
                     "plan.port=8765", "plan.empty=", "plan.no=0"]
    assert flat.decode(lines) == {"ok": "1", "plan": {"sites": ["a", "b"], "none": [], "port": "8765", "empty": "", "no": "0"}}
    # Values are taken literally up to the end of the line: quotes, equals signs, spaces.
    assert flat.decode(['folders.0.path=/srv/Filmy "stare" = 2'])["folders"] == [{"path": '/srv/Filmy "stare" = 2'}]


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        (["no equals sign"], "brak znaku"),
        (["a.0=x", "a.2=y"], "dziurę"),
        (["a.0=x", "a.name=y"], "jednocześnie listą i obiektem"),
        (["a=1", "a.b=2"], "ma już wartość"),
        (["a=1", "a=2"], "dwa razy"),
        (["a.count=3"], "żadnej pozycji"),
        (["a b=1"], "niepoprawna nazwa"),
    ],
)
def test_lines_that_are_not_a_structure_are_refused(lines: list[str], message: str) -> None:
    with pytest.raises(flat.FlatError, match=message):
        flat.decode(lines)


def test_a_value_with_a_line_break_cannot_be_smuggled_into_the_protocol() -> None:
    with pytest.raises(flat.FlatError, match="końca linii"):
        flat.encode({"error": "first\nok=1"})


def test_the_helper_speaks_lines_to_the_shell_with_bare_line_feeds() -> None:
    request = "\n".join([
        "interactive=0", "answers.flow=install", "answers.access.mode=lan", "answers.folders.count=1",
        "answers.folders.0.path=/srv/media/films", "answers.folders.0.kind=movies", "answers.admin.username=jan",
        "answers.admin.password_file=/root/haslo", "env.lan_cidrs.count=1", "env.lan_cidrs.0=192.168.1.20/24",
        "env.has_build=1", "",
    ])
    result = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", str(INSTALLER / "helper.py"), "--shell", "debian-plan"],
        input=request.encode("utf-8"), capture_output=True, timeout=60, check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert b"\r" not in result.stdout, "CR na końcu linii trafiłby do wartości czytanych przez bash"
    answer = flat.decode(result.stdout.decode("utf-8").splitlines())
    assert answer["ok"] == "1" and answer["problems"] == []
    assert answer["plan"]["letter"] == "D" and answer["plan"]["disable_sites"] == ["000-default"]
    assert answer["plan"]["firewall"]["rules"] == ["allow from 192.168.1.0/24 comment tryhackx-media-reach"]
    assert answer["answers"]["folders"] == [{"path": "/srv/media/films", "kind": "movies", "id": ""}]


# -- the layout: one set of paths, spelt in four places -----------------------------------------


def _shell_assignments(path: Path) -> dict[str, str]:
    """``NAME="value"`` lines of a script, with ``$OTHER`` references resolved."""
    found: dict[str, str] = {}
    for name, value in re.findall(r'^([A-Z0-9_]+)="([^"]*)"$', path.read_text(encoding="utf-8"), re.MULTILINE):
        found[name] = re.sub(r"\$([A-Z_]+)", lambda match: found.get(match.group(1), match.group(0)), value)
    return found


def test_the_installer_the_helper_the_release_script_and_the_units_agree_on_the_layout() -> None:
    shell = _shell_assignments(INSTALLER / "debian" / "lib" / "common.sh")
    release = _shell_assignments(PROJECT_ROOT / "scripts" / "release-debian.sh")
    pairs = {
        "PREFIX": debian.PREFIX, "CURRENT": debian.CURRENT, "CONFIG_DIR": debian.CONFIG_DIR, "CONFIG": debian.CONFIG,
        "MIGRATE_CONFIG": debian.MIGRATE_CONFIG, "STATE_FILE": debian.STATE_FILE, "ORIGIN_CERT": debian.ORIGIN_CERT,
        "ORIGIN_KEY": debian.ORIGIN_KEY, "SELF_CERT": debian.SELF_CERT, "SELF_KEY": debian.SELF_KEY,
        "BUNDLE_DIR": debian.BUNDLE_DIR, "STATE_DIR": debian.STATE_DIR, "LOG_DIR": debian.LOG_DIR, "CACHE_DIR": debian.CACHE_DIR,
        "BACKUP_ROOT": debian.BACKUP_ROOT, "ACME_WEBROOT": debian.ACME_WEBROOT, "SITES_AVAILABLE": debian.SITES_AVAILABLE, "HTTP_SITE": debian.HTTP_SITE,
        "HTTPS_SITE": debian.HTTPS_SITE, "SYSTEMD_DIR": debian.SYSTEMD_DIR, "SERVICE": debian.SERVICE,
        "FAIL2BAN_FILTER": debian.FAIL2BAN_FILTER, "FAIL2BAN_JAIL": debian.FAIL2BAN_JAIL, "RENEW_HOOK": debian.RENEW_HOOK,
        "SERVICE_USER": debian.SERVICE_USER, "MARKER_TEXT": debian.MARKER_TEXT,
    }
    for name, expected in pairs.items():
        assert shell[name] == expected, name
    for name in ("PREFIX", "CONFIG", "STATE_DIR", "LOG_DIR", "SERVICE", "SERVICE_USER"):
        assert release[name] == shell[name], name
    assert f'MEDIA_BUILD_CACHE="${{MEDIA_BUILD_CACHE:-{debian.CACHE_DIR}/build}}"' in (PROJECT_ROOT / "scripts" / "release-debian.sh").read_text(encoding="utf-8")
    assert release["BACKUP_DIR"] == f"{debian.BACKUP_ROOT}/database"
    units = sorted(path.name for path in (PROJECT_ROOT / "deploy" / "systemd").iterdir())
    assert sorted(debian.UNITS) == units, "instalator musi instalować (i usuwać) dokładnie te jednostki, które są w deploy/systemd"
    declared = re.search(r"^UNITS=\(([^)]*)\)", (INSTALLER / "debian" / "lib" / "common.sh").read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    assert declared is not None and sorted(declared.group(1).split()) == units
    # The jail reads the error log of the host the installer generates.
    jail = (PROJECT_ROOT / "deploy" / "fail2ban" / "jail.d" / "tryhackx-media.conf.example").read_text(encoding="utf-8")
    assert f"logpath  = /var/log/apache2/{debian.HTTP_SITE}-error.log" in jail
    # The VPS side and the home side call their sites the same.
    assert vpsbundle.SITE_NAME == debian.HTTP_SITE and vpsbundle.SCRIPT_MARKER == debian.MARKER_TEXT
    assert debian.MARKER_LINE.startswith(apacheconf.MANAGED_MARKER)
