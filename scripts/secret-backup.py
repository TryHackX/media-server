#!/usr/bin/env python3
"""An encrypted copy of everything a server cannot be rebuilt without: the settings, the keys and the database.

    .venv\\Scripts\\python.exe scripts\\secret-backup.py encrypt            # makes backups\\secrets-<date>.thxbak
    .venv\\Scripts\\python.exe scripts\\secret-backup.py list   backups\\secrets-….thxbak
    .venv\\Scripts\\python.exe scripts\\secret-backup.py decrypt backups\\secrets-….thxbak --output-dir D:\\restored

docs/BACKUP.md describes both systems and what to do with the file. ``database`` writes the dump alone, compressed but
readable: the copy the Debian release script takes before it migrates.

The format: one line of JSON (algorithm, scrypt parameters, salt, nonce), authenticated together with the data, then
AES-256-GCM over a gzip-compressed tar. The dump goes from ``mysqldump`` straight into it and never lies on the disk in
the clear. The passphrase is asked for, or read from ``--passphrase-file`` or ``SECRET_BACKUP_PASSPHRASE``; it is never
an argument.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import gzip
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from media_server.texts import say

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MAGIC = b"THXBAK1\n"
MINIMUM_PASSPHRASE = 12
# 64 MiB of memory per guess: comfortable on a server, expensive for somebody with a dictionary.
SCRYPT = {"n": 2**16, "r": 8, "p": 1}
# Where the Debian installer keeps the configuration, and where a copy is safe from the next release.
SYSTEM_CONFIG = Path("/etc/tryhackx-media-server/config.local.toml")
SYSTEM_BACKUPS = Path("/var/backups/tryhackx-media-server")
WAMP_ROOTS = (Path("C:/wamp64"), Path("D:/wamp64"), PROJECT_ROOT.parent)
BESIDE_CONFIG = ("config.migrate.toml", "installer.json", "installer.local.json", "vps_known_hosts", "origin", "tls")
BRIDGE_CONFIG = "integrations/php/stage/config.local.php"
DUMP_NAME = "database/dump.sql"
OUTSIDE_LIST = "external/list.txt"
# What the application's own account (data rights only) is able to dump.
DUMP_OPTIONS = ("--single-transaction", "--skip-lock-tables", "--no-tablespaces", "--skip-events", "--skip-triggers",
                "--default-character-set=utf8mb4", "--hex-blob")


class BackupError(RuntimeError):
    """Nothing was written (or nothing was restored); the message says why."""


def _crypto():
    try:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    except ImportError as exc:
        raise BackupError(say(
            "Brak pakietu cryptography — uruchom ten skrypt Pythonem z .venv (np. .venv\\Scripts\\python.exe).",
            "The package cryptography is missing. Run this script with the Python from .venv (for example .venv\\Scripts\\python.exe).",
        )) from exc
    return AESGCM, Scrypt, InvalidTag


def _derive(passphrase: str, salt: bytes, parameters: dict[str, int]) -> bytes:
    _aesgcm, scrypt, _invalid = _crypto()
    n, r, p = int(parameters["n"]), int(parameters["r"]), int(parameters["p"])
    # Parameters come from the file being opened: refuse ones that would exhaust memory or protect nothing.
    if n < 2**14 or n > 2**20 or n & (n - 1) or not 1 <= r <= 16 or not 1 <= p <= 4:
        raise BackupError(say("Plik ma nieprawidłowe parametry wyprowadzania klucza.", "The file has invalid parameters for deriving the key."))
    return scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(passphrase.encode("utf-8"))


def encrypt_bytes(plaintext: bytes, passphrase: str) -> bytes:
    """Seal ``plaintext`` under ``passphrase``: header line, then AES-256-GCM ciphertext."""
    if len(passphrase) < MINIMUM_PASSPHRASE:
        raise BackupError(say(
            f"Hasło kopii musi mieć co najmniej {MINIMUM_PASSPHRASE} znaków.", f"The password of a copy must be at least {MINIMUM_PASSPHRASE} characters long."
        ))
    aesgcm, _scrypt, _invalid = _crypto()
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    header = json.dumps(
        {
            "format": 1,
            "cipher": "AES-256-GCM",
            "kdf": "scrypt",
            **SCRYPT,
            "salt": base64.b64encode(salt).decode("ascii"),
            "nonce": base64.b64encode(nonce).decode("ascii"),
        },
        sort_keys=True,
    ).encode("ascii") + b"\n"
    key = _derive(passphrase, salt, SCRYPT)
    return MAGIC + header + aesgcm(key).encrypt(nonce, plaintext, MAGIC + header)


def _damaged() -> str:
    return say("Plik kopii jest uszkodzony (nagłówek).", "The file of the copy is damaged (its header).")


def decrypt_bytes(blob: bytes, passphrase: str) -> bytes:
    if not blob.startswith(MAGIC):
        raise BackupError(say(
            "To nie jest plik kopii sekretów (brak nagłówka THXBAK1).", "This is not an encrypted copy (the header THXBAK1 is missing)."
        ))
    header_end = blob.find(b"\n", len(MAGIC))
    if header_end < 0 or header_end > 4096:
        raise BackupError(_damaged())
    header_line = blob[len(MAGIC):header_end + 1]
    try:
        header = json.loads(header_line)
        if header.get("format") != 1 or header.get("cipher") != "AES-256-GCM" or header.get("kdf") != "scrypt":
            raise BackupError(say("Nieobsługiwana wersja formatu kopii.", "The copy is in a version of the format that is not supported."))
        salt, nonce = base64.b64decode(header["salt"]), base64.b64decode(header["nonce"])
        parameters = {name: int(header[name]) for name in ("n", "r", "p")}
    except (ValueError, KeyError, TypeError) as exc:
        raise BackupError(_damaged()) from exc
    aesgcm, _scrypt, invalid = _crypto()
    key = _derive(passphrase, salt, parameters)
    try:
        return aesgcm(key).decrypt(nonce, blob[header_end + 1:], MAGIC + header_line)
    except invalid as exc:
        raise BackupError(say(
            "Nie udało się odszyfrować: złe hasło albo plik został zmieniony.", "The copy could not be opened: the password is wrong, or the file was changed."
        )) from exc


# -- what goes in ---------------------------------------------------------------------------


def find_config(explicit: Path | None = None) -> Path:
    if explicit is not None:
        if not os.path.isfile(explicit):
            raise BackupError(say(
                f"Nie ma takiego pliku konfiguracji albo brak prawa odczytu: {explicit}", f"There is no such settings file, or it may not be read: {explicit}"
            ))
        return explicit.resolve()
    own = PROJECT_ROOT / "config" / "config.local.toml"
    return SYSTEM_CONFIG if not own.is_file() and os.path.isfile(SYSTEM_CONFIG) else own


def collect_files(root: Path, config: Path, extra: Sequence[str] = ()) -> list[tuple[str, Path]]:
    """``(name in the archive, file on disk)`` for everything that exists.

    The private configuration goes under ``config/``, wherever it was; the rest keeps its place, or stands under ``external/`` in a folder
    named after its own.
    """
    found: dict[str, Path] = {}
    outside: dict[Path, str] = {}

    def files_of(path: Path) -> list[Path]:
        if path.is_dir():
            return sorted(file for file in path.rglob("*") if file.is_file())
        return [path] if path.is_file() else []

    def outside_folder(folder: Path) -> str:
        if folder not in outside:
            wanted = folder.name or folder.drive.strip(":") or "dysk"
            taken = {label.casefold() for label in outside.values()}
            label, number = wanted, 2
            while label.casefold() in taken:
                label, number = f"{wanted}-{number}", number + 1
            outside[folder] = label
        return outside[folder]

    for path in (config, *(config.parent / name for name in BESIDE_CONFIG)):
        for file in files_of(path):
            found["config/" + file.relative_to(config.parent).as_posix()] = file.resolve()
    if (root / BRIDGE_CONFIG).is_file():
        found[BRIDGE_CONFIG] = (root / BRIDGE_CONFIG).resolve()
    for named in extra:
        path = (Path(named) if Path(named).is_absolute() else root / named).resolve()
        if not path.exists():
            raise BackupError(say(f"Nie ma takiego pliku ani katalogu: {named}", f"There is no such file or folder: {named}"))
        folder = path if path.is_dir() else path.parent
        for file in files_of(path):
            if file in found.values():
                continue
            if file.is_relative_to(root.resolve()):
                found[file.relative_to(root.resolve()).as_posix()] = file
            else:
                found[f"external/{outside_folder(folder)}/{file.relative_to(folder).as_posix()}"] = file
    return sorted(found.items())


def _database_settings(config: Path) -> dict[str, Any]:
    try:
        settings = tomllib.loads(config.read_text(encoding="utf-8")).get("database", {})
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise BackupError(say(f"Nie można odczytać {config}: {exc}", f"{config} cannot be read: {exc}")) from exc
    if not settings.get("name") or not settings.get("user"):
        raise BackupError(say(
            "W konfiguracji brakuje [database] name albo user — nie ma czego zrzucać.",
            "The settings file has no [database] name or user, so it is not known what to copy.",
        ))
    return settings


def server_version(config: Path) -> str:
    """What the database server calls itself ("8.4.7", "11.4.9-MariaDB"), or nothing when it does not answer."""
    settings = _database_settings(config)
    try:
        import pymysql

        with pymysql.connect(
            host=str(settings.get("host", "127.0.0.1")), port=int(settings.get("port", 3306)),
            user=str(settings["user"]), password=str(settings.get("password", "")).encode("utf-8"),
            connect_timeout=5, read_timeout=5,
        ) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT VERSION()")
            return str(cursor.fetchone()[0])
    except Exception:
        return ""


def find_mysqldump(explicit: str | None = None, server: str = "") -> str | None:
    """The dump tool of the engine the server runs: MySQL's own does not read a MariaDB."""
    if explicit:
        if Path(explicit).is_file():
            return explicit
        raise BackupError(say(f"Nie znaleziono mysqldump: {explicit}", f"mysqldump was not found: {explicit}"))
    version = server.split("-")[0]

    def preference(path: Path) -> tuple[bool, list[int]]:
        folder = path.parents[1].name
        return bool(version) and folder.endswith(version), [int(part) for part in re.findall(r"\d+", folder)]

    engines = [("mysql", ("mysqldump",)), ("mariadb", ("mariadb-dump", "mysqldump"))]
    if "mariadb" in server.lower():
        engines.reverse()
    for engine, names in engines:
        on_path = shutil.which(names[0])
        if on_path:
            return on_path
        # WampServer does not put its tools on PATH.
        for base in WAMP_ROOTS:
            matches = [path for name in names for path in base.glob(f"bin/{engine}/{engine}*/bin/{name}.exe")]
            if matches:
                return str(max(matches, key=preference))
    return None


