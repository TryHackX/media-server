"""New files are in the library a few minutes after they were copied, and not after the night.

The system tells of every change in the folders of a source, which wakes no sleeping disk. What changed is scanned once it has been left alone
for a while, and only that part of the source. Of a folder on another computer the system may know nothing, so there the folders
themselves are looked at four times an hour.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

import pymysql

from .catalog import (
    CatalogBusyError,
    CatalogError,
    Part,
    is_of_interest,
    leads_elsewhere,
    never_scanned,
    path_hash_of,
    scan_catalog,
)
from .config import AppConfig
from .database import connect_rows
from .jobs import Jobs
from .metadata_worker import run_metadata_worker
from .probe import ffprobe_for

LOGGER = logging.getLogger("media_server.watch")

SWITCH = "library_watch"
MINUTES = "library_watch_minutes"
_TICK_SECONDS = 20.0
_POLL_SECONDS = 15 * 60.0
# A source whose disk is away, or whose watch broke, is tried again after this long.
_AGAIN_SECONDS = 60.0
_SILENCE_SECONDS = 6 * 3600.0
# Past so many places at once the whole source is scanned, which is no more work.
_MANY_PLACES = 200
# A file somebody holds open for writing is waited for, but not for ever: what cannot be read, the scan says itself.
_HELD_FOR_SECONDS = 6 * 3600.0
_NETWORK_FILE_SYSTEMS = frozenset({"cifs", "smb3", "smbfs", "nfs", "nfs4", "fuse.sshfs", "9p", "davfs", "fuse.rclone", "ncpfs"})


@dataclass(slots=True)
class _Touched:
    first: float
    last: float
    # Its size and date when it was looked at the last time.
    seen: tuple[int, int] | None = None


@dataclass(slots=True)
class Waiting:
    """Places in a source where something has changed, until each has been left alone for ``quiet`` seconds."""

    root: Path
    quiet: float
    places: dict[str, _Touched] = field(default_factory=dict)

    def touch(self, relative_path: str, now: float) -> None:
        place = self.places.setdefault(relative_path, _Touched(now, now))
        place.last = now

    def due(self, now: float) -> list[str]:
        """What may be scanned now. A folder and what is in it wait for one another: a film being copied into a new folder is not taken by halves."""
        groups: dict[str, list[str]] = {}
        for path in list(self.places):
            above = path
            top = path
            while above := above.rpartition("/")[0]:
                if above in self.places:
                    top = above
            groups.setdefault(top, []).append(path)
        return [path for group in groups.values() if all(self._settled(path, now) for path in group) for path in group]

    def _settled(self, path: str, now: float) -> bool:
        place = self.places[path]
        if now - place.last < self.quiet:
            return False
        file = self.root / path
        try:
            found = file.stat()
            if not file.is_file():
                return True
            with file.open("rb"):
                pass
        except FileNotFoundError:
            return True
        except OSError:
            return now - place.first > _HELD_FOR_SECONDS
        before, place.seen = place.seen, (found.st_size, found.st_mtime_ns)
        return before == place.seen

    def take(self, paths: Iterable[str]) -> Part | None:
        """The part of the source these places are in; None is all of it."""
        whole: set[str] = set()
        folders: set[str] = set()
        for path in paths:
            self.places.pop(path, None)
            place = self.root / path
            if place.is_dir():
                whole.add(path)
                continue
            folders.add(path.rpartition("/")[0])
            if not place.exists():
                # It may have been a folder: what the catalogue has below it is gone as well.
                whole.add(path)
        if "" in whole or len(whole) + len(folders) > _MANY_PLACES:
            return None
        return Part(frozenset(whole), frozenset(folders))


def lies_elsewhere(path: Path) -> bool:
    """Whether the folder is on another computer, of whose changes this system may hear nothing."""
    if os.name == "nt":
        drive = path.resolve().drive
        return drive.startswith("\\\\") or ctypes.windll.kernel32.GetDriveTypeW(f"{drive}\\") == 4
    try:
        mounts = [line.split() for line in Path("/proc/mounts").read_text(encoding="utf-8", errors="replace").splitlines()]
    except OSError:
        return False
    inside = [(place, kind) for _device, place, kind, *_rest in mounts if path.resolve().is_relative_to(place.replace("\\040", " "))]
    return bool(inside) and max(inside, key=lambda mount: len(mount[0]))[1] in _NETWORK_FILE_SYSTEMS


@dataclass(frozen=True, slots=True)
class Folder:
    date: int
    folders: tuple[str, ...]
    files: frozenset[str]


def listed(root: Path, before: dict[str, Folder]) -> dict[str, Folder]:
    """Every folder of a source with what lies in it. The date of a folder changes when something in it comes, goes or is renamed, so one with the date it had ``before`` is not opened again."""
    found: dict[str, Folder] = {}
    pending = [""]
    while pending:
        path = pending.pop()
        try:
            date = (root / path).stat().st_mtime_ns
            known = before.get(path)
            if known is None or known.date != date:
                with os.scandir(root / path) as listing:
                    entries = [entry for entry in listing if not leads_elsewhere(entry)]
                    folders = tuple(entry.name for entry in entries if entry.is_dir(follow_symlinks=False))
                known = Folder(date, folders, frozenset(entry.name for entry in entries) - set(folders))
        except OSError:
            if path == "":
                raise
            continue
        found[path] = known
        pending += [f"{path}/{name}".lstrip("/") for name in known.folders]
    return found


def differences(before: dict[str, Folder], now: dict[str, Folder]) -> set[str]:
    places = before.keys() ^ now.keys()
    for path in before.keys() & now.keys():
        places |= {f"{path}/{name}".lstrip("/") for name in before[path].files ^ now[path].files}
    return places


def known_places(config: AppConfig, slug: str, paths: list[str]) -> set[str]:
    """Those of the paths that the catalogue has, as a file or as a folder."""
    hashes = {path_hash_of(slug, path): path for path in paths}
    found: set[str] = set()
    with connect_rows(config.database) as connection, connection.cursor() as cursor:
        for table in ("media_items", "media_directories"):
            cursor.execute(
                f"SELECT things.path_hash FROM {table} things INNER JOIN media_roots mr ON mr.id = things.root_id"
                f" WHERE mr.slug = %s AND things.deleted_at IS NULL AND things.path_hash IN ({', '.join(['%s'] * len(hashes))})",
                (slug, *hashes),
            )
            found |= {hashes[bytes(row["path_hash"])] for row in cursor.fetchall()}
    return found


def read_settings(config: AppConfig) -> tuple[bool, float, dict[str, str]]:
    """Whether the panel wants it, how long a change is left alone (seconds), and the kinds of the sources that are in use."""
    with connect_rows(config.database) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT setting_key, setting_value FROM app_settings WHERE setting_key IN (%s, %s)", (SWITCH, MINUTES))
        said = {str(row["setting_key"]): str(row["setting_value"]) for row in cursor.fetchall()}
        cursor.execute("SELECT slug, media_kind FROM media_roots WHERE is_enabled = 1")
        kinds = {str(row["slug"]): str(row["media_kind"]) for row in cursor.fetchall()}
    minutes = said.get(MINUTES, "3")
    return said.get(SWITCH, "1") != "0", 60.0 * min(60, max(1, int(minutes) if minutes.isdigit() else 3)), kinds


class LibraryWatch:
    """Watches every source while the panel wants it."""

    def __init__(self, config: AppConfig, jobs: Jobs, *, tick: float = _TICK_SECONDS, poll: float = _POLL_SECONDS,
                 settings: Callable[[AppConfig], tuple[bool, float, dict[str, str]]] = read_settings) -> None:
        self.config = config
        self.jobs = jobs
        self.tick = tick
        self.poll = poll
        self.settings = settings
        # For the panel: `listening`, `polling`, `away`.
        self.states: dict[str, str] = {}

    async def run(self) -> None:
        waiting: dict[str, Waiting] = {}
        ears: dict[str, asyncio.Task[None]] = {}
        try:
            while True:
                try:
                    wanted, quiet, kinds = await asyncio.to_thread(self.settings, self.config)
                except pymysql.MySQLError:
                    # A database that is away says nothing about what the panel wants: everything goes on as it was.
                    await asyncio.sleep(self.tick)
                    continue
                for slug, root in self.config.roots.items():
                    if wanted and slug in kinds:
                        waiting.setdefault(slug, Waiting(root, quiet)).quiet = quiet
                        if slug not in ears or ears[slug].done():
                            ears[slug] = asyncio.create_task(self._hear(slug, root, waiting[slug]), name=f"library-watch:{slug}")
                    elif slug in ears:
                        # Nothing holds the disk any more, so it can be unplugged.
                        ears.pop(slug).cancel()
                        waiting.pop(slug, None)
                        self.states.pop(slug, None)
                for slug, places in waiting.items():
                    await self._scan(slug, kinds.get(slug, ""), places)
                await asyncio.sleep(self.tick)
        finally:
            for ear in ears.values():
                ear.cancel()
            await asyncio.gather(*ears.values(), return_exceptions=True)

    async def _scan(self, slug: str, kind: str, places: Waiting) -> None:
        if not places.places or f"catalog-scan:{slug}" in self.jobs.running:
            return
        due = await asyncio.to_thread(places.due, time.monotonic())
        # What went away without the catalogue ever knowing it (a download under its working name) is nobody's loss.
        gone = [path for path in due if not (places.root / path).exists()]
        if gone:
            for path in set(gone) - await asyncio.to_thread(known_places, self.config, slug, gone):
                due.remove(path)
                places.places.pop(path, None)
        if not due:
            return
        part = await asyncio.to_thread(places.take, due)

        def work() -> None:
            try:
                report = scan_catalog(
                    database=self.config.database, root_slug=slug, root_path=places.root, root_kind=kind,
                    apply=True, metadata_enabled=True, part=part,
                )
            except CatalogBusyError:
                for path in due:
                    places.touch(path, time.monotonic())
                return
            except CatalogError as error:
                # Said in the panel, in the row of the scan. The night looks at the whole source anyway.
                LOGGER.warning("library change not scanned", extra={"event": "library_watch_scan_failed", "root": slug, "error": str(error)})
                return
            if report["metadata_jobs"]:
                run_metadata_worker(database=self.config.database, roots=self.config.roots, limit=int(report["metadata_jobs"]) + 50,
                                    timeout_seconds=30.0, ffprobe_path=ffprobe_for(self.config.stereo.ffmpeg_path))

        self.jobs.start(f"catalog-scan:{slug}", work, root=slug)

    async def _hear(self, slug: str, root: Path, places: Waiting) -> None:
        while True:
            try:
                if not await asyncio.to_thread(root.is_dir):
                    self.states[slug] = "away"
                elif await asyncio.to_thread(lies_elsewhere, root):
                    await self._look(slug, root, places)
                else:
                    await self._listen(slug, root, places)
            except OSError as error:
                LOGGER.warning("library watch broke", extra={"event": "library_watch_broke", "root": slug, "error": str(error)})
                self.states[slug] = "away"
            await asyncio.sleep(min(_AGAIN_SECONDS, self.poll))

    async def _listen(self, slug: str, root: Path, places: Waiting) -> None:
        """Until the system has said nothing for hours: a disk that was unplugged and came back is silent too, and is listened to anew."""
        from watchfiles import Change, awatch

        base = await asyncio.to_thread(root.resolve)
        self.states[slug] = "listening"
        try:
            async for changes in awatch(base, watch_filter=None, debounce=2000, step=200, rust_timeout=int(_SILENCE_SECONDS * 1000),
                                        yield_on_timeout=True, ignore_permission_denied=True):
                if not changes:
                    return
                now = time.monotonic()
                for change, path in changes:
                    changed = Path(path)
                    if not changed.is_relative_to(base) or changed == base:
                        continue
                    relative = changed.relative_to(base).as_posix()
                    if never_scanned(relative, at_drive=base.parent == base):
                        continue
                    is_folder = changed.is_dir()
                    # Whatever is done in a folder changes the folder's own date too, and says nothing new.
                    if change is Change.modified and is_folder:
                        continue
                    if is_folder or change is Change.deleted or is_of_interest(changed.name):
                        places.touch(relative, now)
        except (OSError, RuntimeError) as error:
            if not await asyncio.to_thread(root.is_dir):
                raise OSError(str(error)) from error
            # The system has no more room for watches (fs.inotify.max_user_watches), but a folder can still be looked into.
            LOGGER.warning("library watch refused", extra={"event": "library_watch_refused", "root": slug, "error": str(error)})
            await self._look(slug, root, places)

    async def _look(self, slug: str, root: Path, places: Waiting) -> None:
        known = await asyncio.to_thread(listed, root, {})
        self.states[slug] = "polling"
        while True:
            await asyncio.sleep(self.poll)
            found = await asyncio.to_thread(listed, root, known)
            for path in differences(known, found):
                if not never_scanned(path, at_drive=False) and (path in found or path in known or is_of_interest(path)):
                    places.touch(path, time.monotonic())
            known = found
