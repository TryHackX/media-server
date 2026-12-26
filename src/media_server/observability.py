from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .texts import Sentence

_EXTRA_FIELDS = (
    "event",
    "method",
    "route",
    "status",
    "duration_ms",
    "transfer_kind",
    "outcome",
    "bytes_streamed",
    # What went wrong, and with what: a failed scan's root and error, a failed subtitle track's film (relative to its
    # root), track, codec, state and reason.
    "root",
    "path",
    "track",
    "codec",
    "state",
    "reason",
    "error",
    # What the service reads the disks at (priority.py), logged when it starts.
    "io_priority",
    # Which title lookup failed and when it is tried again; which FFmpeg would
    # not stop; how many files a scan recognised under a new path.
    "lookup",
    "retry_seconds",
    "pid",
    "files",
)


# What stands after the name of a route is a token: a key that opens a file for anybody who can read the log.
_TOKEN_ROUTE = re.compile(r"(/v1/[^/]+/).+", re.DOTALL)


def sanitize_route(path: str) -> str:
    return _TOKEN_ROUTE.sub(r"\1{token}", path)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field_name in _EXTRA_FIELDS:
            value = getattr(record, field_name, None)
            if value is not None:
                payload[field_name] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def default_log_dir(config_path: Path) -> Path:
    configured = os.environ.get("MEDIA_SERVER_LOG_DIR")
    if configured:
        selected = Path(configured).expanduser()
        if not selected.is_absolute():
            raise ValueError(Sentence("MEDIA_SERVER_LOG_DIR musi być pełną ścieżką", "MEDIA_SERVER_LOG_DIR must be a full path"))
        return selected.resolve()
    return (config_path.parent.parent / "logs").resolve()


def _worth_writing(record: logging.LogRecord) -> bool:
    """Everything but what asyncio says ninety times over whenever somebody jumps in a film and the stream they left is still being sent."""
    return record.msg != "socket.send() raised exception."


def configure_logging(
    log_dir: Path,
    *,
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 5,
) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "media-server.jsonl"
    formatter = JsonFormatter()

    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    rotating = RotatingFileHandler(
        log_path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    rotating.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.INFO)
    root.addHandler(stream)
    root.addHandler(rotating)
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(logger_name)
        logger.handlers.clear()
        logger.propagate = True
    logging.getLogger("asyncio").addFilter(_worth_writing)
    return log_path


@dataclass(slots=True)
class RuntimeMetrics:
    started_at_utc: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    started_monotonic: float = field(default_factory=time.monotonic)
    requests_total: int = 0
    responses_4xx: int = 0
    responses_5xx: int = 0
    transfers_started: int = 0
    transfers_completed: int = 0
    transfers_cancelled: int = 0
    transfers_failed: int = 0
    transfers_active: int = 0
    # Covers and stills: many, small, and no sign of anybody watching.
    thumbnails_sent: int = 0
    bytes_streamed: int = 0

    def record_request(self, status: int) -> None:
        self.requests_total += 1
        if 400 <= status < 500:
            self.responses_4xx += 1
        elif status >= 500:
            self.responses_5xx += 1

    def start_transfer(self) -> None:
        self.transfers_started += 1
        self.transfers_active += 1

    def add_bytes(self, count: int) -> None:
        """As they go out: a film counted when it ended put two hours into the minute somebody closed it."""
        self.bytes_streamed += count

    def finish_transfer(self, outcome: str) -> None:
        self.transfers_active = max(0, self.transfers_active - 1)
        if outcome == "completed":
            self.transfers_completed += 1
        elif outcome == "cancelled":
            self.transfers_cancelled += 1
        else:
            self.transfers_failed += 1

    def snapshot(self, *, max_concurrent_transfers: int) -> dict[str, int | float | str]:
        return {
            "started_at_utc": self.started_at_utc,
            "uptime_seconds": round(time.monotonic() - self.started_monotonic, 3),
            "requests_total": self.requests_total,
            "responses_4xx": self.responses_4xx,
            "responses_5xx": self.responses_5xx,
            "transfers_started": self.transfers_started,
            "transfers_completed": self.transfers_completed,
            "transfers_cancelled": self.transfers_cancelled,
            "transfers_failed": self.transfers_failed,
            "transfers_active": self.transfers_active,
            "thumbnails_sent": self.thumbnails_sent,
            "max_concurrent_transfers": max_concurrent_transfers,
            "bytes_streamed": self.bytes_streamed,
        }


@contextlib.contextmanager
def accounted(kind: str, metrics: RuntimeMetrics, *, thumbnail: bool = False) -> Iterator[Callable[[int], None]]:
    """Keep the books of one transfer: each part that went out is counted with what this gives, and how it ended goes to the log."""
    log = logging.getLogger("media_server.transfer")
    sent = 0
    outcome = "cancelled"

    def add(count: int) -> None:
        nonlocal sent
        sent += count
        metrics.add_bytes(count)

    if thumbnail:
        metrics.thumbnails_sent += 1
    else:
        metrics.start_transfer()
    try:
        yield add
        outcome = "completed"
    except (asyncio.CancelledError, GeneratorExit):
        raise
    except BaseException:
        # Raised on: the connection has to break off, or a player takes the break for the end.
        outcome = "failed"
        log.exception(f"{kind} transfer failed", extra={"event": "transfer_failed", "transfer_kind": kind, "bytes_streamed": sent})
        raise
    finally:
        if not thumbnail:
            metrics.finish_transfer(outcome)
        log.info(f"{kind} transfer finished", extra={"event": "transfer_finished", "transfer_kind": kind, "outcome": outcome, "bytes_streamed": sent})
