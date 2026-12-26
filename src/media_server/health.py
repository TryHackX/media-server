"""What only the service can say of the state of the server: its disks, its folders, FFmpeg. The panel puts it beside what the database knows (ServerHealth.php)."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from . import __version__
from .config import PROJECT_ROOT, AppConfig
from .probe import ffprobe_for


def ffmpeg_report(config: AppConfig) -> dict[str, str | None]:
    """Whether the two programs that pictures, subtitles and compatibility mode stand on can be reached."""
    configured = config.stereo.ffmpeg_path
    if configured is None:
        return {"configured": None, "ffmpeg": None, "ffprobe": None}
    executable = Path(configured)
    resolved = str(executable) if executable.is_absolute() and executable.exists() else shutil.which(configured)
    probe = ffprobe_for(configured)
    return {"configured": configured, "ffmpeg": resolved, "ffprobe": str(probe) if probe else None}


def _room(path: Path) -> dict[str, int] | None:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return {"free_bytes": usage.free, "total_bytes": usage.total}


def service_health(config: AppConfig, watched: dict[str, str]) -> dict[str, Any]:
    """``room`` is of the disk the service writes to; a source is only read, and may be as full as its owner likes."""
    ffmpeg = ffmpeg_report(config)
    return {
        "version": __version__,
        "room": _room(PROJECT_ROOT),
        "sources": [{"slug": slug, "available": path.is_dir(), "watched": watched.get(slug)} for slug, path in config.roots.items()],
        "ffmpeg": ffmpeg["ffmpeg"] is not None and ffmpeg["ffprobe"] is not None,
    }