def dump_command(mysqldump: str, options_file: Path, database: str) -> list[str]:
    # --defaults-extra-file must come first; the password is in that file, never here.
    return [mysqldump, f"--defaults-extra-file={options_file}", *DUMP_OPTIONS, database]


def dump_database(config_path: Path, mysqldump: str, sink: BinaryIO) -> None:
    """The whole database as SQL text into ``sink``, taken with the credentials of the private configuration."""
    database = _database_settings(config_path)

    def quoted(value: object) -> str:
        return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'

    options = (
        "[client]\n"
        f"user={quoted(database['user'])}\npassword={quoted(database.get('password', ''))}\n"
        f"host={database.get('host', '127.0.0.1')}\nport={int(database.get('port', 3306))}\nprotocol=tcp\n"
    )
    descriptor, raw_path = tempfile.mkstemp(prefix="thx-dump-", suffix=".cnf")
    options_file = Path(raw_path)
    try:
        # mkstemp gives a file only this account can read; filled, used once and removed.
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(options)
        code, said = _run_into(dump_command(mysqldump, options_file, str(database["name"])), sink)
    finally:
        options_file.unlink(missing_ok=True)
    if code != 0:
        detail = (said.strip().splitlines() or [say("brak komunikatu", "it said nothing")])[-1]
        message = say(f"mysqldump zakończył się kodem {code}: {detail}", f"mysqldump ended with code {code}: {detail}")
        if "column_statistics" in said:
            fitting = find_mysqldump(server="MariaDB")
            message += say(
                ". To narzędzie MySQL-a, a baza to MariaDB: podaj jej własne przez --mysqldump",
                ". This is the tool of MySQL, and the database is MariaDB: name its own with --mysqldump",
            )
            if fitting and Path(fitting) != Path(mysqldump):
                message += f' "{fitting}"'
        raise BackupError(message)


