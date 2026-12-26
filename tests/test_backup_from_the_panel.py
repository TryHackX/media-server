"""The copy asked for in the panel (backup.py): made with the real tool, checked, and only then in the place of the one before."""
from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from media_tools import script

from media_server import backup
from media_server.backup import BackupError, make_backup
from media_server.config import BackupConfig

PASSPHRASE = "dlugie haslo do kopii 1"


def _dump_tool_fits(server: str) -> bool:
    tool = script("secret-backup.py").find_mysqldump(server=server)
    if tool is None or "mariadb" not in server.lower() or int(server.split(".")[0]) < 11:
        return tool is not None
    said = subprocess.run([tool, "--version"], capture_output=True, text=True, check=False)
    return "mariadb" in said.stdout.lower()


@pytest.fixture
def set_up(app_config, bridge_db, tmp_path: Path, monkeypatch):
    if not _dump_tool_fits(str(bridge_db.value("SELECT VERSION()"))):
        pytest.skip("brak mysqldump, który czyta ten serwer")
    folder = tmp_path / "kopie"
    folder.mkdir()
    (tmp_path / "haslo.txt").write_text(PASSPHRASE + "\n", encoding="utf-8")
    database = bridge_db.config
    settings = tmp_path / "config.local.toml"
    settings.write_text(f'[database]\nhost = "{database.host}"\nport = {database.port}\nname = "{database.name}"\nuser = "{database.user}"\npassword = "{database.password}"\n', encoding="utf-8")
    return replace(app_config, source_path=settings, database=database, backup=BackupConfig(folder, tmp_path / "haslo.txt"))


def _kept(config) -> list[str]:
    return sorted(path.name for path in config.backup.folder.iterdir())


def test_a_new_copy_takes_the_place_of_the_old_one(set_up, bridge_db, monkeypatch) -> None:
    (set_up.backup.folder / "panel-20200101-000000.thxbak").write_bytes(b"the one before")
    (set_up.backup.folder / "secrets-20200101-000000.thxbak").write_bytes(b"made by hand")
    made = make_backup(set_up)
    new = Path(made["file"])
    assert _kept(set_up) == sorted([new.name, "secrets-20200101-000000.thxbak"]) and new.stat().st_size == made["bytes"]
    assert json.loads(bridge_db.value("SELECT setting_value FROM app_settings WHERE setting_key = 'backup_last'")) == made
    assert PASSPHRASE.encode() not in new.read_bytes() and b"app_settings" not in new.read_bytes()


def test_a_copy_that_cannot_be_opened_leaves_the_one_before(set_up, bridge_db, monkeypatch) -> None:
    before = set_up.backup.folder / "panel-20200101-000000.thxbak"
    before.write_bytes(b"the one before")
    real = backup._tool
    monkeypatch.setattr(backup, "_tool", lambda arguments, language: "config.local.toml" if arguments[0] == "list" else real(arguments, language))
    with pytest.raises(BackupError, match="poprzednia zostaje"):
        make_backup(set_up)
    assert _kept(set_up) == [before.name] and bridge_db.value("SELECT COUNT(*) FROM app_settings WHERE setting_key = 'backup_last'") == 0


def test_without_a_folder_or_a_passphrase_it_says_what_is_missing(set_up, tmp_path: Path) -> None:
    for settings, said in ((BackupConfig(), "\\[backup\\]"), (BackupConfig(tmp_path / "nie ma", tmp_path / "haslo.txt"), "Nie ma folderu na kopie"), (BackupConfig(set_up.backup.folder, tmp_path / "brak.txt"), "Kopia się nie udała")):
        with pytest.raises(BackupError, match=said):
            make_backup(replace(set_up, backup=settings))
    assert _kept(set_up) == []
