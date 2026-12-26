"""One command for everything that has to happen regularly.

Until now the catalogue scan, the metadata queue and the film lookups were three
buttons in the panel and three commands in a shell — which means they ran when
somebody remembered. A scheduler needs a single entry point, and this is it.

Three rules shape it. **Every step is bounded**: a run takes a batch, not the
whole queue, so a nightly job finishes in minutes and the next one continues
where this one stopped. **A failing step does not cancel the rest**: a Filmweb
outage must not stop the metadata queue, so each step is caught, recorded and
the run goes on. And **nothing here decides what a library is**: the kind of a
root (music, movies, mixed) comes from ``media_roots``, written by the first
scan; a root nobody has scanned yet is reported as skipped rather than guessed
from its name, because ``archiwum`` says nothing about what is inside.

Overlapping runs are the scheduler's job, not this module's: a systemd unit
cannot run twice at once, and the Windows task is registered with
``-MultipleInstances IgnoreNew``.

One more step comes once a week: ``prune`` clears cache entries no catalogued file
would ask for any more (``cacheprune``), with every guard that module has. The first
time it only reports, so the panel can show what the next one will remove; a setting
there switches it off. Asked for by name (``--only prune``) it runs at once.
"""
from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pymysql

from .cacheprune import PruneError, prune_caches
from .catalog import CatalogError, scan_catalog
from .config import PROJECT_ROOT, AppConfig
from .database import _connect
from .housekeeping import forget_old_traces
from .loudness import measure_loudness
from .metadata_worker import MetadataWorkerError, run_metadata_worker
from .probe import ProbeError, ffprobe_for
from .title_worker import TitleWorkerError, lookups_stopped, run_title_lookups

STEPS: tuple[str, ...] = ("scan", "metadata", "titles", "loudness", "forget")
# Steps a run takes only when they are named.
OPTIONAL_STEPS: tuple[str, ...] = ("prune",)

# Everything a step may legitimately fail with. Anything else is a bug and has
# to reach the operator as a traceback rather than as a tidy JSON line.
_STEP_FAILURES = (
    CatalogError,
    MetadataWorkerError,
    TitleWorkerError,
    PruneError,
    ProbeError,
    pymysql.MySQLError,
    OSError,
    ValueError,
)

# app_settings: whether the caches are cleaned every week (absent: yes), and how it went the last time.
CLEANING_SETTING = "cache_cleaning"
CLEANING_RESULT = "cache_cleaning_last"
# A week, for a run that starts a few hours earlier than the last one did.
_CLEANING_EVERY = timedelta(days=6, hours=12)

# Film lookups only make sense where films are.
_TITLE_KINDS = frozenset({"movies", "mixed"})


def _root_kinds(config: AppConfig) -> dict[str, str]:
    """What each enabled root holds, according to the catalogue itself."""
    with _connect(config.database) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT slug, media_kind FROM media_roots WHERE is_enabled = 1")
            return {str(row[0]): str(row[1]) for row in cursor.fetchall()}


def _last_cleaning(value: str | None) -> dict[str, Any] | None:
    try:
        last = json.loads(value or "")
        datetime.fromisoformat(last["at"])
    except (ValueError, TypeError, KeyError):
        return None
    return last


def _clean_weekly(config: AppConfig, now: datetime) -> dict[str, Any] | None:
    """The week's cleaning when it is due, else nothing. A source that is away leaves it due for the next night."""
    with _connect(config.database) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT setting_key, setting_value FROM app_settings WHERE setting_key IN (%s, %s)", (CLEANING_SETTING, CLEANING_RESULT))
        stored = {str(row[0]): str(row[1]) for row in cursor.fetchall()}
    last = _last_cleaning(stored.get(CLEANING_RESULT))
    if stored.get(CLEANING_SETTING) == "0" or (last and now - datetime.fromisoformat(last["at"]) < _CLEANING_EVERY):
        return None
    report = prune_caches(config=config, apply=last is not None)
    if report["status"] == "skipped":
        return report
    caches = report["caches"].values()
    result = {
        "at": now.isoformat(timespec="seconds"),
        "removed": report["mode"] == "apply",
        "entries": sum(cache["removed"] if report["mode"] == "apply" else cache["stale"] for cache in caches),
        "bytes": sum(cache["stale_bytes"] for cache in caches if "refused" not in cache),
        "refused": any("refused" in cache for cache in caches),
    }
    with _connect(config.database) as connection, connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO app_settings (setting_key, setting_value) VALUES (%s, %s) ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value)",
            (CLEANING_RESULT, json.dumps(result)),
        )
    return report