def _run_into(command: list[str], sink: BinaryIO) -> tuple[int, str]:
    """Run ``command`` with its output going into ``sink``; the exit code and what it said on stderr."""
    with tempfile.TemporaryFile() as errors:
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors)
        except OSError as exc:
            raise BackupError(say(f"Nie udało się uruchomić mysqldump: {exc}", f"mysqldump could not be started: {exc}")) from exc
        with process:
            assert process.stdout is not None
            try:
                shutil.copyfileobj(process.stdout, sink, 1024 * 1024)
            except BaseException:
                process.kill()
                raise
        errors.seek(0)
        return process.returncode, errors.read().decode("utf-8", errors="replace")


def dump_to_folder(config_path: Path, mysqldump: str, folder: Path, keep: int) -> Path:
    """A compressed dump of the database alone in ``folder``, where the newest ``keep`` stay."""
    name = str(_database_settings(config_path)["name"])
    target = folder / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.sql.gz"
    with _private_file(target) as handle, gzip.GzipFile(fileobj=handle, mode="wb") as compressed:
        dump_database(config_path, mysqldump, compressed)
    dumps = sorted(folder.glob(f"{name}-*.sql.gz"), key=lambda path: path.stat().st_mtime, reverse=True)
    for old in dumps[keep:]:
        old.unlink()
    return target


