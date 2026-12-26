"""Accounts from the command line — above all the first one."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pymysql

from .config import DatabaseConfig
from .database import _connect
from .texts import Sentence

# Mirrors of AccountGateway::USERNAME_PATTERN and ::MINIMUM_PASSWORD_LENGTH — one
# policy for every way an account comes to be (tests/test_accounts.py compares).
USERNAME_PATTERN = re.compile(r"[A-Za-z0-9._-]{3,32}")
USERNAME_RULE = Sentence(
    "Nazwa użytkownika może mieć 3-32 znaki: litery, cyfry, kropka, podkreślenie lub myślnik.",
    "A username may have 3-32 characters: letters, digits, a dot, an underscore or a hyphen.",
)
MINIMUM_PASSWORD_LENGTH = 12
MAXIMUM_PASSWORD_BYTES = 4096
ROLES = ("super_admin", "admin", "user")
TAKEN = Sentence("Konto o tej nazwie albo z tym adresem e-mail już istnieje.", "An account with this name or e-mail address already exists.")

# Hashes, verifies its own result and prints nothing else; warnings go to stderr.
_PHP_HASH = (
    "$p = stream_get_contents(STDIN);"
    " $h = password_hash($p, PASSWORD_DEFAULT);"
    " if (!is_string($h) || !password_verify($p, $h)) { exit(3); }"
    " echo $h;"
)
_HASH_SHAPE = re.compile(r"\$(?:2y\$\d{2}\$[./A-Za-z0-9]{53}|argon2id?\$v=\d+\$m=\d+,t=\d+,p=\d+\$\S+)")


class AccountError(ValueError):
    """A refusal worth reading as it is: the operator typed something we will not store."""


def validate_username(username: str) -> str:
    if USERNAME_PATTERN.fullmatch(username) is None:
        raise AccountError(USERNAME_RULE)
    return username


def validate_email(email: str | None) -> str | None:
    """Optional, but when given it has to look like an address and be storable."""
    if email is None:
        return None
    email = email.strip()
    if not email:
        return None
    local, separator, domain = email.rpartition("@")
    if not separator or not local or "." not in domain or len(email) > 254 or any(ch.isspace() for ch in email):
        raise AccountError(Sentence("Nieprawidłowy adres e-mail.", "Invalid e-mail address."))
    return email


def validate_password(password: str) -> str:
    if "\0" in password:
        raise AccountError(Sentence("Hasło zawiera znak, którego nie można użyć.", "The password contains a character that cannot be used."))
    if len(password) < MINIMUM_PASSWORD_LENGTH:
        raise AccountError(Sentence(
            f"Hasło musi mieć co najmniej {MINIMUM_PASSWORD_LENGTH} znaków.", f"The password must be at least {MINIMUM_PASSWORD_LENGTH} characters long."
        ))
    if len(password.encode("utf-8")) > MAXIMUM_PASSWORD_BYTES:
        raise AccountError(Sentence("Hasło jest za długie.", "The password is too long."))
    return password


def resolve_php(explicit: str | None) -> str:
    """The PHP executable: the one named, or the first on PATH."""
    if explicit:
        candidate = Path(explicit)
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(explicit)
        if found:
            return found
        raise AccountError(Sentence(f"Nie znaleziono PHP: {explicit}", f"PHP was not found: {explicit}"))
    found = shutil.which("php")
    if found is None:
        raise AccountError(Sentence(
            "Nie znaleziono PHP w PATH — hasło liczy password_hash() mostu. Wskaż je przez --php.",
            "PHP was not found in PATH, and it makes the hash of the password. Name it with --php.",
        ))
    return found


def php_password_hash(password: str, php: str) -> str:
    """The hash the bridge's ``password_verify()`` accepts, made by PHP itself."""
    try:
        result = subprocess.run(
            [php, "-d", "display_errors=stderr", "-r", _PHP_HASH],
            input=password.encode("utf-8"),
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AccountError(Sentence(f"Nie udało się uruchomić PHP ({php}): {exc}", f"PHP could not be started ({php}): {exc}")) from exc
    lines = result.stdout.decode("ascii", errors="replace").strip().splitlines()
    hashed = lines[-1].strip() if lines else ""
    if result.returncode != 0 or _HASH_SHAPE.fullmatch(hashed) is None:
        detail = result.stderr.decode("utf-8", errors="replace").strip()[-400:]
        raise AccountError(Sentence(
            f"PHP nie wydało skrótu hasła (kod {result.returncode}). {detail}".strip(),
            f"PHP did not give the hash of the password (code {result.returncode}). {detail}".strip(),
        ))
    return hashed


def create_account(
    database: DatabaseConfig,
    *,
    username: str,
    email: str | None,
    password_hash: str,
    role: str,
) -> int:
    """Insert one active, confirmed account into the system user group."""
    validate_username(username)
    if role not in ROLES:
        raise AccountError(Sentence("Nieznana rola.", "Unknown role."))
    try:
        with _connect(database) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT COUNT(*) FROM information_schema.tables"
                    " WHERE table_schema = DATABASE() AND table_name IN ('users', 'permission_groups', 'audit_log')"
                )
                if int(cursor.fetchone()[0]) != 3:
                    raise AccountError(Sentence(
                        "Baza nie ma jeszcze tabel kont — najpierw media-server migrate.",
                        "The database has no tables for accounts yet. Run media-server migrate first.",
                    ))
                cursor.execute(
                    "SELECT 1 FROM users WHERE username = %s OR (%s IS NOT NULL AND email = %s) LIMIT 1",
                    (username, email, email),
                )
                if cursor.fetchone() is not None:
                    raise AccountError(TAKEN)
                cursor.execute("SELECT id FROM permission_groups WHERE slug = 'user' AND is_system = 1 LIMIT 1")
                group = cursor.fetchone()
                group_id = int(group[0]) if group is not None else None
                connection.begin()
                try:
                    cursor.execute(
                        "INSERT INTO users (username, email, password_hash, role, is_guest, is_active,"
                        " permission_group_id, email_verified_at)"
                        " VALUES (%s, %s, %s, %s, 0, 1, %s, CURRENT_TIMESTAMP(6))",
                        (username, email, password_hash, role, group_id),
                    )
                    user_id = int(cursor.lastrowid)
                    _audit(cursor, "user.create", user_id, {"username": username, "role": role, "permission_group_id": group_id})
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
    except pymysql.err.IntegrityError as exc:
        raise AccountError(TAKEN) from exc
    except pymysql.MySQLError as exc:
        raise AccountError(Sentence(f"Nie udało się zapisać konta: {exc}", f"The account could not be saved: {exc}")) from exc
    return user_id


