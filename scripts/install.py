#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import getpass
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import venv
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "config.local.toml"
# The same rule as media_server.config: a name it refuses would make a file nobody can read.
_ROOT_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}")


class InstallError(RuntimeError):
    """Something the person can act on; the message is the whole output."""


def _say(text: str, /, **values: object) -> str:
    """One sentence in the language of the installer that started this, Polish when nobody did."""
    template = ENGLISH[text] if os.environ.get("MEDIA_SERVER_LANGUAGE") == "en" else text
    return template.format(**values) if values else template


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _absolute_directory(raw: str, label: str) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError(_say("{label} musi być ścieżką bezwzględną", label=label))
    return path


def _root_argument(raw: str) -> tuple[str, Path]:
    root_id, separator, path = raw.partition("=")
    root_id = root_id.lower()
    if not separator or not root_id or not path:
        raise argparse.ArgumentTypeError(_say("Źródło wymaga formatu ID=ŚCIEŻKA, np. filmy=E:/Filmy"))
    if not _ROOT_ID.fullmatch(root_id):
        raise argparse.ArgumentTypeError(
            _say("ID źródła zaczyna się od litery i ma najwyżej 32 znaki: a-z bez polskich liter, cyfry, _ i -, np. ksiazki=E:/Książki")
        )
    try:
        return root_id, _absolute_directory(path, _say("Źródło {root_id}", root_id=root_id))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _base_url_argument(raw: str) -> str:
    """The public address of the application, as activation mail will quote it.

    A relative path is legal and is what a localhost installation uses, but the
    link goes out by e-mail: there it has to be something a stranger can click,
    which means a scheme and a host. Both forms are accepted here, and the one
    that cannot work in mail is the one worth being deliberate about.
    """
    value = raw.strip()
    if value.startswith(("http://", "https://")):
        return value
    if value.startswith("/"):
        return value
    raise argparse.ArgumentTypeError(
        _say("base_url musi być pełnym adresem (https://twoj.host/) albo ścieżką zaczynającą się od /")
    )


def _proxy_trusted_argument(raw: str) -> str:
    """Addresses of the proxies allowed to say who the client is.

    Checked here rather than at first request, because the failure is silent:
    a typo means the header is ignored, every visitor arrives wearing the
    proxy's address, and login throttling and CAPTCHA quietly stop protecting
    anything. Names are refused on purpose — the bridge compares packed
    addresses and would never match one.
    """
    entries = [entry for entry in re.split(r"[\s,]+", raw.strip()) if entry]
    if not entries:
        raise argparse.ArgumentTypeError(_say("Lista zaufanych proxy nie może być pusta"))
    for entry in entries:
        try:
            ipaddress.ip_address(entry)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(_say("„{entry}” nie jest adresem IP, a most porównuje adresy, nie nazwy", entry=entry)) from exc
    return ", ".join(entries)


def _python_in_venv(directory: Path) -> Path:
    return directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _venv_is_usable(python: Path) -> bool:
    """An interrupted creation leaves an interpreter that starts and has no pip."""
    if not python.is_file():
        return False
    try:
        return subprocess.run([str(python), "-m", "pip", "--version"], capture_output=True, check=False).returncode == 0
    except OSError:
        return False


def _portable_path(path: Path) -> str:
    """Store paths inside the project tree relative to it (POSIX form), so the private
    config keeps working when the whole tree is moved out of DocumentRoot; anything
    outside the tree stays absolute."""
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def _ffmpeg_config_value(raw: str) -> str:
    # A bare executable name is looked up on PATH; a path is made portable like caches.
    if re.fullmatch(r"[A-Za-z0-9._-]+", raw):
        return raw
    return _portable_path(Path(raw).expanduser())


def _prompt_path(label: str, example: str) -> Path | None:
    while True:
        value = input(_say("{label}, np. {example} (Enter = pomiń): ", label=label, example=example)).strip()
        if not value:
            return None
        try:
            path = _absolute_directory(value, label)
        except ValueError as exc:
            print(exc)
            continue
        if path.is_dir():
            return path
        print(_say("Nie ma takiego folderu: {path}", path=path))


