"""Filling in genre and year from Filmweb, one work at a time."""

from __future__ import annotations

import contextlib
import json
import logging
import time
from pathlib import Path
from typing import Any

import pymysql

from .config import AppConfig, DatabaseConfig
from .database import connect_rows as _connect
from .database import lock_name
from .filmweb import (
    Candidate,
    FilmwebClient,
    FilmwebError,
    FilmwebUnavailable,
    Match,
    best_match,
    candidates_from_stored,
)
from .naming import SearchSubject, release_year_from_path
from .told import ToldError

LOGGER = logging.getLogger("media_server.title_worker")

__all__ = [
    "RECHECK_DAYS",
    "RETRY_AFTER_SECONDS",
    "TitleWorkerError",
    "clear_episode_years",
    "enqueue_only",
    "enqueue_title_lookups",
    "prune_orphaned_lookups",
    "run_title_lookups",
    "run_title_worker",
    "reopen_stale_lookups",
]



class TitleWorkerError(ToldError):
    pass


# How long an answer from Filmweb is trusted before it is asked again.
RECHECK_DAYS = 90
RECHECK_MATCHED_DAYS = 365
RECHECKED_A_RUN = 20

# How long a row that failed waits before it is asked again, by how many times in a row it has failed: an hour, six
# hours, a day, three days, a week, then a month for as long as it keeps failing.
RETRY_AFTER_SECONDS: tuple[int, ...] = (3600, 6 * 3600, 24 * 3600, 3 * 24 * 3600, 7 * 24 * 3600, 30 * 24 * 3600)

# Failures in a row, from Filmweb not answering at all, after which a run stops.
# The works after them have done nothing wrong and stay pending, unpunished.
_UNAVAILABLE_STREAK = 3

# What the client and the server call a connection that is gone, or a server that is going.
_CONNECTION_LOST = frozenset({1053, 1927, 2003, 2006, 2013, 2014})


def _connection_gone(error: Exception) -> bool:
    """Whether no later row would fare better. A deadlock or a wait too long, which PyMySQL files under the same name, is one row's bad luck."""
    return isinstance(error, pymysql.err.InterfaceError) or (
        isinstance(error, pymysql.err.OperationalError) and bool(error.args) and error.args[0] in _CONNECTION_LOST)


def retry_delay(attempts: int) -> int:
    """Seconds before a row that has now failed ``attempts`` times in a row is asked again."""
    return RETRY_AFTER_SECONDS[min(max(attempts, 1), len(RETRY_AFTER_SECONDS)) - 1]


