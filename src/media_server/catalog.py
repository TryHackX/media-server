from __future__ import annotations

import hashlib
import logging
import os
import stat
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterator, Literal

import pymysql

from .config import DatabaseConfig
from .database import connect_rows as _connect
from .database import in_transaction, lock_name
from .fingerprint import fingerprint_file
from .mediatypes import (
    AUDIO_EXTENSIONS,
    AUXILIARY_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    mime_type_for,
)
from .metadata import TAG_SCHEMA
from .metadata_queue import enqueue_metadata_jobs, metadata_job_key
from .moved import Content, Lost, Place, move_items, moved_folders, pair
from .naming import (
    SearchSubject,
    bare_episode_folders,
    numbered_run_subject,
    release_year_from_path,
    search_subject_from_path,
)
from .probe import PROBE_SCHEMA
from .told import SCHEMA_BEHIND, ToldError

LOGGER = logging.getLogger("media_server.catalog")


class CatalogError(ToldError):
    pass


@dataclass(frozen=True, slots=True)
class DiscoveredFile:
    path: Path
    relative_path: str
    path_hash: bytes
    media_kind: Literal["audio", "video", "image", "other"]
    mime_type: str | None
    fallback_title: str
    size_bytes: int
    mtime_ns: int
    directory_path: str = ""
    directory_hash: bytes = b""
    file_extension: str = ""


@dataclass(frozen=True, slots=True)
class DiscoveredDirectory:
    relative_path: str
    path_hash: bytes
    parent_path_hash: bytes | None
    name: str
    depth: int


@dataclass(frozen=True, slots=True)
class SkippedEntry:
    """Something the walk stepped over instead of letting it end the scan.

    ``where`` is the path as it can be written (``_shown``): the usual reason to
    skip is a name that cannot be encoded, and that name would break the very log
    line meant to report it.

    ``unread`` is the path of a folder or a file that is there and could not be
    looked at, or of a folder that was away: what the catalogue knows of it stays.
    """

    where: str
    reason: str
    unread: str | None = None


# Rubbish bins, thumbnails and private folders of file systems, network drives and Windows.
_SYSTEM_DIRECTORIES = frozenset({
    "lost+found", "system volume information", "$recycle.bin", "found.000", "config.msi", "msocache", "windowsapps",
    "wpsystem", "deliveryoptimization", "#recycle", "@recycle", "@eadir", ".@__thumb", "#snapshot", ".snapshots",
    ".trash", ".trashes", ".spotlight-v100", ".fseventsd", "lost.dir",
})
# Windows keeps a folder of this name on a drive; anywhere deeper it is an album.
_DRIVE_DIRECTORIES = frozenset({"recovery"})
# The column holds whole nanoseconds from 1970 on; a damaged or unpacked file may claim 1601 or the year 9999.
_LATEST_MTIME_NS = 2**63 - 1


# Of 260 characters Windows keeps twelve for a file name; past that it says that the folder does not exist.
_WINDOWS_FOLDER_LIMIT = 248


def _shown(path: object) -> str:
    return "".join(char if char.isprintable() else char.encode("unicode_escape").decode("ascii") for char in str(path))


def _is_system_directory(name: str, *, at_drive: bool) -> bool:
    name = name.lower()
    return name in _SYSTEM_DIRECTORIES or name.startswith(".trash-") or (at_drive and name in _DRIVE_DIRECTORIES)


@dataclass(frozen=True, slots=True)
class ExistingItem:
    id: int
    size_bytes: int | None
    mtime_ns: int | None
    catalog_status: str
    deleted: bool
    directory_hash: bytes | None = b""
    """Version of the stored audio tags (metadata_json.audio.schema)."""
    metadata_schema: int = 0
    """Version of the stored ffprobe result (metadata_json.video.schema)."""
    probe_schema: int = 0
    media_kind: str = ""
    relative_path: str = ""
    fingerprint: str | None = None
    title: str | None = None


_ROOT_KINDS = frozenset({"music", "movies", "mixed"})


def _path_hash(root_slug: str, relative_path: str) -> bytes:
    return hashlib.sha256(f"{root_slug}\0{relative_path}".encode("utf-8")).digest()