def run_maintenance(
    *,
    config: AppConfig,
    steps: tuple[str, ...] = STEPS,
    weekly: bool = False,
    scan_batch_size: int = 500,
    metadata_limit: int = 100000,
    metadata_minutes: float = 120,
    metadata_timeout_seconds: float = 15.0,
    titles_limit: int = 50,
    titles_min_interval: float = 1.2,
    loudness_minutes: float = 60,
) -> dict[str, Any]:
    started = time.monotonic()
    entries: list[dict[str, Any]] = []
    kinds: dict[str, str] = {}

    def record(step: str, status: str, **fields: Any) -> None:
        entries.append({"step": step, "status": status, **fields})

    needs_kinds = "scan" in steps or "titles" in steps
    if needs_kinds:
        try:
            kinds = _root_kinds(config)
        except _STEP_FAILURES as failure:
            record("roots", "failed", error=str(failure))
            record("scan", "skipped", reason="baza nie odpowiada")
            steps = tuple(step for step in steps if step not in {"scan", "titles"})

    if "scan" in steps:
        for root_slug, root_path in sorted(config.roots.items()):
            kind = kinds.get(root_slug)
            if kind is None:
                # Naming the command matters: on a fresh installation every root
                # lands here, so a run that only says "skipped" looks like the
                # scheduler works while nothing is ever indexed.
                record(
                    "scan",
                    "skipped",
                    root=root_slug,
                    reason=(
                        "rodzaj źródła nie jest znany — pierwszy skan wybiera go raz: "
                        f"media-server scan --root {root_slug} --kind music|movies|mixed --apply"
                    ),
                )
                continue
            try:
                report = scan_catalog(
                    database=config.database,
                    root_slug=root_slug,
                    root_path=root_path,
                    root_kind=kind,
                    apply=True,
                    metadata_enabled=True,
                    batch_size=scan_batch_size,
                    # A scheduled job never confirms a mass removal: an unmounted
                    # drive looks exactly like a library somebody emptied.
                    allow_mass_missing=False,
                )
            except _STEP_FAILURES as failure:
                record("scan", "failed", root=root_slug, error=str(failure))
            else:
                record("scan", "ok", root=root_slug, report=report)

    if "metadata" in steps:
        try:
            report = run_metadata_worker(
                database=config.database,
                roots=config.roots,
                limit=metadata_limit,
                minutes=metadata_minutes,
                timeout_seconds=metadata_timeout_seconds,
                ffprobe_path=ffprobe_for(config.stereo.ffmpeg_path),
            )
        except _STEP_FAILURES as failure:
            record("metadata", "failed", error=str(failure))
        else:
            record("metadata", "ok", report=report)

    if "titles" in steps:
        try:
            stopped = "limit 0" if titles_limit == 0 else lookups_stopped(config)
        except _STEP_FAILURES as failure:
            record("titles", "failed", error=str(failure))
            stopped = str(failure)
        else:
            if stopped:
                record("titles", "skipped", reason=stopped)
        cache_path = PROJECT_ROOT / "runtime" / "filmweb-cache"
        for root_slug in () if stopped else sorted(config.roots):
            if kinds.get(root_slug) not in _TITLE_KINDS:
                continue
            try:
                report = run_title_lookups(
                    database=config.database,
                    root_slug=root_slug,
                    cache_path=cache_path,
                    limit=titles_limit,
                    min_interval=titles_min_interval,
                )
            except _STEP_FAILURES as failure:
                record("titles", "failed", root=root_slug, error=str(failure))
            else:
                record("titles", "ok", root=root_slug, report=report)

    # After the tags, which spare it the tracks that say how loud they are.
    if "loudness" in steps and loudness_minutes > 0:
        try:
            report = measure_loudness(config, minutes=loudness_minutes)
        except _STEP_FAILURES as failure:
            record("loudness", "failed", error=str(failure))
        else:
            record("loudness", "ok", report=report)

    if "forget" in steps:
        try:
            report = forget_old_traces(config.database)
        except _STEP_FAILURES as failure:
            record("forget", "failed", error=str(failure))
        else:
            record("forget", "ok", report=report)

    if "prune" in steps or weekly:
        try:
            cleaned = prune_caches(config=config, apply=True) if "prune" in steps else _clean_weekly(config, datetime.now(UTC))
        except _STEP_FAILURES as failure:
            record("prune", "failed", error=str(failure))
        else:
            # Left alone because a source was not mounted, or because most of a
            # cache looked stale: not a failure of the run, and said as it is.
            if cleaned is not None:
                record("prune", "ok" if cleaned["status"] == "ok" else "skipped", report=cleaned)

    failed = sum(1 for entry in entries if entry["status"] == "failed")
    return {
        "status": "partial" if failed else "ok",
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "seconds": round(time.monotonic() - started, 3),
        "failed": failed,
        "steps": entries,
    }