def reopen_stale_lookups(connection: Any, *, root_id: int, days: int = RECHECK_DAYS) -> int:
    """Put answers older than `days` back in the queue, and say how many."""
    reopened = 0
    with connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE media_title_lookups
            SET status = 'pending'
            WHERE root_id = %s
              AND status = 'failed'
              AND source <> 'manual'
              AND retry_at IS NOT NULL
              AND retry_at <= CURRENT_TIMESTAMP(6)
            """,
            (root_id,),
        )
        reopened += int(cursor.rowcount)
        if days < 1:
            return reopened
        cursor.execute(
            """
            UPDATE media_title_lookups
            SET status = 'pending'
            WHERE root_id = %s
              AND status IN ('matched', 'none', 'failed')
              AND source <> 'manual'
              AND checked_at < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL IF(status = 'matched', %s, %s) DAY)
            ORDER BY checked_at, id
            LIMIT %s
            """,
            (root_id, max(days, RECHECK_MATCHED_DAYS), days, RECHECKED_A_RUN),
        )
        reopened += int(cursor.rowcount)
    return reopened


def enqueue_title_lookups(connection: Any, *, root_id: int) -> int:
    """Open a lookup row for every work in this root that has none yet."""
    from .naming import bare_episode_folders, search_subject_from_path

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT mi.title_subject_hash AS subject_hash,
                   MIN(mi.relative_path) AS sample_path,
                   COUNT(*) AS item_count,
                   MAX(EXISTS (SELECT 1 FROM media_item_genres AS mig WHERE mig.media_item_id = mi.id AND mig.source = 'manual')) AS decided
            FROM media_items AS mi
            LEFT JOIN media_title_lookups AS mtl
              ON mtl.root_id = mi.root_id AND mtl.subject_hash = mi.title_subject_hash
            WHERE mi.root_id = %s
              AND mi.media_kind = 'video'
              AND mi.deleted_at IS NULL
              AND mi.title_subject_hash IS NOT NULL
              AND mtl.id IS NULL
            GROUP BY mi.title_subject_hash
            """,
            (root_id,),
        )
        rows = cursor.fetchall()
        numbered: frozenset[str] = frozenset()
        if rows:
            cursor.execute(
                "SELECT relative_path FROM media_items WHERE root_id = %s AND media_kind = 'video' AND deleted_at IS NULL",
                (root_id,),
            )
            numbered = bare_episode_folders(str(row["relative_path"]) for row in cursor.fetchall())

        pending = []
        for row in rows:
            subject = search_subject_from_path(str(row["sample_path"]), numbered_folders=numbered)
            if subject is None:
                continue
            pending.append(
                (
                    root_id,
                    bytes(row["subject_hash"]),
                    subject.group_key[:512],
                    int(subject.is_episode),
                    subject.title[:512],
                    subject.year,
                    int(row["item_count"]),
                    *(("matched", "manual") if row["decided"] else ("pending", "filmweb")),
                )
            )
        if not pending:
            return 0
        return cursor.executemany(
            """
            INSERT IGNORE INTO media_title_lookups
              (root_id, subject_hash, subject_key, is_episode, query_title, query_year, item_count, status, source)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            pending,
        )


def share_decisions(connection: Any, *, root_id: int) -> int:
    """Give what a work was decided to be to its files that came later; how many files."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT mi.id, mi.title_subject_hash AS subject_hash, mi.release_year, mtl.is_episode,
                   EXISTS (SELECT 1 FROM media_item_genres AS own WHERE own.media_item_id = mi.id) AS has_genres
            FROM media_items AS mi
            INNER JOIN media_title_lookups AS mtl
              ON mtl.root_id = mi.root_id AND mtl.subject_hash = mi.title_subject_hash AND mtl.status = 'matched'
            WHERE mi.root_id = %s AND mi.media_kind = 'video'
            ORDER BY mi.deleted_at IS NOT NULL, mi.id
            """,
            (root_id,),
        )
        known: dict[bytes, dict[str, Any]] = {}
        bare = []
        for row in cursor.fetchall():
            if row["has_genres"]:
                known.setdefault(bytes(row["subject_hash"]), row)
            else:
                bare.append(row)
        given = 0
        for row in bare:
            model = known.get(bytes(row["subject_hash"]))
            if model is None:
                continue
            given += 1
            cursor.execute(
                "INSERT IGNORE INTO media_item_genres (media_item_id, genre_id, source)"
                " SELECT %s, genre_id, source FROM media_item_genres WHERE media_item_id = %s",
                (row["id"], model["id"]),
            )
            if row["release_year"] is None and model["release_year"] is not None and not row["is_episode"]:
                cursor.execute(
                    "UPDATE media_items AS mi INNER JOIN media_items AS model ON model.id = %s"
                    " SET mi.release_year = model.release_year, mi.release_year_source = model.release_year_source WHERE mi.id = %s",
                    (model["id"], row["id"]),
                )
    return given


def prune_orphaned_lookups(connection: Any, *, root_id: int) -> int:
    """Drop the unanswered rows of works that no longer have a single file; how many."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            DELETE mtl FROM media_title_lookups AS mtl
            LEFT JOIN media_items AS mi
              ON mi.root_id = mtl.root_id
             AND mi.title_subject_hash = mtl.subject_hash
             AND mi.media_kind = 'video'
             AND mi.deleted_at IS NULL
            WHERE mtl.root_id = %s
              AND mi.id IS NULL
              AND mtl.status IN ('pending', 'review', 'none', 'failed')
              AND mtl.source <> 'manual'
              AND mtl.decided_at IS NULL
            """,
            (root_id,),
        )
        return int(cursor.rowcount)


def clear_episode_years(database: DatabaseConfig, *, apply: bool) -> dict[str, Any]:
    """Take back the years that series used to give to their episodes."""
    with _connect(database) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT mi.id, mi.relative_path
                FROM media_items AS mi
                INNER JOIN media_title_lookups AS mtl ON mtl.root_id = mi.root_id AND mtl.subject_hash = mi.title_subject_hash
                WHERE mtl.is_episode = 1 AND mi.release_year_source = 'filmweb'
                """
            )
            years = [(release_year_from_path(str(row["relative_path"])), int(row["id"])) for row in cursor.fetchall()]
            if apply and years:
                connection.begin()
                cursor.executemany(
                    "UPDATE media_items SET release_year = %s, release_year_source = %s WHERE id = %s",
                    [(year, None if year is None else "filename", item) for year, item in years],
                )
                connection.commit()
    return {"applied": apply, "episodes": len(years), "with_a_year_of_their_own": sum(1 for year, _item in years if year is not None)}


