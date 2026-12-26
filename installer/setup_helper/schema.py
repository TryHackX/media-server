"""Which migrations of an installation its database has not had yet. Reads only.

Unlike the rest of the helper this needs PyMySQL, so it runs in the installation's own environment.
"""
from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

_MIGRATION = re.compile(r"^(\d+)_.*\.sql$")
_NO_SUCH_TABLE = 1146


class SchemaError(ValueError):
    pass


def _applied(database: dict[str, Any]) -> set[int]:
    try:
        import pymysql
    except ImportError as exc:
        raise SchemaError(str(exc)) from exc
    try:
        connection = pymysql.connect(
            host=str(database.get("host", "127.0.0.1")),
            port=int(database.get("port", 3306)),
            user=str(database.get("user", "media_server")),
            password=str(database.get("password", "")).encode("utf-8"),
            database=str(database.get("name", "media_server")),
            charset="utf8mb4", connect_timeout=5, read_timeout=15, write_timeout=15,
        )
        with connection, connection.cursor() as cursor:
            cursor.execute("SELECT version FROM schema_migrations")
            return {int(version) for (version,) in cursor.fetchall()}
    except pymysql.MySQLError as exc:
        if exc.args and exc.args[0] == _NO_SUCH_TABLE:
            return set()
        raise SchemaError(str(exc.args[-1] if exc.args else exc)) from exc


def schema_state(config: Path, migrations: Path) -> dict[str, Any]:
    database = tomllib.loads(config.read_text(encoding="utf-8-sig")).get("database", {})
    files = {int(match.group(1)): path.name for path in migrations.glob("*.sql") if (match := _MIGRATION.match(path.name))}
    applied = _applied(database)
    return {
        "pending": [files[version] for version in sorted(files) if version not in applied],
        "applied": max(applied, default=0),
        "files": max(files, default=0),
    }
