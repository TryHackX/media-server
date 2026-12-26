"""Traces of people that nobody needs any more: who tried to sign in, links that closed long ago, accounts nobody ever opened."""
from __future__ import annotations

from .config import DatabaseConfig
from .database import _connect

KEPT_DAYS = 30
CLOSED_LINKS_KEPT_DAYS = 90
# app_settings, set in the panel: after how many days an account whose address was never confirmed goes; 0 keeps them.
_UNCONFIRMED_SETTING = "unconfirmed_account_days"
UNCONFIRMED_KEPT_DAYS = 14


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
        cursor.execute("SELECT setting_value FROM app_settings WHERE setting_key = %s", (_UNCONFIRMED_SETTING,))
        row = cursor.fetchone()
        days = int(row[0]) if row and str(row[0]).isdigit() else UNCONFIRMED_KEPT_DAYS
        report["unconfirmed_accounts"] = 0
        if days > 0:
            cursor.execute(
                "DELETE FROM users WHERE email IS NOT NULL AND email_verified_at IS NULL AND is_active = 0 AND disabled_at IS NULL "
                "AND last_login_at IS NULL AND created_at < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL %s DAY)",
                (days,),
            )
            report["unconfirmed_accounts"] = int(cursor.rowcount)
    return report
