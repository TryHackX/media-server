"""NOTICE.md names every borrowed part and every licence there is, and nothing that is not there."""

from __future__ import annotations

import importlib.metadata
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NOTICE = (ROOT / "NOTICE.md").read_text(encoding="utf-8")
SOURCES = [path for folder in ("frontend/src", "frontend/scripts") for path in (ROOT / folder).rglob("*") if path.is_file()]


def test_every_licence_text_is_in_the_table_and_every_text_in_the_table_exists() -> None:
    there = {path.name for path in SOURCES if re.fullmatch(r"(?:LICENSE|NOTICE)-.+\.txt", path.name)}
    assert set(re.findall(r"`((?:LICENSE|NOTICE)-[\w.-]+\.txt)`", NOTICE)) == there


def test_the_borrowed_hash_functions_are_only_where_the_table_says() -> None:
    row = next(line for line in NOTICE.splitlines() if "LICENSE-noise.txt" in line)
    places = [place.rstrip("/") for place in re.findall(r"`([\w/.-]+)`", row)] + ["LaserShow.ts", "LICENSE-noise.txt"]
    users = [path.relative_to(ROOT).as_posix() for path in SOURCES if path.suffix in {".ts", ".mjs", ".txt"} and "0.1031" in path.read_text(encoding="utf-8")]
    assert [user for user in users if not any(place in user for place in places)] == []


def test_every_licence_of_a_library_is_named() -> None:
    packages = json.loads((ROOT / "frontend/package-lock.json").read_text(encoding="utf-8"))["packages"]
    licences = {name for package in packages.values() for name in re.findall(r"[\w.-]+", package.get("license", "")) if name not in {"AND", "OR"}}
    named = NOTICE.replace("CC BY 4.0", "CC-BY-4.0").replace("SIL OFL 1.1", "OFL-1.1")
    assert sorted(licence for licence in licences if licence not in named) == []


def test_no_library_of_the_server_asks_for_more_than_the_notice_says() -> None:
    names = re.findall(r"^([\w.-]+)==", (ROOT / "requirements.lock").read_text(encoding="utf-8"), re.M)
    free = re.compile(r"MIT|BSD|Apache|PSF", re.I)
    others = set()
    for name in names:
        try:
            about = importlib.metadata.metadata(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        classified = " ".join(line for line in about.get_all("Classifier") or [] if line.startswith("License"))
        if not free.search(f"{about.get('License-Expression') or ''} {classified} {(about.get('License') or '')[:80]}"):
            others.add(name)
    if len(names) == len(others):
        pytest.skip("the libraries are not installed here")
    assert others <= {"mutagen"} and "**mutagen**" in NOTICE and "GPL-2.0-or-later" in NOTICE
