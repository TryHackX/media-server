"""The encrypted copy of an installation's secrets (``scripts/secret-backup.py``).

What it has to guarantee is short: the file is useless without the passphrase,
a changed file is refused rather than half-read, restoring never overwrites or
escapes its folder — and no password ever appears on a command line.
"""
from __future__ import annotations

import gzip
import importlib.util
import io
import json
import os
import sys
import tarfile
from pathlib import Path

import pytest

pytest.importorskip("cryptography")

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("secret_backup", PROJECT_ROOT / "scripts" / "secret-backup.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["secret_backup"] = module
    spec.loader.exec_module(module)
    return module


backup = _load()
PASSPHRASE = "correct horse battery staple"


def _tool(folder: Path, *, wrote: str = "", said: str = "", code: int = 0) -> str:
    """A ``mysqldump`` that notes how it was called, writes ``wrote``, complains with ``said`` and exits with ``code``."""
    script = folder / "tool.py"
    script.write_text(
        "import json, pathlib, sys\n"
        "options = pathlib.Path(sys.argv[1].split('=', 1)[1])\n"
        f"pathlib.Path({str(folder / 'called.json')!r}).write_text(json.dumps(\n"
        "    {'arguments': sys.argv[1:], 'options': str(options), 'text': options.read_text(encoding='utf-8')}), encoding='utf-8')\n"
        f"sys.stdout.write({wrote!r}); sys.stderr.write({said!r}); sys.exit({code})\n",
        encoding="utf-8",
    )
    if os.name == "nt":
        wrapper = folder / "mysqldump.cmd"
        wrapper.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        wrapper = folder / "mysqldump"
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        wrapper.chmod(0o700)
    return str(wrapper)


@pytest.fixture(autouse=True)
def _quick_key_derivation(monkeypatch: pytest.MonkeyPatch) -> None:
    # The real parameters cost 64 MiB and a moment per derivation; the format is the same with the floor.
    monkeypatch.setattr(backup, "SCRYPT", {"n": 2**14, "r": 8, "p": 1})


def _installation(tmp_path: Path) -> Path:
    root = tmp_path / "server"
    (root / "config" / "origin").mkdir(parents=True)
    (root / "integrations" / "php" / "stage").mkdir(parents=True)
    (root / "config" / "config.local.toml").write_text(
        '[security]\ntransfer_key = "KEY-VALUE-THAT-MUST-STAY-SECRET"\n'
        '[database]\nhost = "127.0.0.1"\nport = 3306\nname = "media_server"\nuser = "media_server"\n'
        'password = "DB-PASSWORD-THAT-MUST-STAY-SECRET"\n',
        encoding="utf-8",
    )
    (root / "config" / "installer.local.json").write_text('{"version": 1}', encoding="utf-8")
    (root / "config" / "origin" / "origin-key.pem").write_text("ORIGIN-KEY-THAT-MUST-STAY-SECRET", encoding="utf-8")
    (root / "config" / "origin" / "origin-cert.pem").write_text("certificate", encoding="utf-8")
    (root / "config" / "config.example.toml").write_text("# not a secret, not collected", encoding="utf-8")
    return root


def test_what_was_sealed_comes_back_and_nothing_readable_is_in_the_file() -> None:
    sealed = backup.encrypt_bytes(b"DB-PASSWORD-THAT-MUST-STAY-SECRET " * 50, PASSPHRASE)
    assert sealed.startswith(b"THXBAK1\n")
    assert b"DB-PASSWORD" not in sealed and PASSPHRASE.encode() not in sealed
    assert backup.decrypt_bytes(sealed, PASSPHRASE) == b"DB-PASSWORD-THAT-MUST-STAY-SECRET " * 50
    # Sealing the same thing twice gives two different files: a fresh salt and nonce each time.
    assert backup.encrypt_bytes(b"x", PASSPHRASE) != backup.encrypt_bytes(b"x", PASSPHRASE)


def test_a_wrong_passphrase_and_a_changed_file_are_both_refused() -> None:
    sealed = backup.encrypt_bytes(b"secret", PASSPHRASE)
    with pytest.raises(backup.BackupError, match="złe hasło albo plik został zmieniony"):
        backup.decrypt_bytes(sealed, PASSPHRASE + "!")
    flipped = bytearray(sealed)
    flipped[-1] ^= 1
    with pytest.raises(backup.BackupError, match="zmieniony"):
        backup.decrypt_bytes(bytes(flipped), PASSPHRASE)
    # The header is authenticated too: weakening a parameter in it is a failed decryption.
    weakened = sealed.replace(b'"n": 16384', b'"n": 32768')
    assert weakened != sealed
    with pytest.raises(backup.BackupError):
        backup.decrypt_bytes(weakened, PASSPHRASE)
    with pytest.raises(backup.BackupError, match="THXBAK1"):
        backup.decrypt_bytes(b"PK\x03\x04 not ours", PASSPHRASE)
    with pytest.raises(backup.BackupError, match="nagłówek"):
        backup.decrypt_bytes(b"THXBAK1\n{not json}\nxxxx", PASSPHRASE)


def test_parameters_that_would_protect_nothing_or_exhaust_memory_are_refused() -> None:
    sealed = backup.encrypt_bytes(b"secret", PASSPHRASE)
    for bad in (b'"n": 2', b'"n": 1073741824', b'"n": 16385'):
        with pytest.raises(backup.BackupError, match="parametry"):
            backup.decrypt_bytes(sealed.replace(b'"n": 16384', bad), PASSPHRASE)


def test_a_short_passphrase_is_not_accepted() -> None:
    with pytest.raises(backup.BackupError, match="co najmniej 12"):
        backup.encrypt_bytes(b"secret", "short")


def test_only_private_files_are_collected(tmp_path: Path) -> None:
    root = _installation(tmp_path)
    config = root / "config" / "config.local.toml"
    outside = tmp_path / "notes" / "notes.txt"
    outside.parent.mkdir()
    outside.write_text("deploy notes", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "mine.md").write_text("mine", encoding="utf-8")
    names = [name for name, _path in backup.collect_files(
        root, config, [str(outside), "config/installer.local.json", "docs/mine.md"])]
    assert names == [
        "config/config.local.toml", "config/installer.local.json", "config/origin/origin-cert.pem",
        "config/origin/origin-key.pem", "docs/mine.md", "external/notes/notes.txt",
    ]
    with pytest.raises(backup.BackupError, match="Nie ma takiego pliku"):
        backup.collect_files(root, config, ["config/nie-ma.toml"])


def test_files_of_the_same_name_from_different_folders_are_all_kept(tmp_path: Path) -> None:
    root = _installation(tmp_path)
    keys = [tmp_path / "apache" / "key.pem", tmp_path / "vps" / "key.pem",
            tmp_path / "old" / "vps" / "key.pem", tmp_path / "vps" / "deeper" / "key.pem"]
    for number, key in enumerate(keys):
        key.parent.mkdir(parents=True, exist_ok=True)
        key.write_text(f"key {number}", encoding="utf-8")
    files = backup.collect_files(root, root / "config" / "config.local.toml",
                                 [str(keys[0]), str(keys[1]), str(keys[2].parent), str(keys[3].parent)])

    restored = tmp_path / "restored"
    backup.extract_archive(backup.build_archive(files, None), restored)

    outside = {path.relative_to(restored / "external").as_posix(): path.read_text(encoding="utf-8")
               for path in (restored / "external").rglob("*.pem")}
    assert outside == {"apache/key.pem": "key 0", "vps/key.pem": "key 1", "vps-2/key.pem": "key 2", "deeper/key.pem": "key 3"}
    listed = (restored / "external" / "spis.txt").read_text(encoding="utf-8").splitlines()
    assert f"external/vps-2/key.pem  <-  {keys[2].resolve()}" in listed and len(listed) == 4


def test_a_configuration_kept_outside_the_program_is_found_and_brings_what_stands_beside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Debian: the release holds the code, /etc the configuration, and the next release may delete this one."""
    release = tmp_path / "opt" / "releases" / "20261226-010203"
    release.mkdir(parents=True)
    system = tmp_path / "etc" / "tryhackx-media-server"
    (system / "origin").mkdir(parents=True)
    for name in ("config.local.toml", "config.migrate.toml", "installer.json", "origin/origin-key.pem"):
        (system / name).write_text(name, encoding="utf-8")
    (system / "vps-bundle").mkdir()
    (system / "vps-bundle" / "setup.sh").write_text("made again by the installer", encoding="utf-8")
    monkeypatch.setattr(backup, "PROJECT_ROOT", release)
    monkeypatch.setattr(backup, "SYSTEM_CONFIG", system / "config.local.toml")
    monkeypatch.setattr(backup, "SYSTEM_BACKUPS", tmp_path / "var" / "backups")
    monkeypatch.setenv("SECRET_BACKUP_PASSPHRASE", PASSPHRASE)

    assert backup.main(["encrypt", "--no-database"]) == 0
    assert list(release.iterdir()) == []
    [sealed] = (tmp_path / "var" / "backups").iterdir()
    payload = backup.decrypt_bytes(sealed.read_bytes(), PASSPHRASE)
    assert [name for name, _size in backup.list_archive(payload)] == [
        "config/config.local.toml", "config/config.migrate.toml", "config/installer.json", "config/origin/origin-key.pem",
    ]
    if os.name == "posix":
        assert sealed.stat().st_mode & 0o777 == 0o600

    elsewhere = tmp_path / "other" / "my.toml"
    elsewhere.parent.mkdir()
    elsewhere.write_text("mine", encoding="utf-8")
    assert backup.main(["encrypt", "--no-database", "--config", str(elsewhere), "--output", str(tmp_path / "b.thxbak")]) == 0
    payload = backup.decrypt_bytes((tmp_path / "b.thxbak").read_bytes(), PASSPHRASE)
    assert [name for name, _size in backup.list_archive(payload)] == ["config/my.toml"]
    capsys.readouterr()
    assert backup.main(["encrypt", "--config", str(tmp_path / "none.toml")]) == 1
    assert "none.toml" in capsys.readouterr().err


@pytest.fixture
def wamp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A machine with both engines' tools in WampServer's folders and none on PATH."""
    base = tmp_path / "wamp64"
    for tool in ("mysql/mysql8.4.10/bin/mysqldump.exe", "mysql/mysql8.4.7/bin/mysqldump.exe",
                 "mariadb/mariadb11.4.9/bin/mysqldump.exe", "mariadb/mariadb11.4.9/bin/mariadb-dump.exe",
                 "mariadb/mariadb10.11.2/bin/mysqldump.exe"):
        (base / "bin" / tool).parent.mkdir(parents=True, exist_ok=True)
        (base / "bin" / tool).write_bytes(b"")
    monkeypatch.setattr(backup, "WAMP_ROOTS", (base,))
    monkeypatch.setattr(backup.shutil, "which", lambda _name: None)
    return base / "bin"


@pytest.mark.parametrize(
    ("server", "tool"),
    [
        ("11.4.9-MariaDB", "mariadb/mariadb11.4.9/bin/mariadb-dump.exe"),
        ("10.11.2-MariaDB-log", "mariadb/mariadb10.11.2/bin/mysqldump.exe"),
        ("11.8.9-MariaDB", "mariadb/mariadb11.4.9/bin/mariadb-dump.exe"),
        ("8.4.7", "mysql/mysql8.4.7/bin/mysqldump.exe"),
        ("8.0.40", "mysql/mysql8.4.10/bin/mysqldump.exe"),
        ("", "mysql/mysql8.4.10/bin/mysqldump.exe"),
    ],
)
def test_the_dump_tool_belongs_to_the_engine_that_is_running(wamp: Path, server: str, tool: str) -> None:
    assert backup.find_mysqldump(server=server) == str(wamp / tool)


def test_a_tool_of_the_wrong_engine_is_answered_with_the_right_one(wamp: Path, tmp_path: Path) -> None:
    root = _installation(tmp_path)
    said = "mysqldump: Couldn't execute '...': Unknown table 'column_statistics' in information_schema (1109)"
    with pytest.raises(backup.BackupError) as caught:
        backup.dump_database(root / "config" / "config.local.toml", _tool(tmp_path, said=said, code=2), io.BytesIO())
    assert "MariaDB" in str(caught.value) and str(wamp / "mariadb/mariadb11.4.9/bin/mariadb-dump.exe") in str(caught.value)


def test_the_archive_restores_into_an_empty_folder_and_overwrites_nothing(tmp_path: Path) -> None:
    root = _installation(tmp_path)
    files = backup.collect_files(root, root / "config" / "config.local.toml")
    payload = backup.build_archive(files, b"-- dump\nCREATE TABLE x (id INT);\n", moment=1_780_000_000)
    assert backup.list_archive(payload) == [
        ("config/config.local.toml", (root / "config/config.local.toml").stat().st_size),
        ("config/installer.local.json", 14),
        ("config/origin/origin-cert.pem", 11),
        ("config/origin/origin-key.pem", 32),
        ("database/dump.sql", 33),
    ]
    target = tmp_path / "restored"
    written = backup.extract_archive(payload, target)
    assert len(written) == 5
    assert (target / "config/config.local.toml").read_bytes() == (root / "config/config.local.toml").read_bytes()
    assert (target / "database/dump.sql").read_bytes() == b"-- dump\nCREATE TABLE x (id INT);\n"

    (target / "database/dump.sql").write_bytes(b"something newer")
    with pytest.raises(backup.BackupError, match="nie zostało nadpisane"):
        backup.extract_archive(payload, target)
    assert (target / "database/dump.sql").read_bytes() == b"something newer"


@pytest.mark.parametrize("name", ["../outside.txt", "/etc/passwd", "C:/Windows/x", "a\\..\\b"])
def test_an_archive_that_tries_to_leave_its_folder_is_refused(tmp_path: Path, name: str) -> None:
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb") as compressed, tarfile.open(fileobj=compressed, mode="w") as archive:
        info = tarfile.TarInfo(name)
        info.size = 1
        archive.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(backup.BackupError, match="niedozwolony wpis"):
        backup.extract_archive(buffer.getvalue(), tmp_path / "out")
    assert not (tmp_path / "outside.txt").exists()


def test_the_database_password_reaches_mysqldump_through_a_file_never_the_command_line(tmp_path: Path) -> None:
    root = _installation(tmp_path)
    sink = io.BytesIO()
    backup.dump_database(root / "config" / "config.local.toml", _tool(tmp_path, wrote="-- dump of media_server"), sink)

    assert sink.getvalue() == b"-- dump of media_server"
    called = json.loads((tmp_path / "called.json").read_text(encoding="utf-8"))
    arguments = called["arguments"]
    assert arguments[0].startswith("--defaults-extra-file=") and arguments[-1] == "media_server"
    assert "--single-transaction" in arguments and "--no-tablespaces" in arguments
    assert not any("SECRET" in part for part in arguments)
    assert 'password="DB-PASSWORD-THAT-MUST-STAY-SECRET"' in called["text"] and 'user="media_server"' in called["text"]
    assert not Path(called["options"]).exists(), "the option file is removed as soon as the dump is taken"


def test_a_failed_dump_says_so_and_leaves_no_password_file(tmp_path: Path) -> None:
    root = _installation(tmp_path)
    tool = _tool(tmp_path, said="mysqldump: Got error: 1045: Access denied\n", code=2)
    with pytest.raises(backup.BackupError, match="1045"):
        backup.dump_database(root / "config" / "config.local.toml", tool, io.BytesIO())
    called = json.loads((tmp_path / "called.json").read_text(encoding="utf-8"))
    assert not Path(called["options"]).exists()


def test_a_plain_dump_keeps_the_newest_few_and_leaves_no_half_of_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _installation(tmp_path)
    monkeypatch.setattr(backup, "PROJECT_ROOT", root)
    monkeypatch.setattr(backup, "server_version", lambda _config: "")
    folder = tmp_path / "dumps"
    folder.mkdir()
    for day in range(1, 5):
        old = folder / f"media_server-2026010{day}-000000.sql.gz"
        old.write_bytes(b"old")
        os.utime(old, (day, day))
    (folder / "another_base-20260101-000000.sql.gz").write_bytes(b"not ours")
    command = ["database", "--output-dir", str(folder), "--keep", "3", "--mysqldump"]

    assert backup.main([*command, _tool(tmp_path, said="mysqldump: disk full", code=2)]) == 1
    assert "disk full" in capsys.readouterr().err
    assert len(list(folder.iterdir())) == 5, "a failed copy neither stays nor costs an older one"

    assert backup.main([*command, _tool(tmp_path, wrote="CREATE TABLE a (id INT);")]) == 0
    dumps = sorted(folder.glob("media_server-*.sql.gz"))
    assert [path.name for path in dumps[:2]] == ["media_server-20260103-000000.sql.gz", "media_server-20260104-000000.sql.gz"]
    assert len(dumps) == 3 and gzip.decompress(dumps[2].read_bytes()) == b"CREATE TABLE a (id INT);"
    assert (folder / "another_base-20260101-000000.sql.gz").exists()
    if os.name == "posix":
        assert dumps[2].stat().st_mode & 0o777 == 0o600


def test_the_whole_command_from_installation_to_restored_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _installation(tmp_path)
    monkeypatch.setattr(backup, "PROJECT_ROOT", root)
    monkeypatch.setattr(backup, "dump_database", lambda _config, _tool, sink: sink.write(b"-- DUMP-THAT-MUST-STAY-SECRET\n"))
    monkeypatch.setattr(backup, "find_mysqldump", lambda _explicit=None, _server="": "mysqldump")
    monkeypatch.setattr(backup, "server_version", lambda _config: "")
    monkeypatch.setenv("SECRET_BACKUP_PASSPHRASE", PASSPHRASE)
    sealed = tmp_path / "copy.thxbak"

    assert backup.main(["encrypt", "--output", str(sealed)]) == 0
    out = capsys.readouterr().out
    assert "config/config.local.toml" in out and "database/dump.sql" in out
    raw = sealed.read_bytes()
    for secret in (b"KEY-VALUE-THAT-MUST-STAY-SECRET", b"DB-PASSWORD-THAT-MUST-STAY-SECRET", b"ORIGIN-KEY-THAT-MUST-STAY-SECRET",
                   b"DUMP-THAT-MUST-STAY-SECRET", b"config.local.toml"):
        assert secret not in raw, "not even the file names are readable without the passphrase"
    # An existing copy is never overwritten.
    assert backup.main(["encrypt", "--output", str(sealed)]) == 1
    assert "nie zostanie nadpisany" in capsys.readouterr().err

    assert backup.main(["list", str(sealed)]) == 0
    assert "config/origin/origin-key.pem" in capsys.readouterr().out

    restored = tmp_path / "restored"
    assert backup.main(["decrypt", str(sealed), "--output-dir", str(restored)]) == 0
    assert (restored / "config/origin/origin-key.pem").read_text(encoding="utf-8") == "ORIGIN-KEY-THAT-MUST-STAY-SECRET"
    assert (restored / "database/dump.sql").read_bytes() == b"-- DUMP-THAT-MUST-STAY-SECRET\n"
    capsys.readouterr()

    monkeypatch.setenv("SECRET_BACKUP_PASSPHRASE", "not the passphrase at all")
    assert backup.main(["decrypt", str(sealed), "--output-dir", str(tmp_path / "other")]) == 1
    assert "złe hasło" in capsys.readouterr().err and not (tmp_path / "other").exists()


def test_the_passphrase_can_come_from_a_file_and_never_from_a_pipe_by_accident(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = tmp_path / "passphrase.txt"
    secret.write_text("\ufeff" + PASSPHRASE + "\nsecond line is ignored\n", encoding="utf-8")
    args = backup._parser().parse_args(["list", "x.thxbak", "--passphrase-file", str(secret)])
    assert backup.read_passphrase(args, confirm=False) == PASSPHRASE

    monkeypatch.delenv("SECRET_BACKUP_PASSPHRASE", raising=False)
    monkeypatch.setattr(backup.sys, "stdin", io.StringIO(PASSPHRASE))
    args = backup._parser().parse_args(["list", "x.thxbak"])
    with pytest.raises(backup.BackupError, match="Brak terminala"):
        backup.read_passphrase(args, confirm=False)


def test_without_a_dump_tool_the_backup_says_how_to_continue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _installation(tmp_path)
    monkeypatch.setattr(backup, "PROJECT_ROOT", root)
    monkeypatch.setattr(backup, "find_mysqldump", lambda _explicit=None, _server="": None)
    monkeypatch.setattr(backup, "server_version", lambda _config: "")
    monkeypatch.setenv("SECRET_BACKUP_PASSPHRASE", PASSPHRASE)
    assert backup.main(["encrypt", "--output", str(tmp_path / "a.thxbak")]) == 1
    assert "--no-database" in capsys.readouterr().err
    assert backup.main(["encrypt", "--output", str(tmp_path / "a.thxbak"), "--no-database"]) == 0
    payload = backup.decrypt_bytes((tmp_path / "a.thxbak").read_bytes(), PASSPHRASE)
    assert "database/dump.sql" not in [name for name, _size in backup.list_archive(payload)]
