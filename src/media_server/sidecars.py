"""Subtitle files that lie beside a film: whose they are, in what language, format and code page."""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

from .disks import on_disk
from .mediatypes import VIDEO_EXTENSIONS
from .paths import ResolvedItem

# Sidecar subtitles: text formats only.
_EXTERNAL_SUBTITLE_SUFFIXES = {".srt", ".ass", ".ssa", ".vtt", ".sub"}
# What a sidecar's codec is called, by suffix, where it is not the suffix itself.
_SIDECAR_CODECS = {".sub": "microdvd"}
# How much of a ``.sub`` is read to tell the two apart.
_SIDECAR_SNIFF_BYTES = 4096
# An MPEG program stream starts with a pack header; every VobSub ``.sub`` does.
_MPEG_PACK_HEADER = b"\x00\x00\x01\xba"
# A MicroDVD line, as FFmpeg's own probe accepts it: ``{start}{end}`` or
# ``{start}{}``, or the ``{DEFAULT}{}`` style line some files open with.
_MICRODVD_LINE = re.compile(rb"^\{(?:\d+\}\{\d*|DEFAULT\}\{)\}")
# Used to work out which film a sidecar belongs to when several sit in one
# folder: the names that can compete for a subtitle are the catalogue's videos.
_VIDEO_SUFFIXES = VIDEO_EXTENSIONS
_EXTERNAL_SUBTITLE_LIMIT = 8
_EXTERNAL_SUBTITLE_MAX_BYTES = 8 * 1024 * 1024
# Tokens a sidecar's name may carry as a language marker, each mapped to the three-letter code FFmpeg reports for an
# embedded track.
_EXTERNAL_LANGUAGE_TOKENS = {
    "pl": "pol", "pol": "pol", "polish": "pol", "polski": "pol",
    "en": "eng", "eng": "eng", "english": "eng",
    "de": "ger", "ger": "ger", "deu": "ger", "german": "ger",
    "fr": "fre", "fra": "fre", "fre": "fre", "french": "fre",
    "es": "spa", "spa": "spa", "spanish": "spa",
    "it": "ita", "ita": "ita", "italian": "ita",
    "ru": "rus", "rus": "rus", "russian": "rus",
    "uk": "ukr", "ukr": "ukr", "cz": "cze", "cze": "cze", "ces": "cze",
    "sk": "slo", "slo": "slo", "slk": "slo", "hu": "hun", "hun": "hun",
    "jp": "jpn", "jpn": "jpn", "ko": "kor", "kor": "kor",
    "zh": "chi", "chi": "chi", "zho": "chi", "nl": "dut", "dut": "dut", "nld": "dut",
    "pt": "por", "por": "por", "sv": "swe", "swe": "swe", "no": "nor", "nor": "nor",
    "da": "dan", "dan": "dan", "fi": "fin", "fin": "fin", "tr": "tur", "tur": "tur",
    "ar": "ara", "ara": "ara", "hi": "hin", "hin": "hin", "he": "heb", "heb": "heb",
}


def external_subtitle_files(item: ResolvedItem) -> list[Path]:
    """Subtitle files left next to the film, in a stable order."""
    try:
        directory = item.path.parent
        stem = item.path.stem
        entries = sorted(directory.iterdir(), key=lambda path: path.name.lower())
    except OSError:
        return []
    rivals = [
        entry.stem
        for entry in entries
        if entry.suffix.lower() in _VIDEO_SUFFIXES and len(entry.stem) > len(stem)
    ]
    found: list[Path] = []
    for candidate in entries:
        if candidate.suffix.lower() not in _EXTERNAL_SUBTITLE_SUFFIXES:
            continue
        if not _names_the_same_film(stem, candidate.stem):
            continue
        if any(_names_the_same_film(rival, candidate.stem) for rival in rivals):
            continue
        facts = _plain_file(candidate)
        if facts is None or facts.st_size > _EXTERNAL_SUBTITLE_MAX_BYTES:
            continue
        if candidate.suffix.lower() == ".sub" and sidecar_format(candidate) != "microdvd":
            continue
        found.append(candidate)
        if len(found) >= _EXTERNAL_SUBTITLE_LIMIT:
            break
    return found