def _is_reparse_or_symlink(entry: os.DirEntry[str]) -> bool:
    if entry.is_symlink():
        return True
    try:
        entry_stat = entry.stat(follow_symlinks=False)
    except OSError:
        raise
    attributes = getattr(entry_stat, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(reparse_flag and attributes & reparse_flag)


def _kind_for_suffix(
    root_kind: str,
    suffix: str,
    *,
    include_auxiliary: bool = False,
) -> Literal["audio", "video", "image", "other"] | None:
    # What counts as which is one table for the whole server (mediatypes).
    if root_kind in {"music", "mixed"} and suffix in AUDIO_EXTENSIONS:
        return "audio"
    if root_kind in {"movies", "mixed"} and suffix in VIDEO_EXTENSIONS:
        return "video"
    if include_auxiliary and suffix in IMAGE_EXTENSIONS:
        return "image"
    if include_auxiliary and suffix in AUXILIARY_EXTENSIONS:
        return "other"
    return None


_ROOT_GONE = "Nie ma folderu tej biblioteki. Podłącz dysk i uruchom skan jeszcze raz."
_ROOT_CHANGED = "Dysk z biblioteką był przez chwilę niedostępny, więc niczego nie ukryto. Uruchom skan jeszcze raz."


def _canonical_root(root_path: Path) -> Path:
    try:
        canonical_root = root_path.expanduser().resolve(strict=True)
    except OSError as exc:
        raise CatalogError(_ROOT_GONE, str(root_path)) from exc
    if not canonical_root.is_dir():
        raise CatalogError(_ROOT_GONE, str(canonical_root))
    return canonical_root


def _root_identity(root: Path) -> tuple[int, int]:
    try:
        found = os.stat(root)
    except OSError as exc:
        raise CatalogError(_ROOT_CHANGED, str(root)) from exc
    return found.st_dev, found.st_ino


def _directory(root_slug: str, relative_path: str) -> DiscoveredDirectory:
    parent, _, name = relative_path.rpartition("/")
    return DiscoveredDirectory(
        relative_path=relative_path,
        path_hash=_path_hash(root_slug, relative_path),
        parent_path_hash=_path_hash(root_slug, parent) if relative_path else None,
        name=name or root_slug,
        depth=relative_path.count("/") + 1 if relative_path else 0,
    )


def discover_catalog(
    root_slug: str,
    root_path: Path,
    root_kind: str,
) -> Iterator[DiscoveredDirectory | DiscoveredFile | SkippedEntry]:
    if root_kind not in _ROOT_KINDS:
        raise CatalogError("Nieznany rodzaj źródła", str(root_kind))
    canonical_root = _canonical_root(root_path)
    identity = _root_identity(canonical_root)
    at_drive = canonical_root.parent == canonical_root

    # Whatever is not seen is marked missing at the end. So a folder that is there
    # and cannot be read is named (`unread`), and one that went away while the walk
    # was going on is looked for once more when it is over: a disk that blinked
    # looks the same as a folder somebody deleted.
    disappeared: list[tuple[Path, str]] = []
    pending = [canonical_root]
    while pending:
        current = pending.pop()
        try:
            resolved_current = current.resolve(strict=True)
            if os.path.commonpath((str(canonical_root), str(resolved_current))) != str(canonical_root):
                raise CatalogError("Folder leży poza swoją biblioteką", str(current))
            relative_directory = current.relative_to(canonical_root).as_posix()
            if relative_directory == ".":
                relative_directory = ""
            directory = _directory(root_slug, relative_directory)
            with os.scandir(current) as listing:
                entries = sorted(listing, key=lambda entry: entry.name)
        except CatalogError:
            raise
        except FileNotFoundError:
            # Moved or deleted between being listed and being visited — a download
            # client finishing a file does exactly that during a long scan.
            if current == canonical_root:
                raise CatalogError(_ROOT_GONE, str(canonical_root)) from None
            disappeared.append((current, relative_directory))
            continue
        except UnicodeError:
            # A folder name that is not valid UTF-8 (a CP1250 name on Linux); the
            # database cannot hold it, so nothing under it could be stored either.
            yield SkippedEntry(_shown(current), "Nazwy folderu nie da się zapisać w bazie")
            continue
        except OSError as exc:
            if current == canonical_root:
                raise CatalogError("Nie można otworzyć folderu tej biblioteki", f"{canonical_root}: {exc.strerror}") from exc
            yield SkippedEntry(_shown(current), "Nie można otworzyć folderu, więc jego pliki zostają bez zmian", relative_directory)
            continue

        yield directory
        subfolders: list[Path] = []
        for entry in entries:
            try:
                if _is_reparse_or_symlink(entry):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if not _is_system_directory(entry.name, at_drive=at_drive and current == canonical_root):
                        subfolders.append(Path(entry.path))
                    continue
                # A Mac leaves "._Film.mkv" beside a file it copies: a film by its name only.
                if entry.name.startswith("._") or not entry.is_file(follow_symlinks=False):
                    continue
                suffix = Path(entry.name).suffix.lower()
                media_kind = _kind_for_suffix(root_kind, suffix, include_auxiliary=True)
                if media_kind is None:
                    continue
                item_stat = entry.stat(follow_symlinks=False)
                candidate = Path(entry.path)
                relative_path = candidate.relative_to(canonical_root).as_posix()
                discovered = DiscoveredFile(
                    path=candidate,
                    relative_path=relative_path,
                    path_hash=_path_hash(root_slug, relative_path),
                    media_kind=media_kind,
                    mime_type=mime_type_for(suffix),
                    fallback_title=candidate.stem,
                    size_bytes=item_stat.st_size,
                    mtime_ns=min(max(item_stat.st_mtime_ns, 0), _LATEST_MTIME_NS),
                    directory_path=relative_directory,
                    directory_hash=directory.path_hash,
                    file_extension=suffix.removeprefix("."),
                )
            except FileNotFoundError:
                yield SkippedEntry(_shown(entry.path), "Plik zniknął w trakcie skanu")
                continue
            except UnicodeError:
                yield SkippedEntry(_shown(entry.path), "Nazwy pliku nie da się zapisać w bazie")
                continue
            except OSError:
                yield SkippedEntry(_shown(entry.path), "Nie można odczytać pliku, więc zostaje bez zmian", f"{relative_directory}/{entry.name}".lstrip("/"))
                continue
            yield discovered
        pending.extend(reversed(subfolders))

    if _root_identity(canonical_root) != identity:
        raise CatalogError(_ROOT_CHANGED, str(canonical_root))
    for folder, relative_directory in disappeared:
        if os.name == "nt" and len(str(folder)) >= _WINDOWS_FOLDER_LIMIT:
            yield SkippedEntry(_shown(folder), "Ścieżka jest dłuższa, niż Windows pozwala otworzyć. Jak to włączyć, mówi polecenie check", relative_directory)
            continue
        yield SkippedEntry(_shown(folder), "Folder zniknął w trakcie skanu", relative_directory if os.path.lexists(folder) else None)


def classify_item(
    existing: ExistingItem | None,
    candidate: DiscoveredFile,
    *,
    metadata_enabled: bool,
) -> Literal["new", "updated", "unchanged"]:
    if existing is None:
        return "new"
    if existing.directory_hash != candidate.directory_hash:
        return "updated"
    same_file = (
        existing.size_bytes == candidate.size_bytes and existing.mtime_ns == candidate.mtime_ns and not existing.deleted
    )
    if not same_file:
        return "updated"
    if existing.catalog_status in {"missing", "pending"}:
        return "updated"
    if existing.catalog_status == "error" and metadata_enabled:
        return "updated"
    if metadata_enabled and candidate.media_kind == "audio" and existing.metadata_schema < TAG_SCHEMA:
        return "updated"
    # A file whose bytes did not move still needs re-reading when what we extract
    # from it has changed — that is what the schema versions record.
    if metadata_enabled and candidate.media_kind == "video" and existing.probe_schema < PROBE_SCHEMA:
        return "updated"
    return "unchanged"


def _ensure_safe_missing(
    active_items: int,
    missing_items: int,
    *,
    allow_mass_missing: bool,
) -> None:
    if allow_mass_missing or active_items == 0 or missing_items == 0:
        return
    all_items_missing = missing_items == active_items
    majority_of_large_catalog_missing = missing_items >= 100 and missing_items * 2 > active_items
    if all_items_missing or majority_of_large_catalog_missing:
        raise CatalogError(
            "Zniknęła większość plików, więc niczego nie ukryto. Sprawdź, czy dysk jest podłączony."
            " Jeśli pliki usunięto celowo, użyj polecenia scan z --allow-mass-missing.",
            f"{missing_items} / {active_items}",
        )


def _validate_schema(connection: Any, database_name: str) -> None:
    required = {
        "catalog_scans": {"id", "root_id", "status"},
        "media_items": {
            "id",
            "root_id",
            "path_hash",
            "last_seen_scan_id",
            "last_error",
            # Migration 049. The column fills itself (its default is "now"); the
            # scan names it only to hand a renamed file its old date back.
            "created_at",
        },
        "media_roots": {"id", "slug", "media_kind"},
        "media_directories": {"id", "root_id", "path_hash", "parent_path_hash"},
    }
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT table_name AS table_key, column_name AS column_key
            FROM information_schema.columns
            WHERE table_schema = %s
              AND table_name IN ('catalog_scans', 'media_directories', 'media_items', 'media_roots')
            """,
            (database_name,),
        )
        available: dict[str, set[str]] = {}
        for row in cursor.fetchall():
            available.setdefault(str(row["table_key"]), set()).add(str(row["column_key"]))
    missing = []
    for table, columns in required.items():
        absent = sorted(columns - available.get(table, set()))
        if absent:
            missing.append(f"{table}: {', '.join(absent)}")
    if missing:
        raise CatalogError(SCHEMA_BEHIND, "; ".join(missing))


def _register_root(connection: Any, slug: str, root_path: Path, root_kind: str) -> int:
    filesystem_path = str(root_path)
    if len(filesystem_path) > 1024:
        raise CatalogError("Ścieżka tej biblioteki jest za długa")
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO media_roots (slug, media_kind, display_name, filesystem_path, is_enabled)
            VALUES (%s, %s, %s, %s, 1)
            ON DUPLICATE KEY UPDATE
              media_kind = VALUES(media_kind),
              display_name = VALUES(display_name),
              filesystem_path = VALUES(filesystem_path),
              is_enabled = 1
            """,
            (slug, root_kind, slug.replace("_", " ").replace("-", " ").title(), filesystem_path),
        )
        cursor.execute("SELECT id FROM media_roots WHERE slug = %s", (slug,))
        row = cursor.fetchone()
    if not row:
        raise CatalogError("Nie udało się zapisać tej biblioteki w bazie")
    return int(row["id"])