def change_password(database: DatabaseConfig, *, username: str, password_hash: str) -> int:
    """Set a new password the way the panel does it for somebody else's account: links already mailed stop working and
    every open session ends."""
    validate_username(username)
    try:
        with _connect(database) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT id FROM users WHERE username = %s", (username,))
            row = cursor.fetchone()
            if row is None:
                raise AccountError(Sentence(f"Nie ma konta „{username}”.", f'There is no account "{username}".'))
            user_id = int(row[0])
            connection.begin()
            try:
                cursor.execute("UPDATE users SET password_hash = %s WHERE id = %s", (password_hash, user_id))
                cursor.execute(
                    "UPDATE user_activation_tokens SET consumed_at = CURRENT_TIMESTAMP(6) WHERE user_id = %s AND consumed_at IS NULL",
                    (user_id,),
                )
                cursor.execute(
                    "UPDATE user_sessions SET revoked_at = CURRENT_TIMESTAMP(6) WHERE user_id = %s AND revoked_at IS NULL", (user_id,)
                )
                _audit(cursor, "user.update", user_id, {"username": username, "password_changed": True})
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
    except pymysql.MySQLError as exc:
        raise AccountError(Sentence(f"Nie udało się zmienić hasła: {exc}", f"The password could not be changed: {exc}")) from exc
    return user_id


def _audit(cursor: Any, action: str, user_id: int, details: dict[str, object]) -> None:
    """The same trail the panel leaves, with nobody as the actor: nobody was signed in."""
    cursor.execute(
        "INSERT INTO audit_log (actor_user_id, action, target_type, target_id, details_json) VALUES (NULL, %s, 'user', %s, %s)",
        (action, str(user_id), json.dumps({**details, "via": "cli"}, ensure_ascii=False)),
    )
