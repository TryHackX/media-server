"""Media roots without a scan: saying what a folder holds, once, and nothing else."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .catalog import _ROOT_KINDS, CatalogError, _register_root, _validate_schema
from .config import AppConfig
from .database import connect_rows
from .texts import Sentence


def _recorded(connection: Any) -> dict[str, dict[str, Any]]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT slug, media_kind, filesystem_path, is_enabled FROM media_roots ORDER BY slug")
        return {str(row["slug"]): row for row in cursor.fetchall()}


def list_roots(config: AppConfig) -> dict[str, Any]:
    """Every root the configuration names and every root the catalogue remembers."""
    with connect_rows(config.database) as connection:
        _validate_schema(connection, config.database.name)
        recorded = _recorded(connection)
    roots: list[dict[str, Any]] = []
    for slug in sorted(set(config.roots) | set(recorded)):
        row = recorded.get(slug)
        path = config.roots.get(slug)
        roots.append(
            {
                "id": slug,
                "configured": path is not None,
                "path": str(path) if path is not None else None,
                "exists": bool(path is not None and path.is_dir()),
                "kind": str(row["media_kind"]) if row else None,
                "enabled": bool(row["is_enabled"]) if row else None,
                "recorded_path": str(row["filesystem_path"]) if row else None,
            }
        )
    return {"status": "ok", "roots": roots}


def sync_roots(
    config: AppConfig,
    kinds: Mapping[str, str],
    *,
    disable_unconfigured: bool = False,
) -> dict[str, Any]:
    """Record the kind of the named roots and, when asked, switch off the ones no longer configured."""
    unknown = sorted(set(kinds) - set(config.roots))
    if unknown:
        names = ", ".join(unknown)
        raise CatalogError(Sentence(f"Źródła nie ma w konfiguracji: {names}", f"No such media folder in the settings file: {names}"))
    invalid = sorted(f"{slug}={kind}" for slug, kind in kinds.items() if kind not in _ROOT_KINDS)
    if invalid:
        names = ", ".join(invalid)
        raise CatalogError(Sentence(
            f"Nieznany rodzaj źródła (music, movies albo mixed): {names}", f"Unknown kind of media folder (music, movies or mixed): {names}"
        ))
    missing = sorted(slug for slug in kinds if not config.roots[slug].is_dir())
    if missing:
        names = ", ".join(missing)
        raise CatalogError(Sentence(f"Katalog źródła nie istnieje: {names}", f"The folder does not exist: {names}"))

    registered: list[dict[str, Any]] = []
    disabled: list[str] = []
    with connect_rows(config.database) as connection:
        _validate_schema(connection, config.database.name)
        before = _recorded(connection)
        for slug in sorted(kinds):
            previous = before.get(slug)
            _register_root(connection, slug, config.roots[slug].resolve(strict=True), kinds[slug])
            registered.append(
                {
                    "id": slug,
                    "kind": kinds[slug],
                    "previous_kind": str(previous["media_kind"]) if previous else None,
                    "created": previous is None,
                }
            )
        if disable_unconfigured:
            for slug, row in before.items():
                if slug in config.roots or not row["is_enabled"]:
                    continue
                with connection.cursor() as cursor:
                    cursor.execute("UPDATE media_roots SET is_enabled = 0 WHERE slug = %s", (slug,))
                disabled.append(slug)
        after = _recorded(connection)
    # Configured, but nobody has said what it holds: the scheduled run will skip it.
    unregistered = sorted(slug for slug in config.roots if slug not in after)
    return {"status": "ok", "registered": registered, "disabled": disabled, "unregistered": unregistered}