def _find_root(connection: Any, slug: str) -> int | None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT id FROM media_roots WHERE slug = %s", (slug,))
        row = cursor.fetchone()
    return int(row["id"]) if row else None


def _load_existing(connection: Any, root_id: int | None) -> dict[bytes, ExistingItem]:
    if root_id is None:
        return {}
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT id, path_hash, directory_hash, size_bytes, mtime_ns, catalog_status, deleted_at,
                   media_kind, relative_path, content_fingerprint, title,
                   COALESCE(JSON_UNQUOTE(JSON_EXTRACT(metadata_json, '$.audio.schema')), 0) AS metadata_schema,
                   COALESCE(JSON_UNQUOTE(JSON_EXTRACT(metadata_json, '$.video.schema')), 0) AS probe_schema
            FROM media_items
            WHERE root_id = %s
            """,
            (root_id,),
        )
        rows = cursor.fetchall()
    return {
        bytes(row["path_hash"]): ExistingItem(
            id=int(row["id"]),
            size_bytes=int(row["size_bytes"]) if row["size_bytes"] is not None else None,
            mtime_ns=int(row["mtime_ns"]) if row["mtime_ns"] is not None else None,
            catalog_status=str(row["catalog_status"]),
            deleted=row["deleted_at"] is not None,
            directory_hash=bytes(row["directory_hash"]) if row["directory_hash"] is not None else None,
            metadata_schema=int(row["metadata_schema"] or 0),
            probe_schema=int(row["probe_schema"] or 0),
            media_kind=str(row["media_kind"]),
            relative_path=str(row["relative_path"]),
            fingerprint=str(row["content_fingerprint"]) if row["content_fingerprint"] else None,
            title=row["title"],
        )
        for row in rows
    }


# Placeholders only in VALUES: that is what lets PyMySQL send a batch as one
# multi-row INSERT instead of one statement per row. ``indexed_at`` and
# ``deleted_at`` come from their column defaults (now, NULL) on a new row and are
# set explicitly on an existing one.
#
# ``content_fingerprint`` is assigned first, while ``size_bytes`` and ``mtime_ns``
# still hold the old values — MySQL and MariaDB run these assignments left to
# right. A file whose size or time moved is another file, and the fingerprint of
# the one it replaced must not go on describing it.
_UPSERT_SQL = """
    INSERT INTO media_items (
      root_id, relative_path, path_hash, directory_hash, media_kind, mime_type, file_extension,
      title, artist, album, duration_ms, size_bytes, mtime_ns,
      metadata_json, catalog_status, last_seen_scan_id, last_error
    )
    VALUES (
      %s, %s, %s, %s, %s, %s, %s,
      %s, %s, %s, %s, %s, %s,
      %s, %s, %s, %s
    )
    ON DUPLICATE KEY UPDATE
      content_fingerprint = IF(
        media_items.size_bytes <=> VALUES(size_bytes) AND media_items.mtime_ns <=> VALUES(mtime_ns),
        media_items.content_fingerprint,
        NULL
      ),
      relative_path = VALUES(relative_path),
      directory_hash = VALUES(directory_hash),
      media_kind = VALUES(media_kind),
      mime_type = VALUES(mime_type),
      file_extension = VALUES(file_extension),
      title = CASE
        WHEN VALUES(metadata_json) IS NULL THEN COALESCE(media_items.title, VALUES(title))
        ELSE COALESCE(VALUES(title), media_items.title)
      END,
      artist = COALESCE(VALUES(artist), media_items.artist),
      album = COALESCE(VALUES(album), media_items.album),
      duration_ms = COALESCE(VALUES(duration_ms), media_items.duration_ms),
      size_bytes = VALUES(size_bytes),
      mtime_ns = VALUES(mtime_ns),
      metadata_json = COALESCE(VALUES(metadata_json), media_items.metadata_json),
      catalog_status = VALUES(catalog_status),
      last_seen_scan_id = VALUES(last_seen_scan_id),
      last_error = VALUES(last_error),
      indexed_at = CURRENT_TIMESTAMP(6),
      deleted_at = NULL
