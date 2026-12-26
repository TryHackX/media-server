"""Traces of people that nobody needs any more: who tried to sign in, and links that closed long ago."""
from __future__ import annotations

from .config import DatabaseConfig
from .database import _connect

KEPT_DAYS = 30
CLOSED_LINKS_KEPT_DAYS = 90


def forget_old_traces(database: DatabaseConfig) -> dict[str, int]:
    report: dict[str, int] = {}
    with _connect(database) as connection, connection.cursor() as cursor:
        for table, since, days in (
            ("auth_attempts", "created_at", KEPT_DAYS),
            ("user_activation_tokens", "expires_at", KEPT_DAYS),
            ("device_logins", "expires_at", 1),
            ("guest_links", "LEAST(COALESCE(revoked_at, expires_at), expires_at)", CLOSED_LINKS_KEPT_DAYS),
        ):
            cursor.execute(f"DELETE FROM {table} WHERE {since} < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL {days} DAY)")
            report[table] = int(cursor.rowcount)
    return report
