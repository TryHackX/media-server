from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

import pymysql
from pymysql.cursors import Cursor, DictCursor

from .config import DatabaseConfig
from .texts import Sentence


class MigrationError(RuntimeError):
    pass


_MIGRATION_NAME = re.compile(r"^(\d+)_.*\.sql$")
_SPLIT_MARKER = "-- migrate:split"
_LEADING_COMMENTS = re.compile(r"(?:\s+|--[^\n]*|/\*.*?\*/)*", re.DOTALL)
_ROW_STATEMENTS = frozenset({"INSERT", "UPDATE", "DELETE", "REPLACE"})
# What the server answers when a table, column, key or constraint is already there, or already gone.
_ALREADY_DONE = frozenset({1050, 1051, 1060, 1061, 1091, 1826, 3821, 3822, 3940})
# The same as in integrations/php/Database.php. Left to the server, a word too long was cut on one machine and refused on another.
SQL_MODE = "STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION"
_ANSWER_SECONDS = 30
_BUSY_TABLE_SECONDS = 20
_OTHER_RUN_SECONDS = 30


def _connect(config: DatabaseConfig, *, timeout: int | None = None, cursorclass: type[Cursor] = Cursor):
    return pymysql.connect(
        host=config.host,
        port=config.port,
        user=config.user,
        # PyMySQL sends text as Latin-1; the server and its own tools take the password as UTF-8.
        password=config.password.encode("utf-8"),
        database=config.name,
        charset="utf8mb4",
        cursorclass=cursorclass,
        init_command=f"SET SESSION sql_mode = '{SQL_MODE}'",
        autocommit=True,
        connect_timeout=5,
        read_timeout=timeout,
        write_timeout=timeout,
    )


def connect_rows(config: DatabaseConfig):
    """A connection whose rows are dictionaries, with the long timeouts a scan or a worker needs."""
    return _connect(config, timeout=120, cursorclass=DictCursor)


def in_transaction(connection: Any, work: Callable[[Any], None]) -> None:
    """Run ``work(cursor)`` as one transaction: one commit, and with it one flush of the log, however many rows."""
    connection.begin()
    try:
        with connection.cursor() as cursor:
            work(cursor)
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def lock_name(config: DatabaseConfig, purpose: str) -> str:
    """A GET_LOCK name for one database: the names themselves are shared by the whole server."""
    return "tryhackx:" + _checksum(f"{config.name}:{purpose}")[:48]


def load_archive_manifest(config: DatabaseConfig, manifest_id: str) -> bytes | None:
    """The stored file list of a large archive (migration 042), while it is valid."""
    with _connect(config, timeout=_ANSWER_SECONDS) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT items_json FROM archive_manifests"
                " WHERE manifest_key = UNHEX(%s) AND expires_at > CURRENT_TIMESTAMP(6) LIMIT 1",
                (manifest_id,),
            )
            row = cursor.fetchone()
    return None if row is None else bytes(row[0])


def check_database(config: DatabaseConfig) -> None:
    with _connect(config, timeout=_ANSWER_SECONDS) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            if cursor.fetchone() != (1,):
                raise MigrationError(Sentence("Baza nie odpowiedziała poprawnie", "The database did not answer as it should"))


def apply_migrations(config: DatabaseConfig, migration_dir: Path) -> list[str]:
    """Bring the schema up to the newest file in ``migration_dir``; an interrupted run goes on where it stopped."""
    migrations: list[tuple[int, Path]] = []
    for path in migration_dir.glob("*.sql"):
        match = _MIGRATION_NAME.fullmatch(path.name)
        if match:
            migrations.append((int(match.group(1)), path))
    migrations.sort(key=lambda row: row[0])
    if not migrations:
        raise MigrationError(Sentence(f"Brak migracji w {migration_dir}", f"There are no migrations in {migration_dir}"))

    applied_now: list[str] = []
    lock = lock_name(config, "schema")
    with _connect(config) as connection, connection.cursor() as cursor:
        cursor.execute("SET SESSION lock_wait_timeout = %s", (_BUSY_TABLE_SECONDS,))
        cursor.execute("SELECT GET_LOCK(%s, %s)", (lock, _OTHER_RUN_SECONDS))
        if cursor.fetchone() != (1,):
            raise MigrationError(Sentence(
                "Inna aktualizacja bazy jeszcze trwa. Poczekaj, aż się skończy, i spróbuj ponownie.",
                "Another update of the database is still running. Wait until it ends and try again.",
            ))
        try:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version BIGINT UNSIGNED NOT NULL PRIMARY KEY,
                    filename VARCHAR(255) NOT NULL,
                    checksum CHAR(64) NOT NULL,
                    applied_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migration_steps (
                    version BIGINT UNSIGNED NOT NULL,
                    step INT UNSIGNED NOT NULL,
                    checksum CHAR(64) NOT NULL,
                    finished_at TIMESTAMP(6) NULL DEFAULT NULL,
                    PRIMARY KEY (version, step)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )
            cursor.execute("SELECT version, checksum FROM schema_migrations")
            applied = {int(version): str(checksum) for version, checksum in cursor.fetchall()}
            newest = migrations[-1][0]
            if applied and max(applied) > newest:
                raise MigrationError(Sentence(
                    f"Baza jest w wersji {max(applied)}, a ten pakiet zna tylko wersje do {newest}. Pakiet jest starszy"
                    " niż zainstalowany program. Użyj nowszego albo najpierw przywróć kopię bazy sprzed aktualizacji.",
                    f"The database is at version {max(applied)}, and this package knows only versions up to {newest}. The package is older"
                    " than the installed program. Use a newer one, or first restore the copy of the database from before the update.",
                ))

            for version, path in migrations:
                source = path.read_text(encoding="utf-8")
                if version in applied:
                    if applied[version] != _checksum(source):
                        raise MigrationError(Sentence(
                            f"Zmieniono zastosowaną migrację {path.name}", f"The migration {path.name} was changed after it had been applied"
                        ))
                    continue
                _apply_migration(connection, version, path.name, source)
                applied_now.append(path.name)
        finally:
            with suppress(pymysql.MySQLError):
                cursor.execute("SELECT RELEASE_LOCK(%s)", (lock,))
    return applied_now


