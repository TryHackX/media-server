"""A file under a new name or in a new folder keeps its row, and with it everything people left on it.

The catalogue knows a file by its path. What is inside says that a file nobody finds any more and one
nobody has seen before are the same; only a pair with nothing to choose from is joined, because two
copies share their content and a wrong guess would mix up the ratings of two files.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

import pymysql

from .config import DatabaseConfig
from .database import connect_rows, in_transaction


class MovedError(RuntimeError):
    pass


Content = tuple[str, int, str]
Found = TypeVar("Found")


@dataclass(frozen=True, slots=True)
class Lost:
    """A row whose file is gone; ``active`` when it was still in the library until now."""

    id: int
    relative_path: str
    active: bool
    title: str | None = None

    @property
    def is_named_after_its_file(self) -> bool:
        return self.title is not None and self.title.casefold() == stem(self.relative_path)[:512].casefold()


@dataclass(frozen=True, slots=True)
class Place:
    """``title`` replaces the row's own; None keeps it."""

    root_id: int
    relative_path: str
    path_hash: bytes
    directory_hash: bytes
    mime_type: str | None
    file_extension: str
    mtime_ns: int
    scan_id: int | None
    title: str | None


def pair(lost: Mapping[Content, Sequence[Lost]], found: Mapping[Content, Sequence[Found]]) -> tuple[list[tuple[Lost, Found]], list[Found]]:
    """The unmistakable pairs, and the files that could be any of several."""
    pairs: list[tuple[Lost, Found]] = []
    unclear: list[Found] = []
    for content, files in found.items():
        rows = lost.get(content, ())
        # A row that went earlier belongs to an earlier change of name.
        rows = [row for row in rows if row.active] or list(rows)
        if len(rows) == 1 and len(files) == 1:
            pairs.append((rows[0], files[0]))
        elif rows:
            unclear.extend(files)
    return pairs, unclear


def moved_folders(files: Iterable[tuple[str, str | None]]) -> dict[str, str]:
    """Old folder to new, for each folder all of whose files (old path, new path or None) went to one place."""
    targets: dict[str, set[str]] = defaultdict(set)
    for old, new in files:
        folder, below = old.rpartition("/")[0], ""
        place = "" if new is None else f"/{new.rpartition('/')[0]}"
        while folder:
            targets[folder].add(place.removesuffix(below).strip("/") if place.endswith(below) else "")
            folder, _, name = folder.rpartition("/")
            below = f"/{name}{below}"
    moves = {folder: next(iter(places)) for folder, places in targets.items() if len(places) == 1 and "" not in places}
    taken = Counter(moves.values())
    return {folder: place for folder, place in moves.items() if taken[place] == 1}


def stem(relative_path: str) -> str:
    name = relative_path.rpartition("/")[2]
    return name.rpartition(".")[0] or name


def move_items(cursor: Any, moves: Iterable[tuple[Lost, Place]]) -> None:
    cursor.executemany(
        """
        UPDATE media_items
        SET root_id = %s, relative_path = %s, path_hash = %s, directory_hash = %s, mime_type = %s, file_extension = %s,
            title = COALESCE(%s, title), mtime_ns = %s, last_seen_scan_id = %s,
            catalog_status = IF(catalog_status = 'missing', 'ready', catalog_status),
            indexed_at = CURRENT_TIMESTAMP(6), deleted_at = NULL
        WHERE id = %s
        """,
        [
            (
                place.root_id, place.relative_path, place.path_hash, place.directory_hash, place.mime_type, place.file_extension,
                place.title, place.mtime_ns, place.scan_id, row.id,
            )
            for row, place in moves
        ],
    )


def _belongings(connection: Any, item_ids: Sequence[int]) -> set[int]:
    """Which of these files carry something a person left: every table that names one, beside what a scan fills in by itself."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT table_name AS name, column_name AS item FROM information_schema.key_column_usage
            WHERE table_schema = DATABASE() AND referenced_table_schema = DATABASE()
              AND referenced_table_name = 'media_items' AND table_name <> 'media_directories'
            """
        )
        tables = [(str(row["name"]), str(row["item"])) for row in cursor.fetchall()]
        carrying: set[int] = set()
        for offset in range(0, len(item_ids), 500):
            chunk = item_ids[offset : offset + 500]
            places = ", ".join(["%s"] * len(chunk))
            for table, column in tables:
                by_hand = " AND source = 'manual'" if table == "media_item_genres" else ""
                cursor.execute(f"SELECT DISTINCT `{column}` AS item FROM `{table}` WHERE `{column}` IN ({places}){by_hand}", tuple(chunk))
                carrying.update(int(row["item"]) for row in cursor.fetchall())
    return carrying


