"""The record of an installation, for the next run and the uninstall."""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..texts import say
from .layout import MARKER_TEXT

STATE_VERSION = 1
# Lists that grow: what an earlier run switched or wrote is still ours after a later one.
_ACCUMULATED = ("files", "modules_enabled", "packages_installed")


def merge_state(previous: Mapping[str, Any] | None, update: Mapping[str, Any], *, now: str) -> dict[str, Any]:
    """What the installer wrote or switched, so that a later run — or an uninstall — can find it. No secrets."""
    state: dict[str, Any] = dict(previous or {})
    for key, value in update.items():
        if key == "sums":
            # What each file looked like when this installer wrote it: an edit made since then is seen by it.
            state[key] = list({entry["path"]: entry for entry in [*state.get(key, []), *value]}.values())
        elif key in _ACCUMULATED:
            merged = [*state.get(key, []), *value]
            state[key] = list(dict.fromkeys(str(item) for item in merged if item))
        elif isinstance(value, Mapping) and isinstance(state.get(key), Mapping):
            state[key] = {**state[key], **value}
        else:
            state[key] = value
    state["managed_by"] = MARKER_TEXT
    state["version"] = STATE_VERSION
    state["platform"] = "debian"
    state.setdefault("installed_at", now)
    state["updated_at"] = now
    for forbidden in ("password", "transfer_key", "secret"):
        if _mentions(state, forbidden):
            raise ValueError(say("Stan instalacji nie może zawierać pola „{forbidden}”", forbidden=forbidden))
    return state


def _mentions(value: object, word: str) -> bool:
    if isinstance(value, Mapping):
        return any(word in str(key).lower() or _mentions(item, word) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_mentions(item, word) for item in value)
    return False


def read_state(path: str | Path) -> dict[str, Any] | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("managed_by") != MARKER_TEXT:
        return None
    return data


def write_private(path: Path, text: str, mode: int = 0o600) -> None:
    """Write ``text`` so that the file never exists with wider permissions than ``mode`` — not even for a moment."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        if os.name != "nt":
            os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