"""


def _directory_ancestors(root_slug: str, directory_path: str) -> list[bytes]:
    values = [_path_hash(root_slug, "")]
    if not directory_path:
        return values
    parts = directory_path.split("/")
    values.extend(_path_hash(root_slug, "/".join(parts[:index])) for index in range(1, len(parts) + 1))
    return values


def _upsert_directories(
    connection: Any,
    *,
    root_id: int,
    scan_id: int,
    directories: dict[bytes, DiscoveredDirectory],
    direct_counts: Counter[bytes],
    descendant_counts: Counter[bytes],
    total_sizes: Counter[bytes],
    preview_candidates: dict[bytes, tuple[int, bytes]],
) -> None:
    rows = [
        (
            root_id,
            directory.relative_path,
            directory.path_hash,
            directory.parent_path_hash,
            directory.name[:512],
            directory.depth,
            direct_counts[directory.path_hash],
            descendant_counts[directory.path_hash],
            total_sizes[directory.path_hash],
            scan_id,
        )
        for directory in directories.values()
    ]

    def write(cursor: Any) -> None:
        cursor.executemany(
            """
            INSERT INTO media_directories (
              root_id, relative_path, path_hash, parent_path_hash, name, depth,
              direct_file_count, descendant_file_count, total_size_bytes,
              last_seen_scan_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
              relative_path = VALUES(relative_path),
              parent_path_hash = VALUES(parent_path_hash),
              name = VALUES(name),
              depth = VALUES(depth),
              direct_file_count = VALUES(direct_file_count),
              descendant_file_count = VALUES(descendant_file_count),
              total_size_bytes = VALUES(total_size_bytes),
              preview_media_item_id = NULL,
              last_seen_scan_id = VALUES(last_seen_scan_id),
              indexed_at = CURRENT_TIMESTAMP(6),
              deleted_at = NULL
            """,
            rows,
        )
        preview_rows = [
            (item_hash, root_id, directory_hash)
            for directory_hash, (_, item_hash) in preview_candidates.items()
        ]
        if preview_rows:
            cursor.executemany(
                """
                UPDATE media_directories md
                INNER JOIN media_items mi
                  ON mi.root_id = md.root_id AND mi.path_hash = %s AND mi.deleted_at IS NULL
                SET md.preview_media_item_id = mi.id
                WHERE md.root_id = %s AND md.path_hash = %s
                """,
                preview_rows,
            )

    # Each folder's preview is its own UPDATE (they join on different rows), so
    # they share a transaction instead of paying a commit each.
    in_transaction(connection, write)


# Rows per statement or transaction where the scan writes in bulk.
_WRITE_CHUNK = 500


def _flush(
    connection: Any,
    upserts: list[tuple[Any, ...]],
    unchanged: list[tuple[int, int]],
) -> None:
    """Write one batch of the scan in one transaction.

    The new and changed rows go as a multi-row INSERT, the unchanged ones as
    ``UPDATE ... WHERE id IN (...)`` — they all carry the same scan id — so a batch
    of 500 is a handful of statements rather than 500 of them.
    """
    if not upserts and not unchanged:
        return

    def write(cursor: Any) -> None:
        if upserts:
            cursor.executemany(_UPSERT_SQL, upserts)
        by_scan: dict[int, list[int]] = {}
        for scan_id, item_id in unchanged:
            by_scan.setdefault(scan_id, []).append(item_id)
        for scan_id, item_ids in by_scan.items():
            for offset in range(0, len(item_ids), _WRITE_CHUNK):
                chunk = item_ids[offset : offset + _WRITE_CHUNK]
                cursor.execute(
                    "UPDATE media_items SET last_seen_scan_id = %s, indexed_at = CURRENT_TIMESTAMP(6) "
                    "WHERE id IN (" + ", ".join(["%s"] * len(chunk)) + ")",
                    (scan_id, *chunk),
                )

    in_transaction(connection, write)
    upserts.clear()
    unchanged.clear()


def _apply_name_derived_fields(connection: Any, root_id: int, root_slug: str) -> int:
    """
    Fill in what a video's own path states, and return how many rows moved.

    Two facts come from the path and nowhere else: the release year, and which
    *work* the file belongs to — one film, or one series that a few hundred
    episodes share. The second is a hash rather than a name so that the lookup
    queue can join on it, the same way path_hash lets the scan find a file
    without comparing strings.

    This is a sweep rather than a column on the upsert because both are
    functions of relative_path, and an unchanged file never reaches the upsert —
    so a file catalogued before this existed, or one the parser reads
    differently after a fix, would otherwise keep an empty column forever.
    Asking the question again for every row costs one read of a column the scan
    has just walked anyway, and writes only where the answer changed, so a
    steady library writes nothing.

    Only videos are asked. A year in a track name is usually the album's and
    belongs in a tag, and the smart collections this feeds are about films.

    Rows the scan does not own are left alone: once release_year_source names an
    external lookup or a person, a walk of the file tree must not overrule it.

    The work is asked of the whole library at once, because a bare number is read
    against its folder (``bare_episode_folders``): ``Krasnale/305 - Astrokrasnal``
    is an episode of the folder's series. Works a person has already decided are
    the exception: the rule moves no file into or out of one, so it never turns a
    decided film back into a question, nor hides a file inside a decision that was
    applied before the file joined it.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT id, relative_path, release_year, release_year_source, title_subject_hash
            FROM media_items
            WHERE root_id = %s
              AND media_kind = 'video'
              AND deleted_at IS NULL
            """,
            (root_id,),
        )
        rows = cursor.fetchall()
        numbered = bare_episode_folders(str(row["relative_path"]) for row in rows)
        cursor.execute(
            """
            SELECT subject_hash FROM media_title_lookups
            WHERE root_id = %s AND (source = 'manual' OR decided_at IS NOT NULL)
            """,
            (root_id,),
        )
        decided = {bytes(row["subject_hash"]) for row in cursor.fetchall()}

        def hashed(subject: SearchSubject | None) -> bytes | None:
            return _path_hash(root_slug, subject.group_key) if subject is not None else None

        changes = []
        for row in rows:
            path = str(row["relative_path"])
            owned = row["release_year_source"] in (None, "filename")
            year = release_year_from_path(path) if owned else row["release_year"]
            source = ("filename" if year is not None else None) if owned else row["release_year_source"]
            current_hash = bytes(row["title_subject_hash"]) if row["title_subject_hash"] is not None else None
            subject_hash = hashed(search_subject_from_path(path, numbered_folders=numbered))
            if subject_hash != current_hash and decided:
                own = hashed(search_subject_from_path(path))
                run = hashed(numbered_run_subject(path))
                # A numbered file: the folder rule chooses between its own work and
                # its folder's run. It moves no file out of a work a person decided
                # as either of the two — also when the run has since shrunk below
                # the rule — and none into one: a decision is applied once, so a
                # file joining it later would leave the queue without the genres
                # the decision gave the others.
                if own != run:
                    if current_hash in decided and current_hash in (own, run):
                        subject_hash = current_hash
                    elif subject_hash in decided:
                        subject_hash = own

            current_year = int(row["release_year"]) if row["release_year"] is not None else None
            if year != current_year or source != row["release_year_source"] or subject_hash != current_hash:
                changes.append((year, source, subject_hash, int(row["id"])))
    for offset in range(0, len(changes), _WRITE_CHUNK):
        group = changes[offset : offset + _WRITE_CHUNK]
        # Different values per row, so one UPDATE each — but one commit per group.
        in_transaction(
            connection,
            lambda cursor, group=group: cursor.executemany(
                """
                UPDATE media_items
                SET release_year = %s, release_year_source = %s, title_subject_hash = %s
                WHERE id = %s
                """,
                group,
            ),
        )
    return len(changes)


def _apply_mime_types(connection: Any, root_id: int) -> int:
    """
    Bring stored types in line with the table, and say how many rows moved.

    A type is written when a file is first met or changes, and it used to be
    whatever the machine's own registry called the extension — so a library
    carries ``audio/x-flac`` beside ``audio/flac`` and a transport stream as
    ``video/vnd.dlna.mpeg-tts``, depending on where and when each row was made.
    A sweep, for the reason the year sweep next door is one: an unchanged file
    never reaches the upsert. It asks once which (extension, type) pairs the
    source holds and writes only where the answer is wrong, so a library that
    is already right costs one grouped read.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT file_extension, mime_type FROM media_items "
            "WHERE root_id = %s AND deleted_at IS NULL GROUP BY file_extension, mime_type",
            (root_id,),
        )
        pairs = [(row["file_extension"], row["mime_type"]) for row in cursor.fetchall()]
    changed = 0
    for extension, stored in pairs:
        if extension is None:
            continue
        expected = mime_type_for(str(extension))
        if expected is None or expected == stored:
            continue

        def write(cursor: Any, extension: Any = extension, expected: str = expected) -> None:
            nonlocal changed
            cursor.execute(
                "UPDATE media_items SET mime_type = %s "
                "WHERE root_id = %s AND deleted_at IS NULL AND file_extension = %s AND NOT (mime_type <=> %s)",
                (expected, root_id, extension, expected),
            )
            changed += int(cursor.rowcount)

        in_transaction(connection, write)
    return changed


