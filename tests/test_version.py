"""One release, one number: ``pyproject.toml``, ``media_server.__version__`` and the frontend's ``package.json`` have to agree."""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import media_server

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = PROJECT_ROOT / "pyproject.toml"
FRONTEND_PACKAGE = PROJECT_ROOT / "frontend" / "package.json"
FRONTEND_LOCK = PROJECT_ROOT / "frontend" / "package-lock.json"
APP_MODULE = PROJECT_ROOT / "src" / "media_server" / "app.py"


def _packaged_version() -> str:
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["version"]


def _frontend_version() -> str:
    return json.loads(FRONTEND_PACKAGE.read_text(encoding="utf-8"))["version"]


def test_python_package_and_module_agree() -> None:
    assert media_server.__version__ == _packaged_version()


def test_frontend_agrees_with_the_python_package() -> None:
    # npm never checks this package, because it is private.
    assert _frontend_version() == _packaged_version()


def test_the_lockfile_records_the_same_package_version() -> None:
    """The lock names the root package twice, and ``npm ci`` refuses a stale one."""
    lock = json.loads(FRONTEND_LOCK.read_text(encoding="utf-8"))
    assert lock["version"] == _frontend_version()
    assert lock["packages"][""]["version"] == _frontend_version()


def test_the_application_does_not_declare_a_version_of_its_own() -> None:
    """``FastAPI(version=...)`` comes from ``__version__``."""
    literal = re.search(r'version\s*=\s*"\d+\.\d+', APP_MODULE.read_text(encoding="utf-8"))
    assert literal is None, f"app.py znowu ma wpisaną wersję na sztywno: {literal.group(0)}"