def _pending_lookups(connection: Any, limit: int, root_id: int | None = None) -> list[dict[str, Any]]:
    """The next works waiting to be looked up — in ``root_id`` when one is given, those nobody has asked about yet
    before those asked about again."""
    where = "status = 'pending'" + ("" if root_id is None else " AND root_id = %s")
    params: tuple[Any, ...] = (limit,) if root_id is None else (root_id, limit)
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            SELECT id, root_id, subject_hash, subject_key, is_episode, query_title, query_year, attempts
            FROM media_title_lookups
            WHERE {where}
            ORDER BY checked_at IS NOT NULL, id
            LIMIT %s
            """,
            params,
        )
        return list(cursor.fetchall())


def _longest_duration(connection: Any, root_id: int, subject_hash: bytes) -> int | None:
    """How long the main file of this work runs, in milliseconds."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT MAX(duration_ms) AS duration_ms
            FROM media_items
            WHERE root_id = %s AND title_subject_hash = %s AND media_kind = 'video' AND deleted_at IS NULL
            """,
            (root_id, subject_hash),
        )
        row = cursor.fetchone()
    return int(row["duration_ms"]) if row and row["duration_ms"] else None


def _genre_ids_for(connection: Any, filmweb_ids: tuple[int, ...]) -> list[int]:
    """Filmweb's genre numbers translated into this catalogue's dictionary."""
    if not filmweb_ids:
        return []
    placeholders = ", ".join(["%s"] * len(filmweb_ids))
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT id FROM media_genres WHERE filmweb_id IN ({placeholders})",
            filmweb_ids,
        )
        return [int(row["id"]) for row in cursor.fetchall()]


def apply_match(
    connection: Any,
    *,
    root_id: int,
    subject_hash: bytes,
    candidate: Candidate,
    is_episode: bool,
    source: str = "filmweb",
) -> int:
    """Write one accepted match onto every file of the work, and say how many."""
    genre_ids = _genre_ids_for(connection, candidate.genre_ids)
    connection.begin()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id FROM media_items
                WHERE root_id = %s AND title_subject_hash = %s AND media_kind = 'video' AND deleted_at IS NULL
                """,
                (root_id, subject_hash),
            )
            item_ids = [int(row["id"]) for row in cursor.fetchall()]
            if not item_ids:
                connection.commit()
                return 0
            placeholders = ", ".join(["%s"] * len(item_ids))

            if candidate.year and not is_episode:
                cursor.execute(
                    f"""
                    UPDATE media_items
                    SET release_year = %s, release_year_source = %s
                    WHERE id IN ({placeholders})
                      AND (release_year_source IS NULL OR release_year_source IN ('filename', %s))
                    """,
                    (candidate.year, source, *item_ids, source),
                )

            cursor.execute(
                f"DELETE FROM media_item_genres WHERE source = %s AND media_item_id IN ({placeholders})",
                (source, *item_ids),
            )
            if genre_ids:
                cursor.executemany(
                    """
                    INSERT IGNORE INTO media_item_genres (media_item_id, genre_id, source)
                    VALUES (%s, %s, %s)
                    """,
                    [(item_id, genre_id, source) for item_id in item_ids for genre_id in genre_ids],
                )
        connection.commit()
        return len(item_ids)
    except BaseException:
        connection.rollback()
        raise


