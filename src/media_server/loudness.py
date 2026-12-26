"""How loud each track is, measured once, so that the player can play them alike.

A track whose tags say it (ReplayGain, R128) is believed and never opened. The
others FFmpeg listens to from end to end, one at a time, below everything else
the computer does, and for an hour a night: a large library takes many nights,
starting with what is played most.
"""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from typing import Any

from .config import AppConfig
from .database import connect_rows
from .paths import PathAccessError, resolve_item
from .security import GrantItem

# ReplayGain 2 brings every track to this level.
_LEVEL = -18.0
# What the filter says of silence, and of a track shorter than the time it takes to judge one.
_NOTHING_HEARD = -70.0
_MEASURED = re.compile(rb"Integrated loudness:\s+I:\s+(-?\d+(?:\.\d+)?|-?inf|nan) LUFS")
_TIMEOUT_SECONDS = 900
_BATCH = 200


def _gain(ffmpeg: str, path: Path) -> float | None:
    """What to add to this file, in dB; None when there is nothing to measure in it."""
    try:
        done = subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0", "-vn",
             "-af", "ebur128=framelog=verbose:dualmono=true", "-f", "null", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
        )
    except subprocess.TimeoutExpired:
        return None
    heard = _MEASURED.findall(done.stderr)
    loudness = float(heard[-1]) if done.returncode == 0 and heard else _NOTHING_HEARD
    return round(_LEVEL - loudness, 2) if _NOTHING_HEARD < loudness < 20 else None


def measure_loudness(config: AppConfig, *, minutes: float = 60) -> dict[str, Any]:
    """Measure what has not been, until the time is up."""
    ffmpeg = config.stereo.ffmpeg_path
    if ffmpeg is None:
        return {"measured": 0, "unreadable": 0, "remaining": None, "reason": "brak FFmpeg"}
    until = time.monotonic() + minutes * 60
    measured = unreadable = away = 0
    waiting = """FROM media_items mi
         INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
          LEFT JOIN media_play_totals mpt ON mpt.media_item_id = mi.id
         WHERE mi.media_kind = 'audio' AND mi.deleted_at IS NULL AND mi.catalog_status = 'ready'
           AND (mi.loudness_mtime_ns IS NULL OR mi.loudness_mtime_ns <> COALESCE(mi.mtime_ns, 0))
           AND JSON_EXTRACT(mi.metadata_json, '$.audio.gain') IS NULL"""
    with connect_rows(config.database) as connection, connection.cursor() as cursor:
        while time.monotonic() < until:
            cursor.execute(f"SELECT mi.id, mr.slug, mi.relative_path, mi.mtime_ns {waiting} ORDER BY COALESCE(mpt.play_count, 0) DESC, mi.id LIMIT %s OFFSET %s", (_BATCH, away))
            batch = cursor.fetchall()
            for row in batch:
                if time.monotonic() >= until:
                    break
                try:
                    path = resolve_item(GrantItem(root=row["slug"], path=row["relative_path"]), config.roots).path
                except PathAccessError:
                    # A disk that is away tonight, or a file the next scan will miss: asked about again another night.
                    away += 1
                    continue
                gain = _gain(ffmpeg, path)
                measured += gain is not None
                unreadable += gain is None
                cursor.execute("UPDATE media_items SET loudness_gain = %s, loudness_mtime_ns = %s WHERE id = %s", (gain, row["mtime_ns"] or 0, row["id"]))
            if len(batch) < _BATCH:
                break
        cursor.execute(f"SELECT COUNT(*) AS files {waiting}")
        remaining = cursor.fetchone()["files"]
    return {"measured": measured, "unreadable": unreadable, "away": away, "remaining": remaining}