def _apply_fingerprints(
    connection: Any, root_id: int, root_path: Path, limit: int, scan_id: int | None = None
) -> int:
    """
    Fingerprint files that have none yet, up to `limit`, and say how many.

    Bounded on purpose. Unlike the year sweep next door this one touches the
    disk — two reads per file — and a library of twenty thousand would turn one
    scan into a long one. A cap means every scan does a slice and the column
    fills in over a few runs, which is the right trade for something no feature
    is blocked on.

    The newest rows go first: a file this scan has just met is the one whose
    fingerprint is wanted now (it may be an old acquaintance under a new name,
    see `_inherit_first_seen`), while a backlog has waited already and still
    drains at the same rate.

    A file is fingerprinted again when its size or mtime moved, because that is
    a different file wearing the same name: the upsert clears the old value in
    the same statement that records the new size and time (it used to keep it, so
    a replaced file went on claiming the old one's identity), and the file is then
    simply one without.
    """
    if limit < 1:
        return 0
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT id, relative_path, size_bytes
            FROM media_items
            WHERE root_id = %s
              AND deleted_at IS NULL
              AND media_kind IN ('audio', 'video')
              AND content_fingerprint IS NULL
            ORDER BY id DESC
            LIMIT %s
            """,
            (root_id, limit),
        )
        rows = cursor.fetchall()
        computed = []
        for row in rows:
            value = fingerprint_file(
                root_path.joinpath(*str(row["relative_path"]).split("/")),
                int(row["size_bytes"]) if row["size_bytes"] is not None else None,
            )
            if value is not None:
                computed.append((value, int(row["id"])))
    for offset in range(0, len(computed), _WRITE_CHUNK):
        group = computed[offset : offset + _WRITE_CHUNK]
        in_transaction(
            connection,
            lambda cursor, group=group: cursor.executemany(
                "UPDATE media_items SET content_fingerprint = %s WHERE id = %s",
                group,
            ),
        )
    if scan_id is not None and computed:
        moved = _inherit_first_seen(connection, root_id, scan_id, computed)
        if moved:
            LOGGER.info(
                "catalog files recognised under a new path",
                extra={"event": "catalog_files_moved", "files": moved},
            )
    return len(computed)


def _inherit_first_seen(connection: Any, root_id: int, scan_id: int, fingerprinted: list[tuple[str, int]]) -> int:
    """
    Give a moved or renamed file the date the catalogue first met it; say how many.

    The catalogue knows a file by its path, so a rename is a new row beside an
    old one this scan no longer finds. ``created_at`` (migration 049) is what
    "recently added" and the weekly digest read: without this, tidying a folder
    would announce every file in it as new.

    The fingerprint says the two rows are one file. Only a row that is *gone*
    lends its date — deleted by an earlier scan, or not met by this one — so a
    second copy of a file that is still where it was stays what it is: new.
    Asked once per file, when its fingerprint is computed, which is in the scan
    that first meets it or, past the cap above, in a later one.

    Within one source only: a file carried from one source to another is seen
    by two scans that know nothing of each other's order.
    """
    moved = 0
    for offset in range(0, len(fingerprinted), _WRITE_CHUNK):
        group = fingerprinted[offset : offset + _WRITE_CHUNK]
        values = sorted({value for value, _ in group})
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT content_fingerprint, MIN(created_at) AS first_seen FROM media_items "
                "WHERE root_id = %s AND content_fingerprint IN (" + ", ".join(["%s"] * len(values)) + ") "
                "AND (deleted_at IS NOT NULL OR last_seen_scan_id IS NULL OR last_seen_scan_id <> %s) "
                "GROUP BY content_fingerprint",
                (root_id, *values, scan_id),
            )
            earlier = {str(row["content_fingerprint"]): row["first_seen"] for row in cursor.fetchall()}
        changes = [(earlier[value], item_id, earlier[value]) for value, item_id in group if value in earlier]
        if not changes:
            continue

        def write(cursor: Any, changes: list[tuple[Any, int, Any]] = changes) -> None:
            nonlocal moved
            for change in changes:
                # Only ever backwards: the date a file was first met does not get later.
                cursor.execute("UPDATE media_items SET created_at = %s WHERE id = %s AND created_at > %s", change)
                moved += int(cursor.rowcount)

        in_transaction(connection, write)
    return moved


def _start_scan(connection: Any, root_id: int, metadata_enabled: bool) -> int:
    """Called with the lock of the source held, so a scan still said to be running was cut off with its process."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE catalog_scans
            SET status = 'cancelled', error_text = 'Przerwany razem z usługą', finished_at = CURRENT_TIMESTAMP(6)
            WHERE root_id = %s AND status = 'running'
            """,
            (root_id,),
        )
        cursor.execute(
            "INSERT INTO catalog_scans (root_id, metadata_enabled) VALUES (%s, %s)",
            (root_id, int(metadata_enabled)),
        )
        return int(cursor.lastrowid)


def _finish_scan(connection: Any, scan_id: int, report: dict[str, Any], root_id: int) -> None:
    connection.begin()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE media_items
                SET catalog_status = 'missing',
                    deleted_at = COALESCE(deleted_at, CURRENT_TIMESTAMP(6)),
                    last_error = NULL
                WHERE root_id = %s
                  AND (last_seen_scan_id IS NULL OR last_seen_scan_id <> %s)
                  AND deleted_at IS NULL
                """,
                (root_id, scan_id),
            )
            report["missing"] = int(cursor.rowcount)
            cursor.execute(
                """
                UPDATE media_directories
                SET deleted_at = COALESCE(deleted_at, CURRENT_TIMESTAMP(6)),
                    preview_media_item_id = NULL
                WHERE root_id = %s
                  AND (last_seen_scan_id IS NULL OR last_seen_scan_id <> %s)
                  AND deleted_at IS NULL
                """,
                (root_id, scan_id),
            )
            cursor.execute(
                """
                UPDATE catalog_scans
                SET status = 'completed',
                    discovered_count = %s,
                    new_count = %s,
                    updated_count = %s,
                    unchanged_count = %s,
                    missing_count = %s,
                    error_count = %s,
                    error_text = %s,
                    finished_at = CURRENT_TIMESTAMP(6)
                WHERE id = %s AND status = 'running'
                """,
                (
                    report["discovered"],
                    report["new"],
                    report["updated"],
                    report["unchanged"],
                    report["missing"],
                    report["skipped"],
                    _notes(report),
                    scan_id,
                ),
            )
            if cursor.rowcount != 1:
                raise CatalogError("Stan skanu zmienił się w trakcie pracy")
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def _notes(report: dict[str, Any], failure: str | None = None) -> str | None:
    """What the panel shows under a scan: a line for each thing, a sentence and, after a tab, what it is about."""
    lines = [failure] if failure else []
    if failure is None and report["moved"]:
        lines.append(f"Rozpoznane pod nową nazwą\t{report['moved']}")
    if failure is None:
        lines += [f"Ta sama zawartość w kilku plikach, więc oceny zostają przy dawnym wpisie\t{_shown(path)}" for path in report["unclear_examples"][:5]]
    lines += report["skipped_examples"][:10]
    return "\n".join(lines)[:4000] or None