def _build_config(
    args: argparse.Namespace,
    roots: dict[str, Path],
    password: str,
    thumbnail_cache: Path,
    subtitle_cache: Path,
) -> str:
    key = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    lines = [
        "[server]",
        'host = "127.0.0.1"',
        f"port = {args.port}",
        "allow_remote_bind = false",
        "",
        "[security]",
        f"transfer_key = {_toml_string(key)}",
        "clock_skew_seconds = 30",
        "",
        "[transfer]",
        "chunk_size_kib = 512",
        "max_concurrent_transfers = 8",
        "queue_timeout_seconds = 10",
        "",
        "# Ścieżki wewnątrz drzewa projektu są zapisywane względnie (rozwiązywane względem",
        "# katalogu projektu), więc przeniesienie całego katalogu nie wymaga edycji.",
        "[thumbnails]",
        f"cache_path = {_toml_string(_portable_path(thumbnail_cache))}",
        "seek_seconds = 120",
        "",
        "[stereo]",
        f"ffmpeg_path = {_toml_string(_ffmpeg_config_value(args.ffmpeg_path))}",
        "bitrate_kbps = 192",
        "video_encoder = \"libx264\"",
        "max_concurrent_jobs = 2",
        "timeout_seconds = 21600",
        f"subtitle_cache_path = {_toml_string(_portable_path(subtitle_cache))}",
        "",
        "[database]",
        f"host = {_toml_string(args.db_host)}",
        f"port = {args.db_port}",
        f"name = {_toml_string(args.db_name)}",
        f"user = {_toml_string(args.db_user)}",
        f"password = {_toml_string(password)}",
    ]
    # Both sections are read by the PHP bridge alone and both are empty by
    # default: the root, and no proxy in front of us. They are written only when
    # asked for, so a local installation keeps a file with nothing to explain.
    if args.base_url:
        lines.extend([
            "",
            "# Publiczny adres aplikacji — stąd biorą się linki aktywacyjne, gościnne",
            "# i przegląd nowości. Musi zgadzać się z bazą, dla której zbudowano front",
            "# (MEDIA_APP_BASE); rozjazd wskaże `media-server check`.",
            "[app]",
            f"base_url = {_toml_string(args.base_url)}",
        ])
    if args.proxy_trusted:
        lines.extend([
            "",
            "# Adresy proxy, którym wolno powiedzieć, kto jest klientem i czym przyszedł.",
            "# Bez tego wpisu limit prób logowania i CAPTCHA widzą wszystkich gości jako",
            "# jeden adres, a most odrzuca ruch z proxy kończącego TLS jako niezabezpieczony.",
            "[proxy]",
            f"trusted = {_toml_string(args.proxy_trusted)}",
        ])
    if args.no_title_lookup:
        lines.extend([
            "",
            "# Serwer nie pyta filmweb.pl o gatunki i lata filmów, więc nie wysyła tam ich tytułów.",
            "[titles]",
            "enabled = false",
        ])
    for root_id, path in sorted(roots.items()):
        lines.extend(["", f"[roots.{root_id}]", f"path = {_toml_string(str(path))}"])
    return "\n".join(lines) + "\n"


def _restrict_config_permissions(path: Path) -> None:
    if os.name != "nt":
        path.chmod(0o600)
        return

    # Bytes: the account name comes in the console's code page, and only the ASCII number matters.
    identity = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], check=True, capture_output=True)
    match = re.search(rb'"(S-1-[0-9-]+)"', identity.stdout)
    if match is None:
        raise InstallError(_say("Nie udało się odczytać numeru (SID) bieżącego konta Windows"))
    current_sid = match.group(1).decode("ascii")

    subprocess.run(
        [
            "icacls",
            str(path),
            "/inheritance:r",
            "/grant:r",
            f"*{current_sid}:(F)",
            "*S-1-5-18:(F)",
            "*S-1-5-32-544:(F)",
        ],
        check=True,
        capture_output=True,
    )


