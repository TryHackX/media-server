"""An encrypted copy of the settings, the keys and the database, made when the panel asks for it (scripts/secret-backup.py does the work).

Where it goes and what it is locked with stand in the settings file and not in the panel: whoever took over an administrator's account must not
write over the disk of the server.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from .config import PROJECT_ROOT, AppConfig
from .database import connect_rows
from .told import ToldError

LAST = "backup_last"
_TOOL = PROJECT_ROOT / "scripts" / "secret-backup.py"
_NAME = "panel-"
_SUFFIX = ".thxbak"
_DUMP = "database/dump.sql"
_SECONDS = 3600


class BackupError(ToldError):
    pass


def ready(config: AppConfig) -> bool:
    return config.backup.folder is not None and config.backup.passphrase_file is not None


def _tool(arguments: Sequence[str], language: str) -> str:
    try:
        done = subprocess.run([sys.executable, "-X", "utf8", str(_TOOL), *arguments], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=_SECONDS, check=False, env={**os.environ, "MEDIA_SERVER_LANGUAGE": language})
    except subprocess.TimeoutExpired as exc:
        raise BackupError("Kopia trwała ponad godzinę, więc została przerwana") from exc
    if done.returncode != 0:
        raise BackupError("Kopia się nie udała", done.stderr.strip().removeprefix("Błąd: ").removeprefix("Error: ")[-600:])
    return done.stdout


def make_backup(config: AppConfig, language: str = "pl") -> dict[str, Any]:
    """The copy before this one goes away only when the new one was opened with the passphrase and holds the database."""
    folder, passphrase = config.backup.folder, config.backup.passphrase_file
    if folder is None or passphrase is None:
        raise BackupError("W pliku ustawień nie ma sekcji [backup] z folderem i plikiem z hasłem")
    if not folder.is_dir():
        raise BackupError("Nie ma folderu na kopie. Podłącz dysk albo popraw [backup] folder", str(folder))
    target = folder / f"{_NAME}{time.strftime('%Y%m%d-%H%M%S')}{_SUFFIX}"
    lock = ["--passphrase-file", str(passphrase)]
    try:
        _tool(["encrypt", "--output", str(target), "--config", str(config.source_path), *lock], language)
        if _DUMP not in _tool(["list", str(target), *lock], language):
            raise BackupError("W nowej kopii nie ma bazy, więc poprzednia zostaje", target.name)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    for older in folder.glob(f"{_NAME}*{_SUFFIX}"):
        if older != target:
            older.unlink(missing_ok=True)
    made = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "file": str(target), "bytes": target.stat().st_size}
    with connect_rows(config.database) as connection, connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO app_settings (setting_key, setting_value) VALUES (%s, %s) ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value)",
            (LAST, json.dumps(made, ensure_ascii=False)),
        )
    return made