def _record(connection: Any, lookup_id: int, status: str, match: Match | None, error: str | None = None) -> None:
    """Write an outcome that is not a failure; it also clears the row's failure streak."""
    candidate = match.candidate if match else None
    offered: list[dict[str, Any]] = []
    if match is not None and not match.accepted:
        # Only an unsettled row carries alternatives, and the best guess is the first of them: the panel offers a list
        # to choose from, and the one the matcher liked most has no special standing until somebody agrees.
        if candidate is not None:
            offered.append({**candidate.as_dict(), "confidence": match.confidence})
        offered.extend({**other.as_dict(), "confidence": value} for other, value in match.alternatives)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE media_title_lookups
            SET status = %s,
                external_id = %s,
                external_url = %s,
                matched_title = %s,
                matched_year = %s,
                confidence = %s,
                reasons_json = %s,
                candidates_json = %s,
                last_error = %s,
                attempts = 0,
                retry_at = NULL,
                checked_at = CURRENT_TIMESTAMP(6)
            WHERE id = %s
            """,
            (
                status,
                str(candidate.filmweb_id) if candidate else None,
                candidate.url if candidate else None,
                candidate.title[:512] if candidate else None,
                candidate.year if candidate else None,
                match.confidence if match else 0,
                json.dumps(match.reasons, ensure_ascii=False) if match else None,
                json.dumps(offered, ensure_ascii=False) if offered else None,
                error[:4000] if error else None,
                lookup_id,
            ),
        )


def _record_failure(connection: Any, lookup: dict[str, Any], error: str) -> int:
    """Mark one row failed and set when it may be tried again; the delay chosen, in seconds."""
    attempts = int(lookup.get("attempts") or 0) + 1
    delay = retry_delay(attempts)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE media_title_lookups
            SET status = 'failed',
                last_error = %s,
                attempts = %s,
                retry_at = DATE_ADD(CURRENT_TIMESTAMP(6), INTERVAL %s SECOND),
                checked_at = CURRENT_TIMESTAMP(6)
            WHERE id = %s
            """,
            (error[:4000], min(attempts, 65535), delay, int(lookup["id"])),
        )
    return delay


def rejudge_review(
    subject: SearchSubject,
    stored: Any,
    *,
    duration_ms: int | None,
) -> Match | None:
    """The current scorer's verdict on a row waiting for review, from what it stored."""
    try:
        rows = json.loads(stored) if isinstance(stored, (str, bytes)) else stored
    except ValueError:
        return None
    if not isinstance(rows, list):
        return None
    candidates = candidates_from_stored([row for row in rows if isinstance(row, dict)])
    if not candidates:
        return None
    return best_match(subject, candidates, duration_ms=duration_ms)