def _write_private_config(path: Path, text: str) -> None:
    """Write the private configuration so that nobody else can read it — not even for a moment.

    The file holds the database password and the key every transfer token is
    sealed with. It used to be written first and restricted afterwards, so for
    that instant it had whatever the folder hands out: readable by everybody
    under a usual umask, inherited permissions on Windows.

    Created new (never over an existing file), private from the first byte.
    """
    if os.name != "nt":
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        return
    # Windows has no mode to create a file with: it is made empty, its inherited
    # permissions are replaced, and only then is anything written into it.
    with open(path, "x", encoding="utf-8"):
        pass
    try:
        _restrict_config_permissions(path)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    except BaseException:
        # Nothing half-made is left behind for the next run to mistake for a configuration.
        path.unlink(missing_ok=True)
        raise


def _run_pip(commands: list[list[str]]) -> None:
    for command in commands:
        if subprocess.run(command, cwd=PROJECT_ROOT, check=False).returncode != 0:
            raise InstallError(_say(
                "Nie udało się pobrać albo zainstalować paczek Pythona. Sprawdź połączenie z internetem i spróbuj ponownie. "
                "Pełny powód jest wyżej."
            ))


def _python_dependency_commands(
    python: Path, *, dev: bool, no_lock: bool, packages: Path | None = None
) -> list[list[str]]:
    """Return the pip invocations that populate the private venv.

    The default path installs pinned, hash-verified dependencies from the universal
    lock (``requirements.lock`` / ``requirements-dev.lock``, generated by
    ``scripts/lock-deps.py``) and then installs the project itself in editable mode
    without build isolation, so the build backend also comes from the lock. ``--no-lock``
    falls back to the version ranges declared in ``pyproject.toml`` (for platforms
    without wheels); it is never chosen implicitly. ``packages`` is a folder filled by
    ``pip download``: the hashes are still checked, and nothing is fetched.
    """
    pip = [str(python), "-m", "pip", "install", "--disable-pip-version-check"]
    if no_lock:
        return [pip + ["-e", ".[dev]" if dev else "."]]

    lock_name = "requirements-dev.lock" if dev else "requirements.lock"
    lock_path = PROJECT_ROOT / lock_name
    if not lock_path.is_file():
        raise InstallError(_say(
            "Brak {lock_name}, a to on mówi, które wersje zainstalować. Wygeneruj go przez scripts/lock-deps.py albo użyj --no-lock.",
            lock_name=lock_name,
        ))
    source = ["--no-index", "--find-links", str(packages)] if packages is not None else []
    return [
        pip + source + ["--require-hashes", "-r", str(lock_path)],
        pip + ["--no-deps", "--no-build-isolation", "-e", "."],
    ]


def _validate_existing_config(config_path: Path) -> str | None:
    """Read a configuration we are not going to rewrite, and say now what neither the service nor the site would take.

    The real loader is reused so the rules cannot drift; it needs nothing but the standard library, and
    if it ever does, validation steps aside rather than blocking the install.
    """
    sys.path.insert(0, str(PROJECT_ROOT / "src"))
    try:
        from media_server.config import ConfigError, load_config
    except ImportError:
        return None
    finally:
        sys.path.pop(0)
    try:
        config = load_config(config_path)
    except ConfigError as failure:
        return str(failure)
    return "; ".join(config.bridge_errors) or None


def _build_frontend() -> None:
    frontend = PROJECT_ROOT / "frontend"
    lockfile = frontend / "package-lock.json"
    if not lockfile.is_file():
        raise InstallError(_say("Brak frontend/package-lock.json, a to on mówi, z czego zbudować stronę"))

    npm = next((path for name in ("npm.cmd", "npm") if (path := shutil.which(name))), None)
    if npm is None:
        raise InstallError(_say("Nie znaleziono npm. Zainstaluj Node.js 22.12 lub nowszy."))

    subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=frontend, check=True)
    # A pack of which nothing is left stops the build instead of leaving a site without it.
    subprocess.run([npm, "run", "build"], cwd=frontend, check=True, env={"MEDIA_BUILD_STRICT": "1", **os.environ})


