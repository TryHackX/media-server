"""Small things that several files of tests need."""
from __future__ import annotations

import importlib.util
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any

from media_server.config import AppConfig
from media_server.paths import ResolvedItem
from media_server.security import GrantItem, TransferGrant, open_grant, seal_grant

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def item_of(path: Path, name: str = "") -> ResolvedItem:
    """The file as a checked grant hands it on."""
    stat = path.stat()
    return ResolvedItem(path=path, archive_name=name or path.name, size=stat.st_size, mtime_ns=stat.st_mtime_ns)


def ticket(config: AppConfig, *files: str | GrantItem, root: str = "music", kind: str = "file", **fields: Any) -> str:
    """A ticket for five minutes, for a player unless a field says otherwise."""
    items = [file if isinstance(file, GrantItem) else GrantItem(root=root, path=file) for file in files]
    given = {"download_name": Path(items[0].path).name if kind == "file" else "album.zip", "ttl_seconds": 300, "now": int(time.time())}
    if kind == "file":
        given["disposition"] = "inline"
    return seal_grant(key=config.security.transfer_key, kind=kind, items=items, **{**given, **fields})


def opened(token: str, key: bytes, now: int = 100, skew: int = 0) -> TransferGrant:
    return open_grant(token, key=key, clock_skew_seconds=skew, now=now)


def script(name: str) -> ModuleType:
    """A file of scripts/ as a module; their names have dashes."""
    module_name = name.removesuffix(".py").replace("-", "_")
    spec = importlib.util.spec_from_file_location(module_name, PROJECT_ROOT / "scripts" / name)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def rules_of(text: str) -> list[str]:
    """The lines of an Apache file that say something."""
    return [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