def rescore_reviews(connection: Any, root_id: int | None = None) -> dict[str, int]:
    """Settle what the scorer can now settle among the rows waiting for review."""
    report = {"rescored": 0, "matched": 0, "dismissed": 0, "items_updated": 0}
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT id, root_id, subject_hash, subject_key, is_episode, query_title, query_year, candidates_json
            FROM media_title_lookups
            WHERE status = 'review' AND decided_at IS NULL AND source <> 'manual'
            """
            + ("" if root_id is None else " AND root_id = %s")
            + " ORDER BY id",
            () if root_id is None else (root_id,),
        )
        rows = cursor.fetchall()
    for row in rows:
        report["rescored"] += 1
        root_id = int(row["root_id"])
        subject_hash = bytes(row["subject_hash"])
        subject = SearchSubject(
            title=str(row["query_title"]),
            year=int(row["query_year"]) if row["query_year"] else None,
            is_episode=bool(row["is_episode"]),
            group_key=str(row["subject_key"]),
        )
        match = rejudge_review(
            subject,
            row["candidates_json"],
            duration_ms=_longest_duration(connection, root_id, subject_hash),
        )
        if match is not None and match.candidate is None:
            # Nothing plausible among what it stored: it leaves the review list
            # for "nothing found", where a re-check can still turn something up.
            _record(connection, int(row["id"]), "none", match)
            report["dismissed"] += 1
            continue
        if match is None or not match.accepted or match.candidate is None:
            continue
        report["items_updated"] += apply_match(
            connection, root_id=root_id, subject_hash=subject_hash, candidate=match.candidate, is_episode=subject.is_episode
        )
        _record(connection, int(row["id"]), "matched", match)
        report["matched"] += 1
    return report


def _look_up(connection: Any, client: FilmwebClient, lookup: dict[str, Any]) -> tuple[str, int]:
    """Look one work up and write the outcome; the outcome and how many files moved."""
    subject = SearchSubject(
        title=str(lookup["query_title"]),
        year=int(lookup["query_year"]) if lookup["query_year"] else None,
        is_episode=bool(lookup["is_episode"]),
        group_key=str(lookup["subject_key"]),
    )
    root_id = int(lookup["root_id"])
    subject_hash = bytes(lookup["subject_hash"])
    match = client.lookup(subject, duration_ms=_longest_duration(connection, root_id, subject_hash))
    if match.accepted and match.candidate is not None:
        updated = apply_match(connection, root_id=root_id, subject_hash=subject_hash, candidate=match.candidate, is_episode=subject.is_episode)
        _record(connection, int(lookup["id"]), "matched", match)
        return "matched", updated
    if match.candidate is not None:
        _record(connection, int(lookup["id"]), "review", match)
        return "review", 0
    _record(connection, int(lookup["id"]), "none", match)
    return "none", 0


def enqueue_only(database: DatabaseConfig, root_slug: str) -> int:
    """Open the lookup rows and stop, so the queue can be sized before any request."""
    with _connect(database) as connection:
        root = _root_id(connection, root_slug)
        prune_orphaned_lookups(connection, root_id=root)
        return enqueue_title_lookups(connection, root_id=root)


def _root_id(connection: Any, root_slug: str) -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT id FROM media_roots WHERE slug = %s", (root_slug,))
        row = cursor.fetchone()
    if not row:
        raise TitleWorkerError("To źródło nie było jeszcze skanowane", root_slug)
    return int(row["id"])


def lookups_stopped(config: AppConfig) -> str | None:
    """Why Filmweb is not to be asked, or None when it may be: the file of settings and the panel each have a switch."""
    if not config.titles_enabled:
        return "wyłączone w pliku ustawień ([titles] enabled = false)"
    with _connect(config.database) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT setting_value FROM app_settings WHERE setting_key = 'title_lookup_enabled'")
        row = cursor.fetchone()
    return "wyłączone w panelu" if row and str(row["setting_value"]) == "0" else None


def run_title_lookups(
    *,
    database: DatabaseConfig,
    root_slug: str,
    cache_path: Path,
    limit: int = 50,
    min_interval: float = 1.2,
    recheck_days: int = RECHECK_DAYS,
) -> dict[str, Any]:
    """Open lookup rows for one root and work through a batch of them."""
    with _connect(database) as connection:
        root = _root_id(connection, root_slug)
        pruned = prune_orphaned_lookups(connection, root_id=root)
        opened = enqueue_title_lookups(connection, root_id=root)
        shared = share_decisions(connection, root_id=root)
        reopened = reopen_stale_lookups(connection, root_id=root, days=recheck_days)

    report = run_title_worker(
        database=database, cache_path=cache_path, limit=limit, min_interval=min_interval, root_id=root
    )
    report["pruned"] = pruned
    report["opened"] = opened
    report["shared"] = shared
    report["reopened"] = reopened
    return report


def run_title_worker(
    *,
    database: DatabaseConfig,
    cache_path: Path,
    limit: int = 50,
    min_interval: float = 1.2,
    root_id: int | None = None,
    client: FilmwebClient | None = None,
) -> dict[str, Any]:
    """Drain part of the lookup queue and report what happened to each work."""
    if not 1 <= limit <= 5000:
        raise TitleWorkerError("Liczba tytułów musi mieścić się w zakresie 1..5000")

    started = time.monotonic()
    report: dict[str, Any] = {
        "status": "running",
        "claimed": 0,
        "matched": 0,
        "review": 0,
        "none": 0,
        "failed": 0,
        "items_updated": 0,
        "requests": 0,
        "rescored": 0,
        "settled_from_review": 0,
        "dismissed_from_review": 0,
    }
    client = client or FilmwebClient(cache_path=cache_path, min_interval=min_interval)
    lock = lock_name(database, "title-worker")
    try:
        with _connect(database) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT GET_LOCK(%s, 0) AS acquired", (lock,))
                row = cursor.fetchone()
            if not row or int(row["acquired"] or 0) != 1:
                raise TitleWorkerError("Inne wyszukiwanie gatunków jeszcze trwa")
            try:
                # The backlog first: free, local, and it may empty the review list
                # the owner would otherwise be reading row by row.
                settled = rescore_reviews(connection, root_id)
                report["rescored"] = settled["rescored"]
                report["settled_from_review"] = settled["matched"]
                report["dismissed_from_review"] = settled["dismissed"]
                report["items_updated"] += settled["items_updated"]
                report["status"] = "completed"
                unavailable = 0
                for lookup in _pending_lookups(connection, limit, root_id):
                    report["claimed"] += 1
                    try:
                        outcome, updated = _look_up(connection, client, lookup)
                    except Exception as exc:  # noqa: BLE001 - one record must not stop the queue
                        if _connection_gone(exc):
                            raise
                        # Anything at all: the parser choking on a record, a value the database refuses.
                        error = exc.note if isinstance(exc, FilmwebError) else f"Nie udało się odczytać odpowiedzi Filmwebu\t{type(exc).__name__}: {exc}"
                        delay = _record_failure(connection, lookup, error)
                        report["failed"] += 1
                        LOGGER.warning(
                            "title lookup failed",
                            extra={
                                "event": "title_lookup_failed",
                                "lookup": int(lookup["id"]),
                                "retry_seconds": delay,
                                "error": error[:500],
                            },
                        )
                        unavailable = unavailable + 1 if isinstance(exc, FilmwebUnavailable) else 0
                        if unavailable >= _UNAVAILABLE_STREAK:
                            report["status"] = "interrupted"
                            report["stopped"] = "Filmweb nie odpowiada"
                            break
                        continue
                    unavailable = 0
                    report[outcome] += 1
                    report["items_updated"] += updated
            finally:
                report["requests"] = client.requests_made
                # A connection that is gone took the lock with it, and its error would hide the one that says why.
                with contextlib.suppress(pymysql.MySQLError), connection.cursor() as cursor:
                    cursor.execute("SELECT RELEASE_LOCK(%s)", (lock,))
    except TitleWorkerError:
        raise
    except pymysql.MySQLError as exc:
        raise TitleWorkerError("Baza odrzuciła zapis wyniku wyszukiwania", str(exc)) from exc
    finally:
        report["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    return report