def sidecar_format(path: Path) -> str | None:
    """What a ``.sub`` holds: ``"microdvd"``, ``"vobsub"`` or None for anything else."""
    try:
        with path.open("rb") as handle:
            sample = handle.read(_SIDECAR_SNIFF_BYTES)
    except OSError:
        return None
    if sample.startswith(_MPEG_PACK_HEADER):
        return "vobsub"
    if sample.startswith(b"\xef\xbb\xbf"):
        sample = sample[3:]
    lines = [line.strip() for line in sample.splitlines() if line.strip()]
    # The last line of the sample may be cut short; it is not evidence either way.
    if len(sample) >= _SIDECAR_SNIFF_BYTES and len(lines) > 1:
        lines = lines[:-1]
    head = lines[:3]
    if head and all(_MICRODVD_LINE.match(line) for line in head):
        return "microdvd"
    return None


def _plain_file(path: Path) -> os.stat_result | None:
    """The file's own facts if it is a regular file and no kind of link; None otherwise."""
    try:
        facts = path.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(facts.st_mode) or not stat.S_ISREG(facts.st_mode):
        return None
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if reparse and getattr(facts, "st_file_attributes", 0) & reparse:
        return None
    return facts


def _names_the_same_film(film_stem: str, candidate_stem: str) -> bool:
    """Whether a sidecar's name is the film's, optionally with a marker after it."""
    film = film_stem.casefold()
    candidate = candidate_stem.casefold()
    if candidate == film:
        return True
    return candidate.startswith(film) and candidate[len(film) :][:1] in {".", "-", "_", " "}


def sidecar_track(item: ResolvedItem, path: Path, index: int) -> dict[str, Any]:
    """One sidecar described the way an embedded track is described."""
    marker = path.stem[len(item.path.stem) :].strip(" ._-")
    tokens = [token for token in re.split(r"[._\-\s]+", marker.casefold()) if token]
    language = "und"
    for token in tokens:
        resolved = _EXTERNAL_LANGUAGE_TOKENS.get(token)
        if resolved is not None:
            language = resolved
            break
    return {
        "index": index,
        "stream_index": -1,
        "language": language,
        "codec": _SIDECAR_CODECS.get(path.suffix.lower(), path.suffix.lstrip(".").lower()),
        "supported": True,
        "source": "external",
        "forced": "forced" in tokens or "wymuszone" in tokens,
        **({"title": marker} if marker else {}),
    }


def external_subtitle_path(
    item: ResolvedItem, media_info: dict[str, Any], subtitle_track: int
) -> Path | None:
    """The sidecar a track index means, or None when the track is inside the file."""
    tracks = media_info.get("subtitle_tracks", [])
    chosen = next((track for track in tracks if int(track.get("index", -1)) == subtitle_track), None)
    if chosen is None or chosen.get("source") != "external":
        return None
    ordinal = sum(
        1
        for track in tracks
        if track.get("source") == "external" and int(track.get("index", -1)) < subtitle_track
    )
    files = external_subtitle_files(item)
    return files[ordinal] if ordinal < len(files) else None


async def find_external_subtitle(
    item: ResolvedItem, media_info: dict[str, Any], subtitle_track: int
) -> Path | None:
    """``external_subtitle_path`` off the event loop: it lists the film's folder."""
    return await on_disk(item.disk, external_subtitle_path, item, media_info, subtitle_track)


def subtitle_charset(sample: bytes) -> str | None:
    """Which encoding to tell FFmpeg a sidecar is in, or None for UTF-8 and UTF-16."""
    # UTF-16 too: FFmpeg knows it by its mark, and told of a code page it would convert the text twice.
    if sample.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        return None
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError as error:
        # A truncated multi-byte character at the end of the sample is an artefact
        # of where we stopped reading, not evidence about the file.
        if error.start < len(sample) - 4:
            return LEGACY_CHARSET
        return None
    return None


# The code page a subtitle that is not UTF-8 is read in — see subtitle_charset.
LEGACY_CHARSET = "cp1250"


def is_microdvd(source: Path) -> bool:
    # Only a MicroDVD .sub is ever offered as a sidecar (external_subtitle_files).
    return source.suffix.lower() == ".sub"


def sidecar_charset(path: Path) -> str | None:
    """Read enough of a sidecar to decide its encoding; unreadable means UTF-8."""
    try:
        with path.open("rb") as handle:
            sample = handle.read(64 * 1024)
    except OSError:
        return None
    return subtitle_charset(sample)
