"""The SQL of the database and its two accounts, and the configuration migrations run with."""
from __future__ import annotations

import re
import secrets
import tomllib
from collections.abc import Callable
from typing import Any

from .. import tomledit
from ..answers import SYSTEM_ACCOUNTS
from ..texts import say
from .layout import MARKER_LINE


def migrate_user(user: str) -> str:
    """The account that may change the schema. The application's own account never can."""
    return f"{user}_ddl"


_SQL_NAME = re.compile(r"[A-Za-z0-9_]{1,64}")


def _sql_text(value: str) -> str:
    if any(ord(ch) < 0x20 for ch in value):
        raise ValueError(say("Hasło bazy zawiera znak sterujący"))
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def _sql_names(*names: str) -> None:
    for name in names:
        if _SQL_NAME.fullmatch(name) is None:
            raise ValueError(say("Nazwy „{name}” nie da się użyć w bazie (litery, cyfry i podkreślenie)", name=name))


ORIGINS = ("localhost", "127.0.0.1")
_DATA_RIGHTS, _SCHEMA_RIGHTS = "SELECT, INSERT, UPDATE, DELETE", "ALL PRIVILEGES"


def grant_name(name: str, *, literal: bool = False) -> str:
    """The database's name as a GRANT has to spell it: ``_`` alone stands for any character.

    With ``partial_revokes`` (``literal``) MySQL reads names letter by letter.
    """
    return name if literal else name.replace("_", r"\_")


def database_sql(*, name: str, user: str, password: str, ddl_user: str, ddl_password: str, literal: bool = False) -> str:
    """Create the one database and its two accounts; safe to run again.

    The application's account holds data rights only; the tables are changed by a second one, whose password only root reads.
    Each exists for ``localhost`` and for ``127.0.0.1``: which one matches depends on whether the server resolves names.
    """
    _sql_names(name, user, ddl_user)
    if not password or not ddl_password:
        raise ValueError(say("Konto bazy bez hasła nie zostanie utworzone"))
    lines = [f"CREATE DATABASE IF NOT EXISTS `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"]
    for account, secret, rights in ((user, password, _DATA_RIGHTS), (ddl_user, ddl_password, _SCHEMA_RIGHTS)):
        if account in SYSTEM_ACCOUNTS:
            continue
        for origin in ORIGINS:
            lines += [
                f"CREATE USER IF NOT EXISTS '{account}'@'{origin}' IDENTIFIED BY {_sql_text(secret)};",
                f"ALTER USER '{account}'@'{origin}' IDENTIFIED BY {_sql_text(secret)};",
                f"GRANT {rights} ON `{grant_name(name, literal=literal)}`.* TO '{account}'@'{origin}';",
            ]
    lines.append("FLUSH PRIVILEGES;")
    return "\n".join(lines) + "\n"


def rights_sql(*, name: str, user: str, ddl_user: str, back: bool = False) -> str:
    """The rights an older installer wrote under the plain name, moved to the exact one (``back``: returned)."""
    _sql_names(name, user, ddl_user)
    old, new = (grant_name(name), name) if back else (name, grant_name(name))
    pairs = [(rights, account, origin) for account, rights in ((user, _DATA_RIGHTS), (ddl_user, _SCHEMA_RIGHTS)) for origin in ORIGINS]
    lines = [f"GRANT {rights} ON `{new}`.* TO '{account}'@'{origin}';" for rights, account, origin in pairs]
    lines += [f"REVOKE {rights} ON `{old}`.* FROM '{account}'@'{origin}';" for rights, account, origin in pairs]
    return "\n".join(lines) + "\n"


def drop_sql(*, name: str, user: str, ddl_user: str, keep_user: bool = False) -> str:
    """``keep_user``: the data account was there before the installation, so it stays."""
    _sql_names(name, user, ddl_user)
    lines = [f"DROP DATABASE IF EXISTS `{name}`;"]
    for account in (*(() if keep_user or user in SYSTEM_ACCOUNTS else (user,)), ddl_user):
        for origin in ORIGINS:
            lines.append(f"DROP USER IF EXISTS '{account}'@'{origin}';")
    lines.append("FLUSH PRIVILEGES;")
    return "\n".join(lines) + "\n"


def database_of(config_text: str, what: str) -> dict[str, Any]:
    try:
        data = tomllib.loads(config_text)
    except tomllib.TOMLDecodeError as exc:
        raise tomledit.TomlEditError(say("{what} nie jest poprawnym TOML: {exc}", what=what, exc=exc)) from exc
    database = data.get("database")
    if not isinstance(database, dict):
        raise tomledit.TomlEditError(say("{what} nie ma sekcji [database]", what=what))
    return database


MIGRATE_NOTE = (
    MARKER_LINE,
    "# Kopia config.local.toml z kontem uprawnionym do zmiany struktury bazy (DDL).",
    "# Czyta ją wyłącznie root przy migracjach (scripts/release-debian.sh --migrate-config).",
    "# Instalator odtwarza ten plik przy każdej zmianie konfiguracji — nie edytuj go ręcznie.",
)


def migrate_config_text(
    config_text: str, *, previous_text: str | None, new_password: Callable[[], str]
) -> tuple[str, bool]:
    """The configuration migrations run with, and whether its password is new: then the account must be given it."""
    database = database_of(config_text, say("Konfiguracja"))
    user = migrate_user(str(database.get("user", "media_server")))
    password = ""
    if previous_text is not None:
        try:
            previous = database_of(previous_text, say("Konfiguracja migracji"))
        except tomledit.TomlEditError:
            previous = {}
        if previous.get("user") == user and isinstance(previous.get("password"), str):
            password = previous["password"]
    fresh = not password
    if fresh:
        password = new_password()
    # The same key, folders and port: `set_values` refuses an edit that would change anything more.
    edited = tomledit.set_values(config_text, "database", {"user": user, "password": password})
    return "\n".join(MIGRATE_NOTE) + "\n" + edited, fresh


def new_password() -> str:
    """43 characters of ``[A-Za-z0-9_-]``: nothing a shell, SQL or TOML would need escaped."""
    return secrets.token_urlsafe(32)