@contextmanager
def _private_file(target: Path) -> Iterator[BinaryIO]:
    """A new file only this account can read; half of one is removed."""
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            yield handle
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def build_archive(files: Sequence[tuple[str, Path]], dump: bytes | None, *, moment: float | None = None) -> bytes:
    """A gzip-compressed tar of the files (and the dump), built in memory."""
    buffer = io.BytesIO()
    stamp = int(moment if moment is not None else time.time())
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=stamp) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as archive:
            def add(name: str, data: bytes) -> None:
                info = tarfile.TarInfo(name)
                info.size, info.mtime, info.mode = len(data), stamp, 0o600
                archive.addfile(info, io.BytesIO(data))

            for name, path in files:
                add(name, path.read_bytes())
            outside = [f"{name}  <-  {path}\n" for name, path in files if name.startswith("external/")]
            if outside:
                add(OUTSIDE_LIST, "".join(outside).encode("utf-8"))
            if dump is not None:
                add(DUMP_NAME, dump)
    return buffer.getvalue()


def _safe_members(archive: tarfile.TarFile) -> list[tarfile.TarInfo]:
    members = []
    for member in archive.getmembers():
        name = PurePosixPath(member.name)
        if not member.isfile() or name.is_absolute() or ".." in name.parts or ":" in member.name or "\\" in member.name:
            raise BackupError(say(f"Kopia zawiera niedozwolony wpis: {member.name!r}", f"The copy holds an entry that is not allowed: {member.name!r}"))
        members.append(member)
    return members


def list_archive(payload: bytes) -> list[tuple[str, int]]:
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(payload)), mode="r") as archive:
        return [(member.name, member.size) for member in _safe_members(archive)]


def extract_archive(payload: bytes, output_dir: Path) -> list[Path]:
    """Write the files under ``output_dir``; never over an existing file, never outside the folder."""
    written: list[Path] = []
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(payload)), mode="r") as archive:
        members = _safe_members(archive)
        clashes = [member.name for member in members if (output_dir / member.name).exists()]
        if clashes:
            raise BackupError(say(
                "Katalog docelowy ma już takie pliki (nic nie zostało nadpisane): ", "The folder has these files already (nothing was overwritten): "
            ) + ", ".join(clashes[:5]))
        for member in members:
            target = output_dir / member.name
            source = archive.extractfile(member)
            assert source is not None
            # On Windows the folder chosen for the restore decides who can read it.
            with _private_file(target) as handle:
                shutil.copyfileobj(source, handle)
            written.append(target)
    return written


# -- the command line -----------------------------------------------------------------------