def _checksum(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _apply_migration(connection, version: int, name: str, source: str) -> None:
    statements = [part.strip() for part in source.split(_SPLIT_MARKER) if part.strip()]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT step, checksum, finished_at IS NOT NULL FROM schema_migration_steps WHERE version = %s", (version,)
        )
        recorded = {int(step): (str(checksum), bool(finished)) for step, checksum, finished in cursor.fetchall()}
        for step, (checksum, finished) in sorted(recorded.items()):
            if finished and (step > len(statements) or _checksum(statements[step - 1]) != checksum):
                raise MigrationError(Sentence(
                    f"Zmieniono polecenie {step} migracji {name}, które baza już wykonała",
                    f"Statement {step} of the migration {name} was changed after the database had run it",
                ))
        for step, statement in enumerate(statements, start=1):
            checksum, finished = recorded.get(step, ("", False))
            if finished:
                continue
            word = _LEADING_COMMENTS.sub("", statement, count=1).split(None, 1)[0].upper()
            try:
                if word in _ROW_STATEMENTS:
                    _change_rows(connection, version, step, statement)
                else:
                    _change_schema(connection, version, step, statement, resumed=checksum == _checksum(statement))
            except pymysql.MySQLError as exc:
                failure = _failure_text(exc)
                raise MigrationError(Sentence(
                    f"Migracja {name}, polecenie {step} z {len(statements)}: {failure}",
                    f"Migration {name}, statement {step} of {len(statements)}: {failure.english}",
                )) from exc
        connection.begin()
        cursor.execute(
            "INSERT INTO schema_migrations (version, filename, checksum) VALUES (%s, %s, %s)",
            (version, name, _checksum(source)),
        )
        cursor.execute("DELETE FROM schema_migration_steps WHERE version = %s", (version,))
        connection.commit()


def _change_rows(connection, version: int, step: int, statement: str) -> None:
    """Rows change in one transaction with the record of it, so a repeated run never changes them twice."""
    connection.begin()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "REPLACE INTO schema_migration_steps (version, step, checksum, finished_at)"
                " VALUES (%s, %s, %s, CURRENT_TIMESTAMP(6))",
                (version, step, _checksum(statement)),
            )
            cursor.execute(statement)
        connection.commit()
    except BaseException:
        with suppress(pymysql.MySQLError):
            connection.rollback()
        raise


def _change_schema(connection, version: int, step: int, statement: str, *, resumed: bool) -> None:
    """A change of structure cannot be rolled back, so its record is written before it and closed after it."""
    with connection.cursor() as cursor:
        if not resumed:
            cursor.execute(
                "REPLACE INTO schema_migration_steps (version, step, checksum) VALUES (%s, %s, %s)",
                (version, step, _checksum(statement)),
            )
        try:
            cursor.execute(statement)
        except pymysql.MySQLError as exc:
            if not resumed:
                with suppress(pymysql.MySQLError):
                    cursor.execute(
                        "DELETE FROM schema_migration_steps WHERE version = %s AND step = %s", (version, step)
                    )
                raise
            if not _already_done(exc, statement):
                raise
        cursor.execute(
            "UPDATE schema_migration_steps SET finished_at = CURRENT_TIMESTAMP(6) WHERE version = %s AND step = %s",
            (version, step),
        )


def _already_done(error: pymysql.MySQLError, statement: str) -> bool:
    code, text = _error_parts(error)
    return (
        code in _ALREADY_DONE
        or (code == 1005 and "errno: 121" in text)
        or (code == 1054 and "RENAME COLUMN" in statement)
    )


def _failure_text(error: pymysql.MySQLError) -> Sentence:
    code, text = _error_parts(error)
    if code == 1205:
        return Sentence(
            "tabela jest zajęta przez inny program, na przykład skan albo kopię bazy."
            " Poczekaj, aż skończy, i uruchom aktualizację jeszcze raz.",
            "the table is in use by another program, for example a scan or a copy of the database."
            " Wait until it ends and run the update again.",
        )
    if code == 0 or 2000 <= code < 3000:
        return Sentence(
            "połączenie z bazą zostało przerwane. Uruchom aktualizację jeszcze raz, zacznie od tego polecenia.",
            "the connection to the database was lost. Run the update again, and it starts from this statement.",
        )
    return Sentence(f"{text} (błąd {code})", f"{text} (error {code})")


def _error_parts(error: pymysql.MySQLError) -> tuple[int, str]:
    code = error.args[0] if error.args and isinstance(error.args[0], int) else 0
    return code, str(error.args[1]) if len(error.args) > 1 else str(error)
