from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .probe import positive_int, probe_duration_ms
from .told import ToldError

# What is extracted from an audio file's tags. Bumping this re-reads every track
# on the next scan, the same way PROBE_SCHEMA does for films.
TAG_SCHEMA = 3

# As wide as the columns the words are kept in.
_TEXT_LIMIT = 512
# Every container has its own word for the same fact: Vorbis comments and APEv2,
# ID3 (in MP3, WAV and AIFF), MP4, ASF (in WMA).
_NAMES = {
    "title": ("title", "TIT2", "\xa9nam", "Title"),
    "artist": ("artist", "TPE1", "\xa9ART", "Author"),
    "album": ("album", "TALB", "\xa9alb", "WM/AlbumTitle"),
    "date": ("date", "year", "TDRC", "\xa9day", "WM/Year"),
    "genre": ("genre", "TCON", "\xa9gen", "WM/Genre"),
}
# Containers whose own words for a title Mutagen does not read (RIFF INFO, AIFF's
# NAME): for a file of these that seems to have none, ffprobe is asked as well.
_WORDS_ELSEWHERE = frozenset({".aac", ".aif", ".aiff", ".wav"})
# What Mutagen calls the sound of an MP4, in ffprobe's words.
_MP4_CODECS = {"ac-3": "ac3", "alac": "alac", "ec-3": "eac3", "mp4a": "aac"}


TAGS_UNREADABLE = "Nie udało się odczytać tagów"


class MetadataError(ToldError):
    pass


class UnreadableError(MetadataError):
    """Mutagen does not know the file, or cannot make sense of it; ffprobe may."""


@dataclass(frozen=True, slots=True)
class AudioMetadata:
    title: str | None
    artist: str | None
    album: str | None
    duration_ms: int | None
    technical: dict[str, Any]


def _text(value: Any) -> str | None:
    """The first of the values a tag holds, or None when it holds nothing readable."""
    value = getattr(value, "genres", None) or getattr(value, "text", value)
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if value is None:
        return None
    # APEv2 joins its values with a zero byte, and ffprobe marks what it could not decode.
    text = unicodedata.normalize("NFC", re.sub(r"[\x01-\x1f\x7f]+", " ", str(value).split("\0")[0]).strip())
    return text[:_TEXT_LIMIT] if text and "\ufffd" not in text else None


def _word(tags: Any, fact: str) -> str | None:
    for name in _NAMES[fact] if tags else ():
        try:
            found = _text(tags[name])
        except (KeyError, ValueError):
            continue
        if found is not None:
            return found
    return None


def _gain(tags: Any) -> float | None:
    """How much louder or quieter the track asks to be played, in dB (ReplayGain, or what Opus has instead)."""
    if not tags:
        return None
    for key in tags.keys():
        name = str(key).rpartition(":")[2].casefold()
        if name not in {"replaygain_track_gain", "r128_track_gain"}:
            continue
        value = tags[key]
        value = getattr(value, "text", value)
        value = value[0] if isinstance(value, (list, tuple)) and value else value
        raw = value.decode("ascii", "replace") if isinstance(value, bytes) else str(value)
        try:
            number = float(raw.casefold().replace("db", "").replace(",", ".").strip())
        except ValueError:
            continue
        # Opus counts in 1/256 dB, and from a level 5 dB lower.
        gain = number / 256 + 5 if name == "r128_track_gain" else number
        if -60 <= gain <= 60:
            return round(gain, 2)
    return None


def release_year(raw: str | None) -> int | None:
    """
    The release year a tag states, as a number.

    Taggers write the date every way there is — "1959", "1940-03-25", "1957-03",
    "1904-01-01 00:00:00" — and Vorbis comments in particular carry the full one
    under `date`. Only the leading year is wanted: the field is called `year`,
    it is shown as a year, and a year is what every query against it means.
    Anything outside living memory of recorded music is a broken tag, not a date.
    """
    head = (raw or "").strip()[:4]
    if not head.isdigit():
        return None
    year = int(head)
    return year if 1880 <= year <= 2049 else None


def _described(words: dict[str, str | None], duration_ms: int | None, technical: dict[str, Any]) -> AudioMetadata:
    if (date := words["date"]) is not None:
        # A tag that does not start with a plausible year is kept verbatim: we
        # cannot tell what it means, and guessing would destroy the only record
        # of what the tagger actually wrote.
        year = release_year(date)
        technical["year"] = str(year) if year is not None else date
    if words["genre"] is not None:
        technical["genre"] = words["genre"]
    # What may be taken away again when the tag is gone (metadata_worker).
    technical["tagged"] = [fact for fact in ("title", "artist", "album") if words[fact] is not None]
    return AudioMetadata(words["title"], words["artist"], words["album"], duration_ms, technical)


def read_audio_metadata(path: Path) -> AudioMetadata:
    try:
        import mutagen
        from mutagen.aac import AAC
    except ImportError as exc:
        raise MetadataError("Brakuje biblioteki mutagen. Zainstaluj program jeszcze raz.") from exc

    try:
        # Words in front of the sound of an .aac make Mutagen take it for an MP3.
        audio = AAC(path) if path.suffix.lower() == ".aac" else mutagen.File(path)
    except Exception as exc:
        raise UnreadableError(TAGS_UNREADABLE, str(exc)) from exc
    if audio is None:
        raise UnreadableError("Nieznany albo uszkodzony plik dźwiękowy")

    info = getattr(audio, "info", None)
    technical: dict[str, Any] = {"parser": "mutagen", "schema": TAG_SCHEMA}
    for name in ("bitrate", "sample_rate", "channels"):
        parsed = positive_int(getattr(info, name, None))
        if parsed is not None:
            technical[name] = parsed
    if codec := _MP4_CODECS.get(str(getattr(info, "codec", "")).partition(".")[0]):
        technical["codec"] = codec
    if (gain := _gain(audio.tags)) is not None:
        technical["gain"] = gain
    return _described({fact: _word(audio.tags, fact) for fact in _NAMES}, probe_duration_ms(getattr(info, "length", None)), technical)


def words_may_be_elsewhere(path: Path, metadata: AudioMetadata) -> bool:
    return not metadata.technical["tagged"] and path.suffix.lower() in _WORDS_ELSEWHERE


def audio_metadata_from_probe(document: dict[str, Any]) -> AudioMetadata:
    """The same facts out of ffprobe's description, for a file Mutagen cannot read or finds no words in."""
    container = document.get("format") if isinstance(document.get("format"), dict) else {}
    streams = [stream for stream in document.get("streams") or () if isinstance(stream, dict)]
    sound = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
    if sound is None:
        raise MetadataError("W pliku nie ma ani obrazu, ani dźwięku")
    tags = {str(name).lower(): value for source in (sound, container) for name, value in (source.get("tags") or {}).items()}
    technical: dict[str, Any] = {"parser": "ffprobe", "schema": TAG_SCHEMA}
    for name, value in (("bitrate", container.get("bit_rate")), ("sample_rate", sound.get("sample_rate")), ("channels", sound.get("channels"))):
        parsed = positive_int(value)
        if parsed is not None:
            technical[name] = parsed
    if codec := _text(sound.get("codec_name")):
        technical["codec"] = codec[:32]
    if (gain := _gain(tags)) is not None:
        technical["gain"] = gain
    return _described({fact: _word(tags, fact) for fact in _NAMES}, probe_duration_ms(container.get("duration"), sound.get("duration")), technical)