def read_passphrase(args: argparse.Namespace, *, confirm: bool) -> str:
    if args.passphrase_file:
        try:
            lines = Path(args.passphrase_file).read_text(encoding="utf-8-sig").splitlines()
        except OSError as exc:
            raise BackupError(say(f"Nie można odczytać pliku z hasłem: {exc}", f"The file with the password cannot be read: {exc}")) from exc
        return lines[0] if lines else ""
    from_environment = os.environ.get("SECRET_BACKUP_PASSPHRASE")
    if from_environment is not None:
        return from_environment
    if not sys.stdin.isatty():
        raise BackupError(say(
            "Brak terminala do zapytania o hasło — użyj --passphrase-file albo SECRET_BACKUP_PASSPHRASE.",
            "There is no terminal to ask for the password in. Use --passphrase-file or SECRET_BACKUP_PASSPHRASE.",
        ))
    first = getpass.getpass(say("Hasło kopii (co najmniej 12 znaków): ", "Password of the copy (at least 12 characters): "))
    if confirm and getpass.getpass(say("Powtórz hasło: ", "Repeat the password: ")) != first:
        raise BackupError(say("Hasła nie są identyczne.", "The passwords do not match."))
    return first


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=say(
        "Zaszyfrowana kopia sekretów instalacji (konfiguracja, klucze, zrzut bazy)", "An encrypted copy of the settings, the keys and the database"
    ))
    commands = parser.add_subparsers(dest="command", required=True)

    def passphrase_options(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--passphrase-file", help=say(
            "Plik, którego pierwsza linia jest hasłem (zamiast pytania)", "File whose first line is the password (instead of a question)"
        ))

    def source_options(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--config", type=Path, metavar=say("PLIK", "FILE"), help=say(
            f"Prywatna konfiguracja (domyślnie config/config.local.toml, na Debianie {SYSTEM_CONFIG.as_posix()})",
            f"The settings file (config/config.local.toml unless given, on Debian {SYSTEM_CONFIG.as_posix()})",
        ))
        sub.add_argument("--mysqldump", help=say(
            "Ścieżka do mysqldump (domyślnie pasujący do serwera: PATH albo WampServer)",
            "Path of mysqldump (unless given, the one that fits the database server, from PATH or WampServer)",
        ))

    encrypt = commands.add_parser("encrypt", help=say("Zrób zaszyfrowaną kopię", "Make an encrypted copy"))
    encrypt.add_argument("--output", type=Path, help=say(
        f"Plik wynikowy (domyślnie backups/secrets-<data>.thxbak, na Debianie w {SYSTEM_BACKUPS.as_posix()})",
        f"The file to make (backups/secrets-<date>.thxbak unless given, on Debian in {SYSTEM_BACKUPS.as_posix()})",
    ))
    encrypt.add_argument("--include", action="append", default=[], metavar=say("ŚCIEŻKA", "PATH"),
                         help=say("Dodatkowy plik lub katalog", "Another file or folder to take"))
    encrypt.add_argument("--no-database", action="store_true", help=say("Bez zrzutu bazy danych", "Without the database"))
    source_options(encrypt)
    passphrase_options(encrypt)

    database = commands.add_parser("database", help=say(
        "Zrzuć samą bazę do pliku .sql.gz, bez szyfrowania", "Save the database alone in a .sql.gz file, not encrypted"
    ))
    database.add_argument("--output-dir", type=Path, help=say(
        f"Folder na zrzuty (domyślnie backups/database, na Debianie {SYSTEM_BACKUPS.as_posix()}/database)",
        f"Folder for these copies (backups/database unless given, on Debian {SYSTEM_BACKUPS.as_posix()}/database)",
    ))
    database.add_argument("--keep", type=int, default=5, metavar="N",
                          help=say("Ile najnowszych zrzutów zostawić (domyślnie 5)", "How many of the newest copies to keep (5 unless given)"))
    source_options(database)

    for name, text in (("list", say("Pokaż, co jest w kopii", "Show what is in a copy")), ("decrypt", say("Odtwórz pliki z kopii", "Restore the files of a copy"))):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("file", type=Path)
        passphrase_options(sub)
        if name == "decrypt":
            sub.add_argument("--output-dir", type=Path, required=True, help=say(
                "Katalog, do którego trafią pliki (pusty albo nowy)", "Folder for the files (empty or new)"
            ))
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    try:
        if args.command in ("encrypt", "database"):
            config = find_config(args.config)
            backups = SYSTEM_BACKUPS if config.parent == SYSTEM_CONFIG.parent else PROJECT_ROOT / "backups"
            mysqldump = None
            if args.command == "database" or not args.no_database:
                if not config.is_file():
                    raise BackupError(say(
                        f"Nie widać prywatnej konfiguracji ({config}), więc nie wiadomo, którą bazę zrzucić. Wskaż ją przez"
                        " --config, a na Debianie uruchom polecenie przez sudo.",
                        f"The settings file cannot be seen ({config}), so it is not known which database to copy. Name it with"
                        " --config, and on Debian run the command with sudo.",
                    ))
                mysqldump = find_mysqldump(args.mysqldump, server_version(config))
                if mysqldump is None:
                    raise BackupError(say(
                        "Nie znaleziono mysqldump — wskaż go przez --mysqldump albo użyj --no-database.",
                        "mysqldump was not found. Name it with --mysqldump or use --no-database.",
                    ))
        if args.command == "database":
            if args.keep < 1:
                raise BackupError(say("--keep musi wynosić co najmniej 1.", "--keep must be at least 1."))
            written_dump = dump_to_folder(config, mysqldump, args.output_dir or backups / "database", args.keep)
            size = f"{written_dump.stat().st_size / 1048576:.2f} MiB"
            print(say(f"Kopia bazy: {written_dump}  ({size}, bez szyfrowania)", f"Copy of the database: {written_dump}  ({size}, not encrypted)"))
            return 0
        if args.command == "encrypt":
            files = collect_files(PROJECT_ROOT, config, args.include)
            dump: bytes | None = None
            if mysqldump is not None:
                buffer = io.BytesIO()
                dump_database(config, mysqldump, buffer)
                dump = buffer.getvalue()
            if not files and dump is None:
                raise BackupError(say(
                    "Nie ma czego kopiować: brak prywatnej konfiguracji i brak zrzutu bazy.", "There is nothing to copy: no settings file and no database."
                ))
            passphrase = read_passphrase(args, confirm=True)
            sealed = encrypt_bytes(build_archive(files, dump), passphrase)
            target = args.output or backups / f"secrets-{time.strftime('%Y%m%d-%H%M%S')}.thxbak"
            if target.exists():
                raise BackupError(say(
                    f"Plik już istnieje i nie zostanie nadpisany: {target}", f"This file is there already and will not be overwritten: {target}"
                ))
            with _private_file(target) as handle:
                handle.write(sealed)
            for name, _path in files:
                print(f"  + {name}")
            if dump is not None:
                size = f"{len(dump) / 1048576:.1f} MiB"
                print(say(f"  + {DUMP_NAME}  ({size} przed kompresją)", f"  + {DUMP_NAME}  ({size} before compression)"))
            size = f"{len(sealed) / 1048576:.2f} MiB"
            print(say(f"Zaszyfrowana kopia: {target}  ({size})", f"Encrypted copy: {target}  ({size})"))
            print(say(
                "Bez hasła tego pliku nie da się odczytać — i bez hasła nie odczytasz go także Ty.",
                "Without the password nobody can open this file, and neither can you.",
            ))
            return 0
        blob = args.file.read_bytes()
        payload = decrypt_bytes(blob, read_passphrase(args, confirm=False))
        if args.command == "list":
            for name, size in list_archive(payload):
                print(f"{size:>12}  {name}")
            return 0
        written = extract_archive(payload, args.output_dir)
        for path in written:
            print(f"  {path}")
        print(say(
            f"Odtworzono {len(written)} plików do {args.output_dir}. To są sekrety w czystej postaci — usuń je po użyciu.",
            f"Files restored to {args.output_dir}: {len(written)}. They are secrets anybody can read, so delete them after use.",
        ))
        return 0
    except BackupError as failure:
        print(say(f"Błąd: {failure}", f"Error: {failure}"), file=sys.stderr)
        return 1
    except OSError as failure:
        print(say(f"Błąd: {failure}", f"Error: {failure}"), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
