"""The documents name files, options, commands and chapters that exist."""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

import pytest

from media_server import cli

ROOT = Path(__file__).resolve().parents[1]
DOCS = sorted([ROOT / "README.md", ROOT / "SECURITY.md", ROOT / "NOTICE.md", ROOT / "integrations/php/README.md", *(ROOT / "docs").glob("*.md")])
CURRENT = [document for document in DOCS if document.name != "CHANGELOG.md"]
FOLDERS = ("config", "deploy", "docs", "frontend", "installer", "integrations", "migrations", "scripts", "src", "tests")
#: Made by a build, by the server or by its owner, and one folder of another project.
NOT_IN_GIT = re.compile(r"config/(?:config\.(?:local|migrate)\.toml|origin|installer)|integrations/php/stage/config\.local\.php|frontend/(?:vendor|node_modules|\.cache)|docs/TESTING\.md|src/shaders$")
#: Files of other projects, and the ones a person, a build or the installer makes.
ELSEWHERE = {"dump.sql", "vps-setup.sh", "LICENSE.md", "npm.md", "MossBall.ts", "Flame.ts", "AuroraWaves.ts", "GlowSphere.ts", "ParticlesStream.ts", "InsideQuantum.ts", "name-plugin.ts", "config.local.php"}
SCRIPTS = {
    "install.py": ["scripts/install.py"], "release-debian.sh": ["scripts/release-debian.sh"], "install-debian.sh": ["scripts/install-debian.sh"],
    "check.py": ["scripts/check.py"], "secret-backup.py": ["scripts/secret-backup.py"], "package-release.py": ["scripts/package-release.py"],
    "lock-deps.py": ["scripts/lock-deps.py"], "zainstaluj-debian.sh": ["zainstaluj-debian.sh", *(str(path.relative_to(ROOT)) for path in (ROOT / "installer/debian/lib").glob("*.sh"))],
}


def _tracked() -> set[str]:
    try:
        listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "--cached", "--others", "--exclude-standard"], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return set(listed.splitlines())


def _anchors(document: Path) -> set[str]:
    headings = re.findall(r"^#{1,6} (.+)$", re.sub(r"```.*?```", "", document.read_text(encoding="utf-8"), flags=re.S), re.M)
    return {re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-") for heading in headings}


@pytest.mark.parametrize("document", DOCS, ids=lambda path: path.name)
def test_every_link_leads_somewhere(document: Path) -> None:
    text = re.sub(r"```.*?```", "", document.read_text(encoding="utf-8"), flags=re.S)
    dead = []
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if re.match(r"[a-z]+:", target):
            continue
        file, _, anchor = target.partition("#")
        there = (document.parent / file).resolve() if file else document
        if not there.exists() or (anchor and anchor not in _anchors(there)):
            dead.append(target)
    assert dead == []


@pytest.mark.parametrize("document", CURRENT, ids=lambda path: path.name)
def test_every_file_a_document_names_is_in_the_repository(document: Path) -> None:
    tracked = _tracked()
    folders = {parent.as_posix() for name in tracked for parent in Path(name).parents}
    text = document.read_text(encoding="utf-8")
    missing = []
    for path in re.findall(rf"(?<![\w/\\.…}}-])((?:{'|'.join(FOLDERS)})[/\\][\w./\\*{{}},<>-]*[\w*}}])", text):
        name = path.replace("\\", "/")
        if NOT_IN_GIT.match(name) or re.search(r"[*{<]", name):
            continue
        # The documents about the interface count from frontend/.
        if not {name, f"frontend/{name}"} & (tracked | folders):
            missing.append(name)
    assert sorted(set(missing)) == []


@pytest.mark.parametrize("document", CURRENT, ids=lambda path: path.name)
def test_every_source_a_document_names_is_somewhere_in_the_repository(document: Path) -> None:
    names = {Path(name).name for name in _tracked()} | ELSEWHERE
    named = re.findall(r"`(?:[\w./*-]*/)?([\w-][\w.-]*\.(?:py|php|ts|mjs|js|css|sql|sh|ps1|bat|cmd|service|timer|md))(?:`| )", document.read_text(encoding="utf-8"))
    assert sorted(set(named) - names) == []


@pytest.mark.parametrize("document", CURRENT, ids=lambda path: path.name)
def test_every_option_shown_with_a_script_is_one_it_takes(document: Path) -> None:
    text = document.read_text(encoding="utf-8").replace("\\\n", " ").replace("`\n", " ")
    unknown = []
    for line in text.splitlines():
        for command in re.split(r"`|&&|\|", line):
            for script, files in SCRIPTS.items():
                if script not in command or not re.search(rf"(?:^|[/\\\s]){re.escape(script)}\s", command):
                    continue
                source = "\n".join((ROOT / file).read_text(encoding="utf-8") for file in files)
                unknown += [f"{script} {option}" for option in re.findall(r"(?<=\s)--[a-z][a-z-]+", command.split(script, 1)[1]) if not re.search(rf"{re.escape(option)}(?![\w-])", source)]
    assert sorted(set(unknown)) == []


def _parsers() -> dict[str, argparse.ArgumentParser]:
    parser, found = cli._parser(), {}

    def walk(parser: argparse.ArgumentParser, name: str) -> None:
        nested = [action for action in parser._actions if isinstance(action, argparse._SubParsersAction)]
        if name and not nested:
            found[name] = parser
        for action in nested:
            for word, child in action.choices.items():
                walk(child, f"{name} {word}".strip())

    walk(parser, "")
    return found


def test_the_list_of_commands_is_the_programs_own() -> None:
    parsers = _parsers()
    text = (ROOT / "docs/COMMANDS.md").read_text(encoding="utf-8")
    shown = set()
    for row in re.findall(r"^\| `([^`]+)` \|.*$", text, re.M):
        name = max((name for name in parsers if row == name or row.startswith(name + " ")), key=len, default=None)
        assert name, row
        shown.add(name)
        whole = next(line for line in text.splitlines() if line.startswith(f"| `{row}`"))
        known = {option for action in parsers[name]._actions for option in action.option_strings}
        assert set(re.findall(r"--[a-z-]+", whole)) <= known, row
    assert shown == set(parsers)


@pytest.mark.parametrize("document", CURRENT, ids=lambda path: path.name)
def test_a_document_describes_the_present(document: Path) -> None:
    text = document.read_text(encoding="utf-8")
    found = re.findall(r"scratch/|\b\d{1,2}\.\d{2}\.20\d\d\b|(?i:\bdotąd\b|\bwcześniej (?:był|było|była|miał|miało)\w*)", text)
    assert found == []
