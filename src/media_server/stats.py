"""A record of what the server actually did, minute by minute.

``/health/status`` has always answered "right now": how many transfers are open,
how many bytes have gone out since the process started. That is the wrong tense
for most questions an operator has. "Was anything streaming at three in the
morning", "did the cache stop growing", "is today busier than last Tuesday" all
need yesterday's numbers, and yesterday's numbers were gone the moment the
service restarted.

So one line a minute goes to ``runtime/stats/history.jsonl``. It is deliberately
a file rather than a table: this is the service's own diary, it is written even
when the database is unreachable, and a week of it is about a megabyte.

Two details are worth stating outright.

**Samples carry deltas, not the running totals.** The counters in
:class:`RuntimeMetrics` reset when the process does, so a chart drawn from them
would show a cliff at every restart. The sampler subtracts the previous reading
and, when it sees the counters go *backwards*, treats that as a restart and
starts again from zero rather than emitting a negative minute.

**The cache is measured rarely.** Walking ~18 000 thumbnails takes seconds, and
doing it every minute would make the diary the most expensive thing the server
does. It is measured every ``CACHE_EVERY`` samples and carried forward in
between, which is honest at the resolution anybody reads it: a cache that grows
by megabytes an hour does not need a per-minute figure. A cache of more than
``BIG_CACHE_FILES`` files is measured once a day instead: the subtitle pictures
are a million files, and asking each of them its size every half hour was the
most disk work the server did while nobody was watching anything.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

# One line a minute for a week. Trimming happens well past that so a busy file
# is rewritten occasionally rather than on nearly every append.
RETENTION_SAMPLES = 7 * 24 * 60
TRIM_AT = int(RETENTION_SAMPLES * 1.5)

#: How many samples pass between two walks of the cache directories.
CACHE_EVERY = 30

#: A cache holding more files than this is walked once a day, not every half hour.
BIG_CACHE_FILES = 50_000
BIG_CACHE_EVERY = 24 * 60


def directory_size(path: Path | None) -> tuple[int, int]:
    """Bytes and file count under ``path``; zeros for anything unreadable.

    A cache directory is a cache: files disappear underneath the walk, and that
    is not an error worth failing a measurement over.

    Read with ``scandir``, whose entries already carry the size on Windows and
    cost one ``stat`` elsewhere — where ``os.walk`` followed by a ``stat`` per
    name asked the disk about every file twice.
    """
    if path is None:
        return (0, 0)
    total = 0
    files = 0
    pending = [os.fspath(path)]
    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as listing:
                for entry in listing:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return (total, files)


@dataclass(slots=True)
class StatsSampler:
    """Turns the live counters into a diary of one-minute differences."""

    path: Path
    caches: Mapping[str, Path | None] = field(default_factory=dict)
    interval_seconds: int = 60
    _previous: dict[str, int] = field(default_factory=dict, init=False)
    _cache_sizes: dict[str, dict[str, int]] = field(default_factory=dict, init=False)
    # The sample at which each cache is walked next (see BIG_CACHE_EVERY).
    _cache_due: dict[str, int] = field(default_factory=dict, init=False)
    _samples_taken: int = field(default=0, init=False)
    # How many lines the diary holds: counted once, then kept. None until then.
    _lines: int | None = field(default=None, init=False)

    def sample(self, snapshot: Mapping[str, object], *, now: datetime | None = None) -> dict[str, object]:
        """One row of the diary, from one reading of the counters."""
        counters = {
            "requests": int(snapshot.get("requests_total", 0) or 0),
            "transfers": int(snapshot.get("transfers_started", 0) or 0),
            "bytes": int(snapshot.get("bytes_streamed", 0) or 0),
            "errors": int(snapshot.get("responses_5xx", 0) or 0),
        }
        # A counter that went backwards means the process restarted between two
        # samples. The minute in between is unknowable, so it is reported as
        # nothing happening rather than as a spike or a negative.
        #
        # That alone never fired: the sampler lives and dies with the process
        # whose counters it reads, so it never sees them go backwards. What it
        # does see is its own first reading — and a diary that already has lines
        # in it then means the service was down in between. That row carries the
        # restart; a diary started from nothing (a fresh install) does not.
        if self._samples_taken == 0:
            restarted = self._diary_has_lines()
        else:
            restarted = bool(self._previous) and any(
                counters[name] < self._previous.get(name, 0) for name in counters
            )
        deltas = {
            name: 0 if restarted or not self._previous else max(0, value - self._previous.get(name, 0))
            for name, value in counters.items()
        }
        self._previous = counters
        for name, path in self.caches.items():
            if self._samples_taken < self._cache_due.get(name, 0):
                continue
            size, files = directory_size(path)
            self._cache_sizes[name] = {"bytes": size, "files": files}
            wait = BIG_CACHE_EVERY if files > BIG_CACHE_FILES else CACHE_EVERY
            self._cache_due[name] = self._samples_taken + wait
        self._samples_taken += 1
        return {
            "at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
            "active": int(snapshot.get("transfers_active", 0) or 0),
            "requests": deltas["requests"],
            "transfers": deltas["transfers"],
            "bytes": deltas["bytes"],
            "errors": deltas["errors"],
            "restarted": restarted,
            "cache": dict(self._cache_sizes),
        }

    def _diary_has_lines(self) -> bool:
        try:
            return self.path.stat().st_size > 0
        except OSError:
            return False

    def append(self, row: Mapping[str, object]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self._lines is None:
            self._lines = self._count_lines()
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        self._lines += 1
        # The count is kept in memory. Reading four megabytes of diary every
        # minute, to learn that it is not yet time to trim it, was all the
        # trimming cost.
        if self._lines > TRIM_AT:
            self._trim()

    def _count_lines(self) -> int:
        try:
            with self.path.open("rb") as handle:
                return sum(chunk.count(b"\n") for chunk in iter(lambda: handle.read(1 << 20), b""))
        except OSError:
            return 0

    def history(self, hours: int = 24, *, now: float | None = None) -> list[dict[str, object]]:
        """Samples from the last ``hours``, oldest first."""
        cutoff = (now if now is not None else time.time()) - max(1, hours) * 3600
        rows: list[dict[str, object]] = []
        for row in self._read():
            stamp = _timestamp(row.get("at"))
            if stamp is not None and stamp >= cutoff:
                rows.append(row)
        return rows

    def _read(self) -> Iterable[dict[str, object]]:
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict):
                        yield row
        except OSError:
            return

    def _trim(self) -> None:
        """Keep the file bounded without rewriting it on every append."""
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                lines = handle.readlines()
        except OSError:
            return
        if len(lines) <= TRIM_AT:
            self._lines = len(lines)
            return
        keep = lines[-RETENTION_SAMPLES:]
        temporary = self.path.with_suffix(".tmp")
        try:
            with temporary.open("w", encoding="utf-8") as handle:
                handle.writelines(keep)
            temporary.replace(self.path)
            self._lines = len(keep)
        except OSError:
            temporary.unlink(missing_ok=True)
            self._lines = len(lines)


def _timestamp(value: object) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def thinned(rows: list[dict[str, object]], most: int = 720) -> list[dict[str, object]]:
    """The series for a chart: neighbouring minutes joined until there are no more points than pixels.

    What is counted adds up, what is measured keeps its peak, and ``minutes``
    says how many went into a point. The cache sizes are not repeated in each.
    """
    size = -(-len(rows) // most) or 1
    return [
        {
            "at": group[0].get("at"),
            "minutes": len(group),
            "active": max(int(row.get("active", 0) or 0) for row in group),
            **{name: sum(int(row.get(name, 0) or 0) for row in group) for name in ("requests", "transfers", "bytes", "errors")},
            "restarted": any(row.get("restarted") is True for row in group),
        }
        for group in (rows[start : start + size] for start in range(0, len(rows), size))
    ]


def summarise(rows: list[dict[str, object]]) -> dict[str, object]:
    """Totals for the window, so the panel does not add up hundreds of rows."""
    return {
        "samples": len(rows),
        "bytes": sum(int(row.get("bytes", 0) or 0) for row in rows),
        "transfers": sum(int(row.get("transfers", 0) or 0) for row in rows),
        "requests": sum(int(row.get("requests", 0) or 0) for row in rows),
        "errors": sum(int(row.get("errors", 0) or 0) for row in rows),
        "peak_active": max((int(row.get("active", 0) or 0) for row in rows), default=0),
        "restarts": sum(1 for row in rows if row.get("restarted") is True),
    }