def join_earlier_moves(*, database: DatabaseConfig, apply: bool = False) -> dict[str, Any]:
    """
    Files whose name changed before scans recognised them, or whose library was taken off the list and added again.

    Their ratings and places lie under a row nobody sees. The new row goes, and the old one takes its
    place, only when nobody has left anything on the new one yet: the database deletes such things with it.
    """
    report: dict[str, Any] = {"mode": "apply" if apply else "dry-run", "joined": 0, "folders": [], "left_alone": []}
    moves: dict[tuple[str, str], int] = defaultdict(int)

    def folder(row: Mapping[str, Any]) -> str:
        return f"{row['slug']}/{str(row['relative_path']).rpartition('/')[0]}".rstrip("/")

    try:
        with connect_rows(database) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT mi.id, mi.root_id, mr.slug, mi.relative_path, mi.path_hash, mi.directory_hash, mi.mime_type, mi.file_extension,
                           mi.mtime_ns, mi.last_seen_scan_id, mi.size_bytes, mi.media_kind, mi.content_fingerprint, mi.title,
                           mi.deleted_at IS NULL AND mr.is_enabled = 1 AS is_here
                    FROM media_items mi
                    INNER JOIN media_roots mr ON mr.id = mi.root_id
                    WHERE mi.media_kind IN ('audio', 'video') AND mi.content_fingerprint IS NOT NULL
                    ORDER BY mr.slug, mi.relative_path
                    """
                )
                rows = cursor.fetchall()
            gone = [row for row in rows if not row["is_here"]]
            carrying = _belongings(connection, [int(row["id"]) for row in gone])
            by_id = {int(row["id"]): row for row in rows}
            lost: dict[Content, list[Lost]] = defaultdict(list)
            for row in gone:
                if int(row["id"]) in carrying:
                    lost[_content(row)].append(Lost(int(row["id"]), str(row["relative_path"]), False, row["title"]))
            here: dict[Content, list[Mapping[str, Any]]] = defaultdict(list)
            for row in rows:
                if row["is_here"] and _content(row) in lost:
                    here[_content(row)].append(row)
            pairs, unclear = pair(lost, here)
            occupied = _belongings(connection, [int(new["id"]) for _, new in pairs])
            report["left_alone"] += [{"file": f"{row['slug']}/{row['relative_path']}", "why": "ta sama zawartość w kilku plikach albo wpisach"} for row in unclear]
            for old, new in pairs:
                if int(new["id"]) in occupied:
                    report["left_alone"].append({"file": f"{new['slug']}/{new['relative_path']}", "why": "nowy wpis ma już własne oceny, odtworzenia albo poprawki"})
                    continue
                if apply and not _join(connection, old, new):
                    continue
                report["joined"] += 1
                moves[(folder(by_id[old.id]), folder(new))] += 1
    except pymysql.MySQLError as exc:
        raise MovedError(f"Baza odrzuciła łączenie wpisów: {exc}") from exc
    report["folders"] = [{"from": old, "to": new, "files": count} for (old, new), count in moves.items()]
    return report


def _content(row: Mapping[str, Any]) -> Content:
    return str(row["content_fingerprint"]), int(row["size_bytes"] or 0), str(row["media_kind"])


def _join(connection: Any, old: Lost, new: Mapping[str, Any]) -> bool:
    joined = False

    def write(cursor: Any) -> None:
        nonlocal joined
        new_id = int(new["id"])
        # The lock keeps a rating from landing on the new row between the look and the deletion.
        cursor.execute("SELECT id FROM media_items WHERE id IN (%s, %s) AND content_fingerprint = %s FOR UPDATE", (old.id, new_id, new["content_fingerprint"]))
        if len(cursor.fetchall()) != 2 or _belongings(connection, [new_id]):
            return
        cursor.execute("INSERT IGNORE INTO media_item_genres (media_item_id, genre_id, source) SELECT %s, genre_id, source FROM media_item_genres WHERE media_item_id = %s", (old.id, new_id))
        cursor.execute("UPDATE media_directories SET preview_media_item_id = %s WHERE preview_media_item_id = %s", (old.id, new_id))
        cursor.execute(
            "DELETE FROM background_jobs WHERE job_type = 'metadata' AND status = 'queued'"
            " AND CAST(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.media_item_id')) AS UNSIGNED) = %s", (new_id,))
        cursor.execute("DELETE FROM media_items WHERE id = %s", (new_id,))
        move_items(cursor, [(old, Place(
            int(new["root_id"]), str(new["relative_path"]), bytes(new["path_hash"]), bytes(new["directory_hash"]), new["mime_type"],
            str(new["file_extension"] or ""), int(new["mtime_ns"] or 0), new["last_seen_scan_id"],
            new["title"] if old.is_named_after_its_file else None))])
        joined = True

    in_transaction(connection, write)
    return joined