ENGLISH = {
    "{label} musi być ścieżką bezwzględną": "{label} must be an absolute path",
    "Źródło wymaga formatu ID=ŚCIEŻKA, np. filmy=E:/Filmy": "A media folder is given as ID=PATH, for example films=E:/Films",
    "ID źródła zaczyna się od litery i ma najwyżej 32 znaki: a-z bez polskich liter, cyfry, _ i -, np. ksiazki=E:/Książki":
        "The ID of a folder starts with a letter and has at most 32 characters: a-z, digits, _ and -, for example books=E:/Books",
    "Źródło {root_id}": "The folder {root_id}",
    "base_url musi być pełnym adresem (https://twoj.host/) albo ścieżką zaczynającą się od /":
        "base_url must be a full address (https://your.host/) or a path that starts with /",
    "Lista zaufanych proxy nie może być pusta": "The list of trusted proxies must not be empty",
    "„{entry}” nie jest adresem IP, a most porównuje adresy, nie nazwy": '"{entry}" is not an IP address, and the bridge compares addresses, not names',
    "{label}, np. {example} (Enter = pomiń): ": "{label}, for example {example} (Enter = skip): ",
    "Nie ma takiego folderu: {path}": "There is no such folder: {path}",
    "Nie udało się odczytać numeru (SID) bieżącego konta Windows": "The number (SID) of the current Windows account could not be read",
    "Nie udało się pobrać albo zainstalować paczek Pythona. Sprawdź połączenie z internetem i spróbuj ponownie. Pełny powód jest wyżej.":
        "The Python packages could not be downloaded or installed. Check the internet connection and try again. The full reason is above.",
    "Brak {lock_name}, a to on mówi, które wersje zainstalować. Wygeneruj go przez scripts/lock-deps.py albo użyj --no-lock.":
        "{lock_name} is missing, and it says which versions to install. Make it with scripts/lock-deps.py or use --no-lock.",
    "Brak frontend/package-lock.json, a to on mówi, z czego zbudować stronę": "frontend/package-lock.json is missing, and it says what the site is built from",
    "Nie znaleziono npm. Zainstaluj Node.js 22.12 lub nowszy.": "npm was not found. Install Node.js 22.12 or newer.",
    "Bezpieczny instalator TryHackX Media Server": "The safe installer of TryHackX Media Server",
    "Prywatny katalog cache miniaturek; domyślnie runtime/thumbnails": "Private folder for thumbnails; runtime/thumbnails unless given",
    "Prywatny katalog cache napisów WebVTT; domyślnie runtime/subtitles": "Private folder for WebVTT subtitles; runtime/subtitles unless given",
    "Ścieżka do FFmpeg lub nazwa polecenia": "Path of FFmpeg, or the name of the command",
    "Publiczny adres aplikacji, np. https://twoj.host/ (domyślnie katalog główny)": "Public address of the site, for example https://your.host/ (the root unless given)",
    "Adresy reverse proxy przed serwerem, po przecinku (patrz docs/PUBLIC-EXPOSURE.md)": "Addresses of the reverse proxies in front of the server, separated by commas (see docs/PUBLIC-EXPOSURE.md)",
    "Wykonaj reprodukowalny npm ci i produkcyjny build frontendu": "Also build the site with npm",
    "Zainstaluj również zależności testowe": "Also install what the tests need",
    "Instaluj z zakresów pyproject.toml zamiast z requirements*.lock (bez weryfikacji hashy)": "Install from the ranges of pyproject.toml instead of requirements*.lock (hashes are not checked)",
    "Instaluj z paczek pobranych wcześniej przez pip download, bez łączenia się z internetem": "Install from packages fetched earlier with pip download, without going to the internet",
    "Zastosuj migracje po instalacji": "Apply the migrations after the installation",
    "Nie pytaj filmweb.pl o gatunki i lata filmów": "Do not ask filmweb.pl for genres and years of films",
    "Tylko sprawdź istniejącą konfigurację, niczego nie zmieniaj": "Only check the configuration that is there, change nothing",
    "nie ma tego pliku": "there is no such file",
    "Popraw {path}: {problem}": "Correct {path}: {problem}",
    "Polecenie {name} zakończyło się kodem {code}. Szczegóły są wyżej.": "The command {name} ended with code {code}. The details are above.",
    "--config-only i --build-frontend nie mogą być użyte razem": "--config-only and --build-frontend cannot be used together",
    "Wymagany jest Python 3.11 lub nowszy": "Python 3.11 or newer is needed",
    "Port musi mieścić się w zakresie 1..65535": "A port must be between 1 and 65535",
    "Istniejąca konfiguracja jest nie do użycia: {problem}": "The configuration that is already there cannot be used: {problem}",
    "Popraw {path} albo usuń ten plik, a instalator utworzy nowy.": "Correct {path}, or delete the file and the installer makes a new one.",
    "Folder z muzyką": "Folder with music",
    "Folder z filmami": "Folder with films",
    "Podaj przynajmniej jedno źródło przez --root, --music-root lub --movies-root": "Give at least one folder with --root, --music-root or --movies-root",
    "Hasło konta {user} w bazie {name}: ": "Password of the account {user} in the database {name}: ",
    "Podaj hasło bazy w zmiennej MEDIA_SERVER_DB_PASSWORD. W poleceniu widziałby je każdy.":
        "Give the database password in the variable MEDIA_SERVER_DB_PASSWORD. In the command everybody would see it.",
    "Nie ma folderów: {missing}": "These folders do not exist: {missing}",
    "Konfiguracja już istnieje i zostaje bez zmian: {path}": "The configuration is already there and stays as it is: {path}",
    "Prywatna konfiguracja: {path}": "The private configuration: {path}",
    "Konfiguracja gotowa. Środowisko Pythona nie jest tworzone.": "The configuration is ready. No Python environment is made.",
    "Środowisko Pythona: {path}": "The Python environment: {path}",
    "Paczki Pythona z zakresów pyproject.toml, bez sprawdzania sum": "Python packages from the ranges of pyproject.toml, hashes not checked",
    "Paczki Pythona w wersjach z pliku .lock, ze sprawdzaniem sum": "Python packages in the versions of the .lock file, hashes checked",
    "Uwaga: część folderów z mediami jest teraz niedostępna (odłączony dysk?). Środowisko jest\ngotowe; podłącz dysk albo zmień foldery, a serwer zobaczy je przy następnym skanie.":
        "Note: some of the media folders are out of reach now (a drive unplugged?). The environment is\nready; connect the drive or change the folders, and the server sees them at its next scan.",
    "Kod {code}.": "Code {code}.",
    "Konfiguracja nie przeszła sprawdzenia. {reason}": "The configuration did not pass the check. {reason}",
    "Budowanie strony z frontend/package-lock.json": "Building the site from frontend/package-lock.json",
    "Gotowe. Co dalej (baza, Apache, start usługi): docs/{guide}": "Ready. What comes next (the database, Apache, starting the service): docs/{guide}",
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=_say("Bezpieczny instalator TryHackX Media Server"))
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--root", action="append", type=_root_argument, default=[], metavar="ID=PATH")
    parser.add_argument("--music-root")
    parser.add_argument("--movies-root")
    parser.add_argument(
        "--thumbnail-cache",
        type=Path,
        help=_say("Prywatny katalog cache miniaturek; domyślnie runtime/thumbnails"),
    )
    parser.add_argument(
        "--subtitle-cache",
        type=Path,
        help=_say("Prywatny katalog cache napisów WebVTT; domyślnie runtime/subtitles"),
    )

    parser.add_argument("--ffmpeg-path", default="ffmpeg", help=_say("Ścieżka do FFmpeg lub nazwa polecenia"))
    parser.add_argument(
        "--base-url",
        type=_base_url_argument,
        help=_say("Publiczny adres aplikacji, np. https://twoj.host/ (domyślnie katalog główny)"),
    )
    parser.add_argument(
        "--proxy-trusted",
        type=_proxy_trusted_argument,
        metavar="ADRESY",
        help=_say("Adresy reverse proxy przed serwerem, po przecinku (patrz docs/PUBLIC-EXPOSURE.md)"),
    )
    parser.add_argument("--no-title-lookup", action="store_true", help=_say("Nie pytaj filmweb.pl o gatunki i lata filmów"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db-host", default="127.0.0.1")
    parser.add_argument("--db-port", type=int, default=3306)
    parser.add_argument("--db-name", default="media_server")
    parser.add_argument("--db-user", default="media_server")
    parser.add_argument("--non-interactive", action="store_true")
    parser.add_argument("--config-only", action="store_true")
    parser.add_argument("--check-config", action="store_true", help=_say("Tylko sprawdź istniejącą konfigurację, niczego nie zmieniaj"))
    parser.add_argument(
        "--build-frontend",
        action="store_true",
        help=_say("Wykonaj reprodukowalny npm ci i produkcyjny build frontendu"),
    )
    parser.add_argument("--dev", action="store_true", help=_say("Zainstaluj również zależności testowe"))
    parser.add_argument(
        "--no-lock",
        action="store_true",
        help=_say("Instaluj z zakresów pyproject.toml zamiast z requirements*.lock (bez weryfikacji hashy)"),
    )
    parser.add_argument(
        "--packages",
        type=Path,
        metavar="KATALOG",
        help=_say("Instaluj z paczek pobranych wcześniej przez pip download, bez łączenia się z internetem"),
    )
    parser.add_argument("--migrate", action="store_true", help=_say("Zastosuj migracje po instalacji"))
    parser.add_argument("--dry-run", action="store_true")
    return parser


def _allow_polish_output() -> None:
    """Keep the diagnostics printable on a console that predates Unicode.

    Windows hands a fresh process the system code page, and stdout is strict:
    on any Western-European installation the first sentence containing "ż" ends
    the installer with a UnicodeEncodeError, several steps before it does
    anything useful. stderr escapes such characters by itself, stdout does not.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    _allow_polish_output()
    try:
        return _install(_parser().parse_args(argv))
    except (InstallError, ValueError) as exc:
        sys.stdout.flush()
        print(exc, file=sys.stderr)
    except subprocess.CalledProcessError as exc:
        sys.stdout.flush()
        name = Path(str(exc.cmd[0])).name
        print(_say("Polecenie {name} zakończyło się kodem {code}. Szczegóły są wyżej.", name=name, code=exc.returncode), file=sys.stderr)
    return 1


def _install(args: argparse.Namespace) -> int:
    if args.config_only and args.build_frontend:
        print(_say("--config-only i --build-frontend nie mogą być użyte razem"), file=sys.stderr)
        return 1
    if sys.version_info < (3, 11):
        print(_say("Wymagany jest Python 3.11 lub nowszy"), file=sys.stderr)
        return 1
    if not 1 <= args.port <= 65535 or not 1 <= args.db_port <= 65535:
        print(_say("Port musi mieścić się w zakresie 1..65535"), file=sys.stderr)
        return 1

    config_path = args.config.expanduser().resolve()
    config_exists = config_path.exists()

    roots = dict(args.root)
    if args.music_root:
        roots["music"] = _absolute_directory(args.music_root, "Music")
    if args.movies_root:
        roots["movies"] = _absolute_directory(args.movies_root, "Movies")
    password = os.environ.get("MEDIA_SERVER_DB_PASSWORD", "")
    if args.check_config:
        problem = _validate_existing_config(config_path) if config_exists else _say("nie ma tego pliku")
        if problem is not None:
            print(_say("Popraw {path}: {problem}", path=config_path, problem=problem), file=sys.stderr)
        return 0 if problem is None else 1
    if config_exists:
        # Re-runs (e.g. recreating .venv after moving the tree) never rewrite the private
        # config, so media roots and the database password are not demanded again —
        # but it is read now, so a placeholder or a stale path stops the run here
        # instead of after the environment and the frontend are already built.
        problem = _validate_existing_config(config_path)
        if problem is not None:
            print(_say("Istniejąca konfiguracja jest nie do użycia: {problem}", problem=problem), file=sys.stderr)
            print(_say("Popraw {path} albo usuń ten plik, a instalator utworzy nowy.", path=config_path), file=sys.stderr)
            return 1
    else:
        if not roots and not args.non_interactive:
            examples = ("D:/Muzyka", "D:/Filmy") if os.name == "nt" else ("/srv/media/muzyka", "/srv/media/filmy")
            for root_id, label, example in (("music", _say("Folder z muzyką"), examples[0]), ("movies", _say("Folder z filmami"), examples[1])):
                path = _prompt_path(label, example)
                if path is not None:
                    roots[root_id] = path
        if not roots:
            print(_say("Podaj przynajmniej jedno źródło przez --root, --music-root lub --movies-root"), file=sys.stderr)
            return 1

        if not password and not args.non_interactive:
            password = getpass.getpass(_say("Hasło konta {user} w bazie {name}: ", user=args.db_user, name=args.db_name))
        if not password:
            print(_say("Podaj hasło bazy w zmiennej MEDIA_SERVER_DB_PASSWORD. W poleceniu widziałby je każdy."), file=sys.stderr)
            return 1

    missing = [f"{root_id}={path}" for root_id, path in roots.items() if not path.is_dir()]
    if missing:
        print(_say("Nie ma folderów: {missing}", missing=", ".join(missing)), file=sys.stderr)
        return 1

    thumbnail_cache = (
        args.thumbnail_cache.expanduser().resolve()
        if args.thumbnail_cache is not None
        else (PROJECT_ROOT / "runtime" / "thumbnails").resolve()
    )
    subtitle_cache = (
        args.subtitle_cache.expanduser().resolve()
        if args.subtitle_cache is not None
        else (PROJECT_ROOT / "runtime" / "subtitles").resolve()
    )

    if config_exists:
        print(_say("Konfiguracja już istnieje i zostaje bez zmian: {path}", path=config_path))
    else:
        print(_say("Prywatna konfiguracja: {path}", path=config_path))
        if not args.dry_run:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            thumbnail_cache.mkdir(parents=True, exist_ok=True)
            subtitle_cache.mkdir(parents=True, exist_ok=True)

            _write_private_config(
                config_path, _build_config(args, roots, password, thumbnail_cache, subtitle_cache)
            )

    if args.config_only:
        print(_say("Konfiguracja gotowa. Środowisko Pythona nie jest tworzone."))
        return 0

    venv_path = PROJECT_ROOT / ".venv"
    python = _python_in_venv(venv_path)
    if not _venv_is_usable(python):
        print(_say("Środowisko Pythona: {path}", path=venv_path))
        if not args.dry_run:
            venv.EnvBuilder(with_pip=True, clear=True).create(venv_path)
    commands = _python_dependency_commands(python, dev=args.dev, no_lock=args.no_lock, packages=args.packages)
    if args.no_lock:
        print(_say("Paczki Pythona z zakresów pyproject.toml, bez sprawdzania sum"))
    else:
        print(_say("Paczki Pythona w wersjach z pliku .lock, ze sprawdzaniem sum"))
    if not args.dry_run:
        _run_pip(commands)
        check_command = [str(python), "-m", "media_server", "--config", str(config_path), "check"]
        checked = subprocess.run(
            check_command, cwd=PROJECT_ROOT, check=False, stderr=subprocess.PIPE, encoding="utf-8", errors="replace"
        )
        print(checked.stderr or "", end="", file=sys.stderr)
        if checked.returncode == 2:
            # `check` answers 2 for one thing only: a media folder it cannot see (a drive
            # unplugged, a share asleep). The environment is ready all the same, so an update
            # or a repair goes on instead of ending in a traceback.
            print(_say(
                "Uwaga: część folderów z mediami jest teraz niedostępna (odłączony dysk?). Środowisko jest\n"
                "gotowe; podłącz dysk albo zmień foldery, a serwer zobaczy je przy następnym skanie."
            ), file=sys.stderr)
        elif checked.returncode != 0:
            reason = (checked.stderr or "").strip().rpartition("\n")[2] or _say("Kod {code}.", code=checked.returncode)
            print(_say("Konfiguracja nie przeszła sprawdzenia. {reason}", reason=reason), file=sys.stderr)
            return checked.returncode
        if args.migrate:
            subprocess.run(
                [str(python), "-m", "media_server", "--config", str(config_path), "migrate"],
                cwd=PROJECT_ROOT,
                check=True,
            )

    if args.build_frontend:
        print(_say("Budowanie strony z frontend/package-lock.json"))
        if not args.dry_run:
            _build_frontend()

    print(_say("Gotowe. Co dalej (baza, Apache, start usługi): docs/{guide}", guide="INSTALL-WINDOWS.md" if os.name == "nt" else "INSTALL-DEBIAN.md"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
