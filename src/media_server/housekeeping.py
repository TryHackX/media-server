"""Traces of people that nobody needs any more: who tried to sign in, and links mailed long ago."""
from __future__ import annotations

from .config import DatabaseConfig
from .database import _connect

KEPT_DAYS = 30


def forget_old_traces(database: DatabaseConfig) -> dict[str, int]:
    report: dict[str, int] = {}
    with _connect(database) as connection, connection.cursor() as cursor:
        for table, column in (("auth_attempts", "created_at"), ("user_activation_tokens", "expires_at")):
            cursor.execute(f"DELETE FROM {table} WHERE {column} < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL {KEPT_DAYS} DAY)")
            report[table] = int(cursor.rowcount)
    return report
