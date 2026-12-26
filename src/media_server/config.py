from __future__ import annotations

import base64
import ipaddress
import os
import re
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from .texts import Sentence


class ConfigError(RuntimeError):
    """Raised when the private runtime configuration is unsafe or incomplete."""


@dataclass(frozen=True, slots=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    allow_remote_bind: bool = False


@dataclass(frozen=True, slots=True)
class SecurityConfig:
    transfer_key: bytes
    clock_skew_seconds: int = 30


@dataclass(frozen=True, slots=True)
class TransferConfig:
    chunk_size: int = 512 * 1024
    max_concurrent_transfers: int = 8
    queue_timeout_seconds: float = 10.0


@dataclass(frozen=True, slots=True)
class ThumbnailConfig:
    cache_path: Path | None = None
    seek_seconds: int = 120


@dataclass(frozen=True, slots=True)
class BackupConfig:
    """Where the copy asked for in the panel goes, and the file whose first line locks it."""

    folder: Path | None = None
    passphrase_file: Path | None = None


@dataclass(frozen=True, slots=True)
class StereoConfig:
    ffmpeg_path: str | None = None
    bitrate_kbps: int = 192
    video_encoder: str = "libx264"
    max_concurrent_jobs: int = 2
    timeout_seconds: int = 21600
    subtitle_cache_path: Path | None = None
    # How long one picture-subtitle track may take to render before it is given
    # up on. Tens of seconds is normal; the ceiling is for a file that misbehaves.
    subtitle_render_timeout_seconds: int = 1800
    # Where music no browser plays is kept once it has been turned into what they do.
    audio_cache_path: Path | None = None


@dataclass(frozen=True, slots=True)
class DatabaseConfig:
    host: str
    port: int
    name: str
    user: str
    password: str


@dataclass(frozen=True, slots=True)
class AppConfig:
    source_path: Path
    server: ServerConfig
    security: SecurityConfig
    transfer: TransferConfig
    database: DatabaseConfig
    roots: Mapping[str, Path]
    thumbnails: ThumbnailConfig = ThumbnailConfig()
    backup: BackupConfig = BackupConfig()
    stereo: StereoConfig = StereoConfig()
    # Whether titles may be looked up at Filmweb at all; the panel has a switch of its own.
    titles_enabled: bool = True
    # Settings the file still names although nothing reads them, as ``[section] name``.
    retired: tuple[str, ...] = ()
    # What is wrong in the sections only the bridge reads: the first keep it from starting, the second it can live with.
    bridge_errors: tuple[str, ...] = ()
    bridge_warnings: tuple[str, ...] = ()


_ROOT_ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_DATABASE_NAME = re.compile(r"^[A-Za-z0-9_]{1,64}$")
# As BridgeConfigLoader::mailSecurity() reads them.
_MAIL_SECURITY = frozenset({"starttls", "tls", "ssl", "smtps", "ssl/tls", "none"})

# Base for relative project-internal paths (caches, bundled FFmpeg).
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class _Section:
    """One section of the file. Whatever is wrong is said with the name of the setting and its line."""

    def __init__(self, raw: Mapping[str, object], name: str, source: str) -> None:
        table: object = raw
        for part in name.split("."):
            table = table.get(part, {}) if isinstance(table, dict) else None
        if not isinstance(table, dict):
            raise ConfigError(Sentence(f"Sekcja [{name}] musi być tabelą TOML", f"The section [{name}] must be a TOML table"))
        self.values = table
        self.name = name
        self.source = source

    def problem(self, name: str, polish: str, english: str) -> Sentence:
        section, setting = "", f"{self.name}.{name}"
        for number, line in enumerate(self.source.splitlines(), 1):
            header = re.fullmatch(r"\s*\[\s*([^\[\]]+?)\s*\]\s*(?:#.*)?", line)
            if header:
                section = re.sub(r"\s*\.\s*", ".", header[1]).replace('"', "").replace("'", "")
            elif section == self.name and re.match(rf"\s*[\"']?{re.escape(name)}[\"']?\s*=", line):
                return Sentence(f"{setting} {polish} (linia {number})", f"{setting} {english} (line {number})")
        return Sentence(f"{setting} {polish}", f"{setting} {english}")

    def refuse(self, name: str, polish: str, english: str) -> NoReturn:
        raise ConfigError(self.problem(name, polish, english))

    def text(self, name: str, default: str = "") -> str:
        value = self.values.get(name, default)
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            self.refuse(name, "musi być tekstem w cudzysłowie", "must be text in quotes")
        return str(value).strip()

    def integer(self, name: str, default: int, minimum: int, maximum: int) -> int:
        value = self.values.get(name, default)
        try:
            parsed = value if isinstance(value, int) and not isinstance(value, bool) else int(value) if isinstance(value, str) else None
        except ValueError:
            parsed = None
        if parsed is None:
            self.refuse(name, "musi być liczbą całkowitą, bez jednostki i cudzysłowu", "must be a whole number, without a unit or quotes")
        if not minimum <= parsed <= maximum:
            self.refuse(name, f"musi mieścić się w zakresie {minimum}..{maximum}", f"must be between {minimum} and {maximum}")
        return parsed

    def number(self, name: str, default: float, minimum: float, maximum: float) -> float:
        value = self.values.get(name, default)
        try:
            parsed = float(value) if isinstance(value, (int, float, str)) and not isinstance(value, bool) else None
        except ValueError:
            parsed = None
        if parsed is None:
            self.refuse(name, "musi być liczbą, bez jednostki i cudzysłowu", "must be a number, without a unit or quotes")
        if not minimum <= parsed <= maximum:
            self.refuse(name, f"musi mieścić się w zakresie {minimum:g}..{maximum:g}", f"must be between {minimum:g} and {maximum:g}")
        return parsed

    def boolean(self, name: str, default: bool) -> bool:
        value = self.values.get(name, default)
        if not isinstance(value, bool):
            self.refuse(name, "musi być słowem true albo false, bez cudzysłowu", "must be the word true or false, without quotes")
        return value

    def project_path(self, name: str) -> Path | None:
        value = self.values.get(name)
        if value is None or value == "":
            return None
        if not isinstance(value, str) or any(mark in value for mark in "\0\r\n"):
            self.refuse(name, "musi być ścieżką w cudzysłowie", "must be a path in quotes")
        path = Path(value).expanduser()
        return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


def _decode_transfer_key(value: str) -> bytes:
    if value == "GENERATE_WITH_INSTALLER":
        raise ConfigError(Sentence("Klucz transferowy nie został wygenerowany", "The transfer key has not been generated"))
    try:
        padding = "=" * (-len(value) % 4)
        key = base64.urlsafe_b64decode(value + padding)
    except Exception as exc:
        raise ConfigError(Sentence("security.transfer_key nie jest poprawnym base64url", "security.transfer_key is not valid base64url")) from exc
    if len(key) != 32:
        raise ConfigError(Sentence(
            "security.transfer_key musi kodować dokładnie 32 losowe bajty", "security.transfer_key must encode exactly 32 random bytes"
        ))
    return key


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# Settings that only ever broke something: the bridge has its own fixed numbers, and a smaller one here
# refused part of what it had issued. Files written before still name them.
_RETIRED_SETTINGS = (
    ("security", "max_token_ttl_seconds"), ("security", "max_token_bytes"), ("transfer", "max_archive_entries"),
)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        line = path.read_bytes()[: exc.start].count(b"\n") + 1
        raise ConfigError(Sentence(
            f"Plik ustawień {path} nie jest zapisany jako UTF-8 (linia {line}). Zapisz go jeszcze raz z kodowaniem UTF-8.",
            f"The settings file {path} is not saved as UTF-8 (line {line}). Save it again in UTF-8.",
        )) from exc
    except OSError as exc:
        raise ConfigError(Sentence(f"Nie można odczytać pliku ustawień: {exc}", f"The settings file cannot be read: {exc}")) from exc


def _bridge_problems(raw: Mapping[str, object], source: str) -> tuple[list[str], list[str]]:
    """The sections read by PHP alone: a slip in them used to show only as mail that never came, or as everybody locked out at once."""
    errors: list[str] = []
    warnings: list[str] = []

    def ask(into: list[str], question: Callable[[], object]) -> None:
        try:
            question()
        except ConfigError as exc:
            into.append(exc.args[0])

    session, proxy, mail, app = (_Section(raw, name, source) for name in ("session", "proxy", "mail", "app"))
    name = session.values.get("name")
    if name is not None and (not isinstance(name, str) or re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,63}", name) is None):
        errors.append(session.problem("name", "może mieć tylko litery i cyfry i zaczyna się od litery", "may have only letters and digits and begins with a letter"))
    helo = mail.values.get("helo_name")
    label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    if helo and (not isinstance(helo, str) or len(helo) > 253 or re.fullmatch(rf"{label}(?:\.{label})*", helo) is None):
        errors.append(mail.problem("helo_name", "musi być nazwą komputera albo adresem IPv4", "must be the name of a computer or an IPv4 address"))
    ask(warnings, lambda: session.boolean("require_https", True))
    ask(warnings, lambda: session.project_path("path"))
    ask(warnings, lambda: mail.integer("port", 587, 1, 65535))
    ask(warnings, lambda: mail.project_path("spool_path"))
    ask(warnings, lambda: mail.integer("spool_days", 14, 1, 3650))
    if str(mail.values.get("security") or "starttls").strip().lower() not in _MAIL_SECURITY:
        warnings.append(mail.problem(
            "security",
            "ma nieznaną wartość, więc poczta nie zostanie wysłana: przy porcie 587 wpisz starttls, przy 465 tls",
            "has an unknown value, so no mail will be sent: with port 587 enter starttls, with 465 tls",
        ))
    base_url = app.values.get("base_url")
    if base_url and (not isinstance(base_url, str) or not base_url.startswith(("https://", "http://", "/"))):
        warnings.append(app.problem(
            "base_url", "musi być pełnym adresem albo ścieżką zaczynającą się od /", "must be a full address or a path that starts with /"
        ))
    trusted = proxy.values.get("trusted")
    if trusted is not None and not isinstance(trusted, str):
        warnings.append(proxy.problem(
            "trusted", "musi być jednym tekstem w cudzysłowie, z adresami po przecinku", "must be one text in quotes, with commas between the addresses"
        ))
    else:
        unreadable = [entry for entry in re.split(r"[\s,]+", trusted or "") if entry and not _is_single_address(entry)]
        if unreadable:
            addresses = ", ".join(unreadable)
            warnings.append(proxy.problem(
                "trusted",
                f"ma nieczytelny adres {addresses}, więc wszyscy goście za tym pośrednikiem liczą się jako jeden",
                f"has an address that cannot be read: {addresses}, so all visitors behind that proxy count as one",
            ))
    return errors, warnings


def _is_single_address(entry: str) -> bool:
    try:
        return ipaddress.ip_network(entry.strip("\"'[]"), strict=False).num_addresses == 1
    except ValueError:
        return False


def load_config(path: str | os.PathLike[str] | None = None) -> AppConfig:
    selected = Path(path or os.environ.get("MEDIA_SERVER_CONFIG", "config/config.local.toml"))
    selected = selected.expanduser().resolve()
    if not selected.is_file():
        raise ConfigError(Sentence(f"Brak konfiguracji: {selected}", f"There is no settings file: {selected}"))
    source = _read(selected)
    try:
        raw = tomllib.loads(source)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(Sentence(f"Plik ustawień {selected} ma błąd zapisu: {exc}", f"The settings file {selected} has a mistake in it: {exc}")) from exc

    def section(name: str) -> _Section:
        return _Section(raw, name, source)

    values = section("server")
    server = ServerConfig(
        host=values.text("host", "127.0.0.1"),
        port=values.integer("port", 8765, 1, 65535),
        allow_remote_bind=values.boolean("allow_remote_bind", False),
    )
    if not _is_loopback(server.host) and not server.allow_remote_bind:
        values.refuse(
            "host",
            "wychodzi poza ten komputer; jeśli tak ma być, dopisz allow_remote_bind = true",
            "reaches beyond this computer; if that is what you want, add allow_remote_bind = true",
        )

    values = section("security")
    security = SecurityConfig(
        transfer_key=_decode_transfer_key(os.environ.get("MEDIA_SERVER_TRANSFER_KEY", values.text("transfer_key"))),
        clock_skew_seconds=values.integer("clock_skew_seconds", 30, 0, 300),
    )

    values = section("transfer")
    transfer = TransferConfig(
        chunk_size=values.integer("chunk_size_kib", 512, 64, 4096) * 1024,
        max_concurrent_transfers=values.integer("max_concurrent_transfers", 8, 1, 256),
        queue_timeout_seconds=values.number("queue_timeout_seconds", 10, 0.1, 300),
    )

    values = section("database")
    password = values.values.get("password", "")
    if isinstance(password, bool) or not isinstance(password, (str, int)):
        values.refuse("password", "musi być tekstem w cudzysłowie", "must be text in quotes")
    database = DatabaseConfig(
        host=values.text("host", "127.0.0.1"),
        port=values.integer("port", 3306, 1, 65535),
        name=values.text("name", "media_server"),
        user=values.text("user", "media_server"),
        password=os.environ.get("MEDIA_SERVER_DB_PASSWORD", str(password)),
    )
    if not _DATABASE_NAME.fullmatch(database.name):
        values.refuse("name", "może zawierać tylko litery, cyfry i podkreślenia", "may have only letters, digits and underscores")
    if not database.user:
        values.refuse("user", "nie może być pusty", "must not be empty")

    values = section("backup")
    backup = BackupConfig(folder=values.project_path("folder"), passphrase_file=values.project_path("passphrase_file"))
    values = section("thumbnails")
    thumbnails = ThumbnailConfig(cache_path=values.project_path("cache_path"), seek_seconds=values.integer("seek_seconds", 120, 1, 3600))

    values = section("stereo")
    ffmpeg = values.values.get("ffmpeg_path")
    # A bare name is looked up on PATH; anything else is a path, absolute or in the project.
    if not (isinstance(ffmpeg, str) and re.fullmatch(r"[A-Za-z0-9._-]+", ffmpeg)):
        found = values.project_path("ffmpeg_path")
        ffmpeg = str(found) if found is not None else None
    stereo = StereoConfig(
        ffmpeg_path=ffmpeg,
        bitrate_kbps=values.integer("bitrate_kbps", 192, 64, 512),
        video_encoder=values.text("video_encoder", "libx264"),
        max_concurrent_jobs=values.integer("max_concurrent_jobs", 2, 1, 4),
        timeout_seconds=values.integer("timeout_seconds", 21600, 60, 86400),
        subtitle_cache_path=values.project_path("subtitle_cache_path"),
        audio_cache_path=values.project_path("audio_cache_path") or PROJECT_ROOT / "runtime" / "audio",
        subtitle_render_timeout_seconds=values.integer("subtitle_render_timeout_seconds", 1800, 60, 21600),
    )
    if stereo.video_encoder not in {"libx264", "h264_nvenc"}:
        values.refuse("video_encoder", "może być tylko libx264 albo h264_nvenc", "may only be libx264 or h264_nvenc")

    roots: dict[str, Path] = {}
    for root_id in section("roots").values:
        if not _ROOT_ID.fullmatch(root_id):
            raise ConfigError(Sentence(f"Niepoprawny identyfikator źródła: {root_id!r}", f"Not a valid identifier of a media folder: {root_id!r}"))
        values = section(f"roots.{root_id}")
        folder = values.values.get("path")
        if not isinstance(folder, str) or not Path(folder).expanduser().is_absolute():
            values.refuse("path", "musi być pełną ścieżką w cudzysłowie", "must be a full path in quotes")
        roots[root_id] = Path(folder).expanduser()
    if not roots:
        raise ConfigError(Sentence("Należy skonfigurować co najmniej jedno źródło mediów", "At least one media folder has to be configured"))

    errors, warnings = _bridge_problems(raw, source)
    return AppConfig(
        source_path=selected,
        server=server,
        security=security,
        transfer=transfer,
        database=database,
        roots=roots,
        thumbnails=thumbnails,
        backup=backup,
        stereo=stereo,
        titles_enabled=section("titles").boolean("enabled", True),
        retired=tuple(f"[{name}] {setting}" for name, setting in _RETIRED_SETTINGS if setting in section(name).values),
        bridge_errors=tuple(errors),
        bridge_warnings=tuple(warnings),
    )