def _fail_scan(connection: Any, scan_id: int, report: dict[str, Any], error: str, status: str = "failed") -> None:
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE catalog_scans
                SET status = %s,
                    discovered_count = %s,
                    new_count = %s,
                    updated_count = %s,
                    unchanged_count = %s,
                    error_count = %s,
                    error_text = %s,
                    finished_at = CURRENT_TIMESTAMP(6)
                WHERE id = %s AND status = 'running'
                """,
                (
                    status,
                    report["discovered"],
                    report["new"],
                    report["updated"],
                    report["unchanged"],
                    report["skipped"],
                    _notes(report, error),
                    scan_id,
                ),
            )
    except pymysql.MySQLError:
        pass


class _Tally:
    """What every folder holds, with everything below it, and the picture it is shown by."""

    def __init__(self, root_slug: str) -> None:
        self.root_slug = root_slug
        self.seen: set[bytes] = set()
        self.direct: Counter[bytes] = Counter()
        self.descendants: Counter[bytes] = Counter()
        self.sizes: Counter[bytes] = Counter()
        self.previews: dict[bytes, tuple[int, bytes]] = {}

    def add(self, relative_path: str, path_hash: bytes, media_kind: str, size_bytes: int) -> None:
        self.seen.add(path_hash)
        priority = {"image": 0, "video": 1, "audio": 2, "other": 3}[media_kind]
        folders = _directory_ancestors(self.root_slug, relative_path.rpartition("/")[0])
        self.direct[folders[-1]] += 1
        for folder in folders:
            self.descendants[folder] += 1
            self.sizes[folder] += size_bytes
            shown = self.previews.get(folder)
            if shown is None or priority < shown[0]:
                self.previews[folder] = (priority, path_hash)


def _below(relative_path: str, folders: set[str]) -> bool:
    while relative_path:
        if relative_path in folders:
            return True
        relative_path = relative_path.rpartition("/")[0]
    return False


def _folder_rows(connection: Any, root_id: int) -> list[dict[str, Any]]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT id, relative_path, path_hash, deleted_at IS NULL AS is_active FROM media_directories WHERE root_id = %s", (root_id,))
        return list(cursor.fetchall())


def _lost(item: ExistingItem) -> Lost:
    return Lost(item.id, item.relative_path, not item.deleted, item.title)


def _recognise_moved(
    root_path: Path, existing: dict[bytes, ExistingItem], seen: set[bytes], candidates: list[DiscoveredFile]
) -> tuple[list[tuple[ExistingItem, DiscoveredFile]], list[DiscoveredFile]]:
    """The new files that are old ones elsewhere, and those that could be any of several."""
    gone = {item.id: item for path_hash, item in existing.items() if path_hash not in seen and item.fingerprint and item.media_kind in {"audio", "video"}}
    lost: dict[Content, list[Lost]] = defaultdict(list)
    for item in gone.values():
        lost[(str(item.fingerprint), item.size_bytes or 0, item.media_kind)].append(_lost(item))
    wanted = {(size, kind) for _, size, kind in lost}
    found: dict[Content, list[DiscoveredFile]] = defaultdict(list)
    for candidate in candidates:
        if (candidate.size_bytes, candidate.media_kind) in wanted:
            fingerprint = fingerprint_file(root_path.joinpath(*candidate.relative_path.split("/")), candidate.size_bytes)
            if fingerprint is not None:
                found[(fingerprint, candidate.size_bytes, candidate.media_kind)].append(candidate)
    pairs, unclear = pair(lost, found)
    return [(gone[row.id], candidate) for row, candidate in pairs], unclear


def _move(connection: Any, root_id: int, scan_id: int, root_slug: str, existing: dict[bytes, ExistingItem], seen: set[bytes],
          moved: list[tuple[ExistingItem, DiscoveredFile]], directories: dict[bytes, DiscoveredDirectory], read_again: set[bytes]) -> None:
    """Rows take their new places. A folder does too, when all its files went to one new folder: guest links and queues name it by its number."""
    places = {item.id: candidate.relative_path for item, candidate in moved}
    left = [
        (item.relative_path, places.get(item.id)) for path_hash, item in existing.items()
        if path_hash not in seen and not item.deleted and item.media_kind in {"audio", "video"}
    ]
    rows = _folder_rows(connection, root_id)
    known = {bytes(row["path_hash"]) for row in rows}
    renamed = moved_folders(left)
    folders = []
    for row in rows:
        target = renamed.get(str(row["relative_path"])) if row["is_active"] and bytes(row["path_hash"]) not in directories else None
        if target is not None and _path_hash(root_slug, target) not in known:
            folders.append((target, _path_hash(root_slug, target), int(row["id"])))
    changes = [
        (_lost(item), Place(
            root_id, candidate.relative_path, candidate.path_hash, candidate.directory_hash, candidate.mime_type,
            candidate.file_extension, candidate.mtime_ns, scan_id,
            candidate.fallback_title[:512] if _lost(item).is_named_after_its_file and (item.media_kind == "video" or candidate.path_hash in read_again) else None))
        for item, candidate in moved
    ]
    finished = [(metadata_job_key(item.id, candidate.mtime_ns, item.media_kind),) for item, candidate in moved if candidate.path_hash in read_again]

    def write(cursor: Any) -> None:
        for offset in range(0, len(changes), _WRITE_CHUNK):
            move_items(cursor, changes[offset : offset + _WRITE_CHUNK])
        if finished:
            cursor.executemany("DELETE FROM background_jobs WHERE job_type = 'metadata' AND job_key = %s AND status IN ('done', 'failed')", finished)
        if folders:
            cursor.executemany("UPDATE media_directories SET relative_path = %s, path_hash = %s WHERE id = %s", folders)

    in_transaction(connection, write)


def scan_catalog(
    *,
    database: DatabaseConfig,
    root_slug: str,
    root_path: Path,
    root_kind: str,
    apply: bool = False,
    metadata_enabled: bool = False,
    batch_size: int = 500,
    allow_mass_missing: bool = False,
    fingerprint_limit: int = 2000,
) -> dict[str, Any]:
    if root_kind not in _ROOT_KINDS:
        raise CatalogError("Nieznany rodzaj źródła", str(root_kind))
    if not 10 <= batch_size <= 5000:
        raise CatalogError("Porcja musi mieścić się w zakresie 10..5000")

    started = time.monotonic()
    report: dict[str, Any] = {
        "root": root_slug,
        "kind": root_kind,
        "mode": "apply" if apply else "dry-run",
        "status": "running",
        "scan_id": None,
        "discovered": 0,
        "new": 0,
        "updated": 0,
        "unchanged": 0,
        "missing": 0,
        # Known files under a new name or in a new folder: they keep their ratings and places.
        "moved": 0,
        "moved_examples": [],
        "unclear": 0,
        "unclear_examples": [],
        # Stepped over without ending the scan: what vanished mid-run, could not be
        # read or has a name the database cannot store. Listed so it can be found.
        "skipped": 0,
        "skipped_examples": [],
        "metadata_jobs": 0,
        "named_facts": 0,
        "fingerprints": 0,
        "directories": 0,
        "images": 0,
        "auxiliary": 0,
    }
    lock = lock_name(database, f"catalog:{root_slug}")
    locked = False
    scan_id: int | None = None

    try:
        with _connect(database) as connection:
            _validate_schema(connection, database.name)
            if apply:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT GET_LOCK(%s, 0) AS acquired", (lock,))
                    row = cursor.fetchone()
                if not row or int(row["acquired"] or 0) != 1:
                    raise CatalogError("Skan tej biblioteki już trwa", root_slug)
                locked = True
            try:
                root_id = _find_root(connection, root_slug)
                if apply:
                    if root_id is not None:
                        # Before the folder is looked at: a disk that is away has to be said in the panel too.
                        scan_id = report["scan_id"] = _start_scan(connection, root_id, metadata_enabled)
                    root_id = _register_root(connection, root_slug, _canonical_root(root_path), root_kind)
                    if scan_id is None:
                        scan_id = report["scan_id"] = _start_scan(connection, root_id, metadata_enabled)

                existing = _load_existing(connection, root_id)
                sizes = {(item.size_bytes, item.media_kind) for item in existing.values() if item.fingerprint}
                tally = _Tally(root_slug)
                directories: dict[bytes, DiscoveredDirectory] = {}
                unread: set[str] = set()
                perhaps_moved: list[DiscoveredFile] = []
                upserts: list[tuple[Any, ...]] = []
                unchanged: list[tuple[int, int]] = []
                metadata_hashes: list[bytes] = []

                def store(candidate: DiscoveredFile) -> None:
                    upserts.append(
                        (
                            root_id,
                            candidate.relative_path,
                            candidate.path_hash,
                            candidate.directory_hash,
                            candidate.media_kind,
                            candidate.mime_type,
                            candidate.file_extension,
                            candidate.fallback_title,
                            None,
                            None,
                            None,
                            candidate.size_bytes,
                            candidate.mtime_ns,
                            None,
                            "ready",
                            scan_id,
                            None,
                        )
                    )

                for entry in discover_catalog(root_slug, root_path, root_kind):
                    if isinstance(entry, DiscoveredDirectory):
                        directories[entry.path_hash] = entry
                        continue
                    if isinstance(entry, SkippedEntry):
                        report["skipped"] += 1
                        if entry.unread is not None:
                            unread.add(entry.unread)
                        if len(report["skipped_examples"]) < 20:
                            report["skipped_examples"].append(f"{entry.reason}\t{entry.where}")
                        LOGGER.warning(
                            "catalog entry skipped",
                            extra={"event": "catalog_entry_skipped", "root": root_slug, "reason": entry.reason, "where": entry.where},
                        )
                        continue

                    candidate = entry
                    report["discovered"] += 1
                    if candidate.media_kind == "image":
                        report["images"] += 1
                    elif candidate.media_kind == "other":
                        report["auxiliary"] += 1
                    tally.add(candidate.relative_path, candidate.path_hash, candidate.media_kind, candidate.size_bytes)

                    old = existing.get(candidate.path_hash)
                    classification = classify_item(old, candidate, metadata_enabled=metadata_enabled)
                    report[classification] += 1
                    playable = candidate.media_kind in {"audio", "video"}
                    if classification != "unchanged" and metadata_enabled and playable:
                        metadata_hashes.append(candidate.path_hash)
                    if old is None and playable and (candidate.size_bytes, candidate.media_kind) in sizes:
                        perhaps_moved.append(candidate)
                        continue
                    if not apply:
                        continue
                    if classification == "unchanged":
                        if old is None or scan_id is None:
                            raise CatalogError("Skan się nie udał", "classification")
                        unchanged.append((scan_id, old.id))
                    else:
                        store(candidate)
                    if len(upserts) + len(unchanged) >= batch_size:
                        _flush(connection, upserts, unchanged)

                if unread and root_id is not None:
                    for path_hash, item in existing.items():
                        if path_hash not in tally.seen and not item.deleted and _below(item.relative_path, unread):
                            tally.add(item.relative_path, path_hash, item.media_kind, item.size_bytes or 0)
                            unchanged.append((scan_id or 0, item.id))
                    for row in _folder_rows(connection, root_id):
                        if row["is_active"] and _below(str(row["relative_path"]), unread):
                            directories.setdefault(bytes(row["path_hash"]), _directory(root_slug, str(row["relative_path"])))

                moved, unclear = _recognise_moved(_canonical_root(root_path), existing, tally.seen, perhaps_moved)
                report["moved"] = len(moved)
                report["new"] -= len(moved)
                report["moved_examples"] = [f"{item.relative_path} -> {candidate.relative_path}" for item, candidate in moved[:20]]
                report["unclear"] = len(unclear)
                report["unclear_examples"] = [candidate.relative_path for candidate in unclear[:20]]
                # What is inside has not changed, so the tags are known, unless the title only repeats the old name of the file.
                known = {candidate.path_hash for item, candidate in moved if classify_item(
                    replace(item, deleted=False, directory_hash=candidate.directory_hash, mtime_ns=candidate.mtime_ns,
                            catalog_status="ready" if item.catalog_status == "missing" else item.catalog_status),
                    candidate, metadata_enabled=metadata_enabled) == "unchanged" and not (item.media_kind == "audio" and _lost(item).is_named_after_its_file)}
                metadata_hashes = [path_hash for path_hash in metadata_hashes if path_hash not in known]

                report["directories"] = len(directories)
                elsewhere = {item.id for item, _ in moved}
                active_items = sum(1 for item in existing.values() if not item.deleted)
                potential_missing = sum(
                    1 for path_hash, item in existing.items()
                    if not item.deleted and path_hash not in tally.seen and item.id not in elsewhere
                )
                report["metadata_jobs"] = len(set(metadata_hashes))
                if apply:
                    if scan_id is None or root_id is None:
                        raise CatalogError("Skan się nie udał", "scan state")
                    _flush(connection, upserts, unchanged)
                    _ensure_safe_missing(
                        active_items,
                        potential_missing,
                        allow_mass_missing=allow_mass_missing,
                    )
                    if moved:
                        _move(connection, root_id, scan_id, root_slug, existing, tally.seen, moved, directories, set(metadata_hashes))
                        LOGGER.info(
                            "catalog files recognised under a new path",
                            extra={"event": "catalog_files_moved", "root": root_slug, "files": len(moved)},
                        )
                    placed = {candidate.path_hash for _, candidate in moved}
                    for candidate in perhaps_moved:
                        if candidate.path_hash not in placed:
                            store(candidate)
                    _flush(connection, upserts, unchanged)
                    _upsert_directories(
                        connection,
                        root_id=root_id,
                        scan_id=scan_id,
                        directories=directories,
                        direct_counts=tally.direct,
                        descendant_counts=tally.descendants,
                        total_sizes=tally.sizes,
                        preview_candidates=tally.previews,
                    )
                    report["named_facts"] = _apply_name_derived_fields(connection, root_id, root_slug)
                    _apply_mime_types(connection, root_id)
                    report["fingerprints"] = _apply_fingerprints(
                        connection, root_id, root_path.resolve(strict=True), fingerprint_limit, scan_id
                    )
                    if metadata_enabled:
                        report["metadata_jobs"] = enqueue_metadata_jobs(
                            connection,
                            root_id=root_id,
                            path_hashes=metadata_hashes,
                        )
                    _finish_scan(connection, scan_id, report, root_id)
                    report["status"] = "completed"
                else:
                    report["missing"] = potential_missing
                    report["status"] = "analyzed"
            except KeyboardInterrupt:
                if scan_id is not None:
                    _fail_scan(connection, scan_id, report, "Przerwany ręcznie", status="cancelled")
                raise
            except Exception as exc:
                if scan_id is not None:
                    _fail_scan(connection, scan_id, report, exc.note if isinstance(exc, CatalogError) else f"Skan się nie udał\t{exc}")
                raise
            finally:
                if locked:
                    try:
                        with connection.cursor() as cursor:
                            cursor.execute("SELECT RELEASE_LOCK(%s)", (lock,))
                    except pymysql.MySQLError:
                        pass
    except CatalogError:
        raise
    except pymysql.MySQLError as exc:
        raise CatalogError("Baza odrzuciła zapis skanu", str(exc)) from exc
    except OSError as exc:
        raise CatalogError("Nie udało się odczytać plików tej biblioteki", str(exc)) from exc
    finally:
        report["elapsed_ms"] = round((time.monotonic() - started) * 1000)

    return report
