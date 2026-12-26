from __future__ import annotations

import argparse
import dataclasses
import getpass
import json
import logging
import os
import re
import shutil
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

import pymysql
import uvicorn

from . import accounts
from .app import create_app
from .cacheprune import CACHES, PruneError, prune_caches
from .catalog import CatalogError, scan_catalog
from .config import PROJECT_ROOT, AppConfig, ConfigError, load_config
from .database import MigrationError, apply_migrations, check_database
from .maintenance import OPTIONAL_STEPS, STEPS, run_maintenance
from .metadata_worker import TIMEOUT_RANGE, MetadataWorkerError, run_metadata_worker
from .moved import MovedError, join_earlier_moves
from .observability import configure_logging, default_log_dir
from .priority import io_priority
from .probe import ProbeError, ffprobe_for
from .roots import list_roots, sync_roots
from .security import MAX_TOKEN_BYTES, GrantItem, seal_grant
from .title_worker import TitleWorkerError, clear_episode_years, enqueue_only, lookups_stopped, run_title_lookups


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="media-server", description="TryHackX Media Server")
    parser.add_argument("--config", help="Ścieżka do config.local.toml")
    commands = parser.add_subparsers(dest="command")

    commands.add_parser("serve", help="Uruchom usługę transferową")
    check = commands.add_parser("check", help="Sprawdź konfigurację i źródła")
    check.add_argument("--database", action="store_true", help="Sprawdź również połączenie z bazą")

    migrate = commands.add_parser("migrate", help="Zastosuj oczekujące migracje jednej bazy")
    migrate.add_argument("--dir", type=Path, help="Katalog migracji")
    migrate.add_argument(
        "--as-user",
        metavar="KONTO",
        help=(
            "Konto bazy z prawem DDL, którym wykonać migracje (np. root) — konto aplikacji ma tylko DML."
            " Hasło: pytanie bez echa albo --password-stdin"
        ),
    )
    migrate.add_argument(
        "--password-stdin",
        action="store_true",
        help="Czytaj hasło konta --as-user z pierwszej linii standardowego wejścia (może być puste)",
    )

    scan = commands.add_parser("scan", help="Sprawdź, co się zmieniło w źródle, albo zapisz to w katalogu")
    scan.add_argument("--root", required=True, help="Źródło z pliku ustawień, np. music")
    scan.add_argument("--kind", required=True, choices=("music", "movies", "mixed"))
    scan.add_argument("--metadata", action="store_true", help="Dodaj nowe i zmienione pliki do kolejki odczytu tagów")
    scan.add_argument("--batch-size", type=int, default=500)
    scan.add_argument("--apply", action="store_true", help="Zapisz zmiany (bez tego tylko raport)")
    scan.add_argument("--allow-mass-missing", action="store_true", help="Potwierdź, że zniknęła większość plików")
    scan.add_argument(
        "--fingerprint-limit",
        type=int,
        default=2000,
        help="Dla ilu plików bez odcisku treści policzyć go w tym przebiegu (0..100000, domyślnie 2000)",
    )

    join = commands.add_parser(
        "join-moved",
        help="Połącz oceny i postęp z plikami, którym dawniej zmieniono nazwę",
        description=(
            "Skan sam rozpoznaje plik pod nową nazwą. To polecenie szuka tego, co zostało po zmianach nazw i po bibliotekach"
            " dodanych od nowa, zanim skany to umiały. Bez --apply niczego nie zapisuje, tylko wypisuje, co z czym połączy"
            " i czego nie ruszy. Przed --apply zrób kopię bazy: cofa je tylko kopia."
        ),
    )
    join.add_argument("--apply", action="store_true", help="Połącz (bez tego tylko lista)")

    years = commands.add_parser(
        "clear-episode-years",
        help="Zdejmij odcinkom seriali rok, w którym serial się zaczął",
        description=(
            "Dawniej każdy odcinek dostawał z Filmwebu rok pierwszego sezonu. To polecenie zostawia rok zapisany w nazwie pliku"
            " albo folderu, a bez niego żaden. Lat wpisanych ręcznie nie rusza. Bez --apply tylko liczy. Przed --apply zrób kopię bazy."
        ),
    )
    years.add_argument("--apply", action="store_true", help="Zapisz (bez tego tylko liczba)")

    roots = commands.add_parser(
        "roots",
        help="Źródła mediów: lista oraz zapisanie rodzaju bez skanowania",
        description=(
            "Rodzaj źródła (music, movies, mixed) zapisuje zwykle pierwszy skan. `roots sync` zapisuje go"
            " bez skanowania — przebieg okresowy zajmie się resztą w tle — a z --disable-unconfigured"
            " wyłącza źródła, których nie ma już w konfiguracji (niczego nie usuwa)."
        ),
    )
    roots_commands = roots.add_subparsers(dest="roots_command", required=True)
    roots_commands.add_parser("list", help="Źródła z konfiguracji i z katalogu, z rodzajem")
    roots_sync = roots_commands.add_parser("sync", help="Zapisz rodzaj źródeł bez skanowania")
    roots_sync.add_argument("--kind", action="append", default=[], metavar="ID=RODZAJ")
    roots_sync.add_argument(
        "--disable-unconfigured",
        action="store_true",
        help="Wyłącz źródła zapisane w katalogu, których nie ma już w konfiguracji",
    )

    metadata_worker = commands.add_parser(
        "metadata-worker", help="Odczytaj tagi muzyki i dane filmów z kolejki"
    )
    metadata_worker.add_argument("--limit", type=int, default=100)
    metadata_worker.add_argument("--timeout-seconds", type=float, default=15.0)
    metadata_worker.add_argument("--minutes", type=float, help="Stop after this many minutes; the rest waits for the next run")

    title_worker = commands.add_parser(
        "title-worker", help="Znajdź gatunek i rok filmów i seriali w Filmwebie"
    )
    title_worker.add_argument("--root", required=True, help="Źródło z pliku ustawień, np. movies")
    title_worker.add_argument("--limit", type=int, default=50, help="Ile tytułów sprawdzić w tym przebiegu")
    title_worker.add_argument(
        "--min-interval", type=float, default=1.2, help="Ile sekund czekać między zapytaniami"
    )
    title_worker.add_argument("--enqueue-only", action="store_true", help="Dodaj tytuły do kolejki i zakończ")

    maintenance = commands.add_parser(
        "maintenance", help="Jeden przebieg okresowy: skan, kolejka metadanych, gatunki filmów"
    )
    maintenance.add_argument(
        "--only",
        help=(
            f"Lista kroków rozdzielona przecinkami spośród: {', '.join(STEPS)}"
            f" (domyślnie wszystkie te) oraz na życzenie: {', '.join(OPTIONAL_STEPS)}"
        ),
    )
    maintenance.add_argument("--scan-batch", type=int, default=500)
    maintenance.add_argument("--metadata-limit", type=int, default=100000, help="Ile plików odczytać najwyżej (domyślnie cała kolejka)")
    maintenance.add_argument("--metadata-minutes", type=float, default=120, help="Po ilu minutach zostawić resztę następnej nocy")
    maintenance.add_argument("--metadata-timeout-seconds", type=float, default=15.0)
    maintenance.add_argument("--titles-limit", type=int, default=50)
    maintenance.add_argument(
        "--titles-min-interval", type=float, default=1.2, help="Odstęp między zapytaniami do Filmwebu"
    )
    maintenance.add_argument("--loudness-minutes", type=float, default=60, help="Przez ile minut mierzyć głośność utworów (0: wcale)")

    prune = commands.add_parser(
        "cache-prune",
        help="Pokaż (a z --apply usuń) wpisy pamięci podręcznych, o które nie zapyta już żaden plik",
        description=(
            "Miniatury, napisy obrazkowe i napisy WebVTT są nazwane skrótem pliku, z którego powstały."
            " Po zmianie, przeniesieniu albo skasowaniu pliku stary wpis zostaje na zawsze. Bez --apply"
            " polecenie niczego nie usuwa: liczy i pokazuje przykłady."
        ),
    )
    prune.add_argument("--apply", action="store_true", help="Usuń zbędne wpisy (bez tego tylko raport)")
    prune.add_argument(
        "--grace-days", type=float, default=7.0, help="Wpisy młodsze niż tyle dni zostają (domyślnie 7)"
    )
    prune.add_argument("--only", help=f"Lista rozdzielona przecinkami spośród: {', '.join(CACHES)}")
    prune.add_argument(
        "--allow-mass-delete",
        action="store_true",
        help="Potwierdź usunięcie ponad połowy wpisów jednej pamięci podręcznej",
    )

    account = commands.add_parser(
        "account-create",
        help="Załóż konto — na świeżej instalacji pierwsze, z rolą super_admin",
        description=(
            "Zakłada aktywne, potwierdzone konto w systemowej grupie user. Hasło nigdy nie idzie"
            " w wierszu polecenia: pytanie bez echa albo --password-stdin (pierwsza linia wejścia)."
        ),
    )
    account.add_argument("--username", required=True, help="3-32 znaki: litery, cyfry, . _ -")
    account.add_argument("--email", help="Adres e-mail (opcjonalny)")
    account.add_argument("--role", choices=accounts.ROLES, default="super_admin")
    password = commands.add_parser(
        "account-password",
        help="Ustaw nowe hasło istniejącego konta, na przykład po zapomnianym",
        description="Ustawia nowe hasło, wylogowuje konto ze wszystkich urządzeń i unieważnia wysłane do niego linki.",
    )
    password.add_argument("--username", required=True)
    for command in (account, password):
        command.add_argument(
            "--password-stdin", action="store_true", help="Czytaj hasło z pierwszej linii standardowego wejścia"
        )
        command.add_argument("--php", help="Plik wykonywalny PHP, który liczy skrót hasła (domyślnie php z PATH)")

    token = commands.add_parser("token", help="Wygeneruj token diagnostyczny")
    token_commands = token.add_subparsers(dest="token_kind", required=True)
    file_token = token_commands.add_parser("file")
    file_token.add_argument("root")
    file_token.add_argument("path")
    file_token.add_argument("--name")
    file_token.add_argument("--ttl", type=int, default=300)
    file_token.add_argument("--inline", action="store_true")
    file_token.add_argument(
        "--purpose",
        choices=("play", "thumb", "compat"),
        help="Cel tokenu inline (domyślnie play); bez --inline token jest zawsze pobraniem (download)",
    )
    file_token.add_argument("--subject")
    file_token.add_argument("--max-streams", type=int, default=0, help="Limit równoczesnych strumieni trybu zgodnego")
    file_token.add_argument("--max-downloads", type=int, default=0, help="Limit równoczesnych pobrań konta")

    archive_token = token_commands.add_parser("archive")
    archive_token.add_argument("--item", action="append", required=True, metavar="ROOT=RELATIVE_PATH")
    archive_token.add_argument("--name", default="media.zip")
    archive_token.add_argument("--ttl", type=int, default=300)
    archive_token.add_argument("--subject")
    archive_token.add_argument("--max-downloads", type=int, default=0, help="Limit równoczesnych pobrań konta")
    return parser


def _load(selected: str | None) -> AppConfig:
    return load_config(selected)


def _ffmpeg_report(config: AppConfig) -> dict[str, str | bool | None]:
    """
    Whether the two binaries the media features stand on are actually reachable.

    Without them the installation still passes every other check — the service
    starts, the catalogue scans, the frontend builds — and then quietly produces
    no thumbnails, no video facts, no picture subtitles and no compatibility
    streams. That is worth one line of output rather than a discovery weeks later.
    """
    configured = config.stereo.ffmpeg_path
    if configured is None:
        return {"configured": None, "ffmpeg": None, "ffprobe": None}
    executable = Path(configured)
    resolved = str(executable) if executable.is_absolute() and executable.exists() else shutil.which(configured)
    probe = ffprobe_for(configured)
    return {"configured": configured, "ffmpeg": resolved, "ffprobe": str(probe) if probe else None}


def _thumbnail_folder_report(config: AppConfig) -> dict[str, str | bool | None]:
    folder = config.thumbnails.cache_path
    if folder is None:
        return {"path": None, "ready": None}
    return {"path": str(folder), "ready": folder.is_dir() and os.access(folder, os.W_OK)}


def _normalised_base(value: str) -> str:
    """The path part of a base, always with one trailing slash: `/`, `/media-next/`."""
    path = urlsplit(value).path or "/"
    return path if path.endswith("/") else path + "/"


def _app_base_report(config: AppConfig) -> dict[str, str | bool | None]:
    """
    Whether the two halves of "where the application lives" still say the same thing.

    The frontend is built with a base (`MEDIA_APP_BASE`, the root unless asked
    otherwise) and the bridge builds activation, guest and digest links from
    `[app] base_url`. Nothing connects them, and a disagreement fails in the one
    place nobody is watching: the link inside an e-mail. The application looks
    perfect, and a stranger who tries to sign up lands on a 404 — a failure that
    only shows up as nobody ever registering.
    """
    built_page = PROJECT_ROOT / "public" / "assets" / "build" / "index.html"
    if not built_page.is_file():
        # No build here — a release that ships prebuilt assets, or a checkout
        # that has not run one yet. Nothing to compare, nothing to warn about.
        return {"built": None, "configured": None, "agree": None}
    match = re.search(r'name="media-app-base"\s+content="([^"]*)"', built_page.read_text(encoding="utf-8"))
    built = _normalised_base(match.group(1)) if match else None

    configured_raw: str | None = None
    try:
        raw = tomllib.loads(config.source_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        raw = {}
    section = raw.get("app")
    if isinstance(section, dict) and isinstance(section.get("base_url"), str):
        configured_raw = section["base_url"]
    # Matches the bridge's own default when the section is absent.
    configured = _normalised_base(configured_raw or "/")

    return {
        "built": built,
        "configured": configured_raw or "/",
        "agree": None if built is None else built == configured,
    }


def _check(config: AppConfig, with_database: bool) -> int:
    roots = {}
    ready = True
    for root_id, path in config.roots.items():
        exists = path.exists() and path.is_dir()
        roots[root_id] = {"ready": exists}
        ready = ready and exists
    database_status = "not_checked"
    if with_database:
        check_database(config.database)
        database_status = "ready"
    ffmpeg = _ffmpeg_report(config)
    thumbnails = _thumbnail_folder_report(config)
    app_base = _app_base_report(config)
    long_paths = _long_paths_allowed()
    print(json.dumps(
        {
            "config": str(config.source_path),
            "roots": roots,
            "database": database_status,
            "ffmpeg": ffmpeg,
            "thumbnails": thumbnails,
            "app_base": app_base,
            "bridge_errors": config.bridge_errors,
            "bridge_warnings": config.bridge_warnings,
            "long_paths": long_paths,
        },
        ensure_ascii=False,
        indent=2,
    ))
    for problem in config.bridge_errors:
        print(f"Błąd: {problem}. Strona nie ruszy, dopóki to stoi w {config.source_path}.", file=sys.stderr)
    for problem in config.bridge_warnings:
        print(f"Uwaga: {problem}.", file=sys.stderr)
    if long_paths is False:
        print(
            "Uwaga: Windows na tym komputerze nie otwiera ścieżek dłuższych niż 260 znaków, więc części albumów\n"
            "o długich nazwach nie będzie widać albo nie zagrają. Włącza to jedno polecenie w PowerShellu\n"
            "uruchomionym jako administrator, a potem ponowne uruchomienie serwera:\n"
            f"  Set-ItemProperty 'HKLM:\\{_LONG_PATHS_KEY}' LongPathsEnabled 1",
            file=sys.stderr,
        )
    # A warning, not a failure: a catalogue-only installation is a legitimate
    # state, and refusing to start over a missing optional binary would be worse
    # than saying plainly what stops working.
    if ffmpeg["ffmpeg"] is None or ffmpeg["ffprobe"] is None:
        print(
            "Uwaga: nie znaleziono FFmpeg/ffprobe — bez nich nie ma miniatur, danych o ścieżkach\n"
            "wideo, napisów obrazkowych ani trybu zgodnego. Wskaż je przez stereo.ffmpeg_path\n"
            "albo dopisz do PATH.",
            file=sys.stderr,
        )
    if thumbnails["ready"] is False:
        print(
            f"Uwaga: folder na miniatury nie istnieje albo nie da się w nim pisać: {thumbnails['path']}\n"
            "Usługa spróbuje go założyć przy pierwszej miniaturze.",
            file=sys.stderr,
        )
    if config.retired:
        print(
            f"Uwaga: te ustawienia nic już nie robią, można je usunąć z {config.source_path}:\n"
            f"{', '.join(config.retired)}.",
            file=sys.stderr,
        )
    if app_base["agree"] is False:
        print(
            f"Uwaga: front zbudowany dla {app_base['built']}, a [app] base_url wskazuje\n"
            f"{app_base['configured']} — linki aktywacyjne i gościnne prowadzą obok aplikacji.\n"
            "Zbuduj front z tą samą ścieżką (MEDIA_APP_BASE) albo popraw base_url.",
            file=sys.stderr,
        )
    return 0 if ready and not config.bridge_errors else 2


_LONG_PATHS_KEY = r"SYSTEM\CurrentControlSet\Control\FileSystem"


def _long_paths_allowed() -> bool | None:
    """None outside Windows, where there is no such limit."""
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _LONG_PATHS_KEY) as key:
            return winreg.QueryValueEx(key, "LongPathsEnabled")[0] == 1
    except OSError:
        return False


def _title_worker(args: argparse.Namespace, config: AppConfig) -> int:
    """
    Open lookup rows for a root, then work through some of them.

    Enqueueing and looking up are one command because they are one intention —
    "find out what these films are" — but --enqueue-only exists so the size of
    the queue can be seen before a single request leaves the machine.
    """
    cache_path = PROJECT_ROOT / "runtime" / "filmweb-cache"
    if args.enqueue_only:
        report = {"status": "queued", "opened": enqueue_only(config.database, args.root)}
    elif stopped := lookups_stopped(config):
        report = {"status": "switched_off", "reason": stopped}
    else:
        report = run_title_lookups(
            database=config.database,
            root_slug=args.root,
            cache_path=cache_path,
            limit=args.limit,
            min_interval=args.min_interval,
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _bounded(value: float, name: str, minimum: float, maximum: float) -> None:
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} musi mieścić się w zakresie {minimum:g}..{maximum:g}")


def _maintenance(args: argparse.Namespace, config: AppConfig) -> int:
    """
    One scheduled run of everything that has to happen regularly.

    Exits non-zero when any step failed, so a systemd timer or a scheduled task
    reports it instead of quietly succeeding every night; the report still lists
    what did work, because a failed lookup does not undo a finished scan.
    """
    steps = STEPS
    if args.only:
        steps = tuple(name.strip() for name in args.only.split(",") if name.strip())
        unknown = sorted(set(steps) - set(STEPS) - set(OPTIONAL_STEPS))
        if unknown:
            raise ValueError("Nieznane kroki: " + ", ".join(unknown))
    # Sprawdzane tutaj, a nie w środku przebiegu: workery mają własne zakresy
    # i odrzucają złą wartość dopiero, gdy do nich dojdzie — czyli po skanie
    # i kolejce metadanych, które zdążyły już zrobić swoje.
    _bounded(args.scan_batch, "--scan-batch", 10, 5000)
    _bounded(args.metadata_limit, "--metadata-limit", 1, 100000)
    _bounded(args.metadata_minutes, "--metadata-minutes", 1, 1440)
    _bounded(args.metadata_timeout_seconds, "--metadata-timeout-seconds", *TIMEOUT_RANGE)
    _bounded(args.titles_limit, "--titles-limit", 0, 5000)
    _bounded(args.titles_min_interval, "--titles-min-interval", 0, 60)
    _bounded(args.loudness_minutes, "--loudness-minutes", 0, 600)
    report = run_maintenance(
        config=config,
        steps=steps,
        # The scheduled run names no steps; one that does asked for exactly those.
        weekly=not args.only,
        scan_batch_size=args.scan_batch,
        metadata_limit=args.metadata_limit,
        metadata_minutes=args.metadata_minutes,
        metadata_timeout_seconds=args.metadata_timeout_seconds,
        titles_limit=args.titles_limit,
        titles_min_interval=args.titles_min_interval,
        loudness_minutes=args.loudness_minutes,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "ok" else 1


def _read_password(from_stdin: bool) -> str:
    """The new password, from a prompt without echo or from the first line of stdin."""
    if from_stdin:
        raw = sys.stdin.buffer.readline()
        try:
            # A pipe from PowerShell may open with a byte-order mark.
            password = raw.decode("utf-8").removeprefix("\ufeff").rstrip("\r\n")
        except UnicodeDecodeError as exc:
            raise accounts.AccountError("Hasło na wejściu nie jest poprawnym UTF-8.") from exc
        return accounts.validate_password(password)
    if not sys.stdin.isatty():
        raise accounts.AccountError("Brak terminala do zapytania o hasło — podaj je przez --password-stdin.")
    try:
        first = getpass.getpass(f"Hasło (co najmniej {accounts.MINIMUM_PASSWORD_LENGTH} znaków): ")
        accounts.validate_password(first)
        if getpass.getpass("Powtórz hasło: ") != first:
            raise accounts.AccountError("Hasła nie są identyczne.")
    except EOFError as exc:
        raise accounts.AccountError("Przerwano, niczego nie zapisano.") from exc
    return first


def _migration_account(args: argparse.Namespace, config: AppConfig):
    """The account migrations run as: the application's own, or the one named with --as-user.

    The application account holds data rights only, so on an installation set up
    the way the guides say, ``migrate`` as that account stops at the first
    ``CREATE TABLE``. The administrator's password is taken like every other
    password here: never from the command line.
    """
    if not args.as_user:
        if args.password_stdin:
            raise ValueError("--password-stdin dotyczy konta podanego przez --as-user")
        return config.database
    if args.password_stdin:
        raw = sys.stdin.buffer.readline()
        try:
            password = raw.decode("utf-8").removeprefix("\ufeff").rstrip("\r\n")
        except UnicodeDecodeError as exc:
            raise ValueError("Hasło na wejściu nie jest poprawnym UTF-8.") from exc
    elif sys.stdin.isatty():
        password = getpass.getpass(f"Hasło konta {args.as_user} (puste = brak hasła): ")
    else:
        raise ValueError("Brak terminala do zapytania o hasło — podaj je przez --password-stdin.")
    return dataclasses.replace(config.database, user=args.as_user, password=password)


def _roots(args: argparse.Namespace, config: AppConfig) -> int:
    if args.roots_command == "list":
        report = list_roots(config)
    else:
        kinds: dict[str, str] = {}
        for raw in args.kind:
            root_id, separator, kind = raw.partition("=")
            if not separator or not root_id or not kind:
                raise ValueError("--kind wymaga formatu ID=RODZAJ, np. music=music")
            kinds[root_id.strip().lower()] = kind.strip().lower()
        report = sync_roots(config, kinds, disable_unconfigured=args.disable_unconfigured)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _account_create(args: argparse.Namespace, config: AppConfig) -> int:
    username = accounts.validate_username(args.username)
    email = accounts.validate_email(args.email)
    php = accounts.resolve_php(args.php)
    password = _read_password(args.password_stdin)
    password_hash = accounts.php_password_hash(password, php)
    user_id = accounts.create_account(
        config.database, username=username, email=email, password_hash=password_hash, role=args.role
    )
    print(json.dumps({"status": "created", "id": user_id, "username": username, "role": args.role}, ensure_ascii=False))
    return 0


def _account_password(args: argparse.Namespace, config: AppConfig) -> int:
    username = accounts.validate_username(args.username)
    php = accounts.resolve_php(args.php)
    password_hash = accounts.php_password_hash(_read_password(args.password_stdin), php)
    user_id = accounts.change_password(config.database, username=username, password_hash=password_hash)
    print(json.dumps({"status": "changed", "id": user_id, "username": username}, ensure_ascii=False))
    return 0


def _diagnostic_token(args: argparse.Namespace, config: AppConfig) -> int:
    purpose = None
    if args.token_kind == "file":
        items = [GrantItem(root=args.root, path=args.path)]
        name = args.name or Path(args.path.replace("\\", "/")).name or "media"
        kind = "file"
        disposition = "inline" if args.inline else "attachment"
        if args.purpose is not None:
            if not args.inline:
                raise ValueError("--purpose dotyczy tokenu inline; pobranie ma zawsze cel download")
            purpose = args.purpose
    else:
        items = []
        for raw in args.item:
            root, separator, relative = raw.partition("=")
            if not separator or not root or not relative:
                raise ValueError("--item wymaga formatu ROOT=RELATIVE_PATH")
            items.append(GrantItem(root=root, path=relative))
        name = args.name
        kind = "archive"
        disposition = "attachment"
    token = seal_grant(
        key=config.security.transfer_key,
        kind=kind,
        items=items,
        download_name=name,
        ttl_seconds=args.ttl,
        disposition=disposition,
        subject=args.subject,
        max_streams=getattr(args, "max_streams", 0),
        max_downloads=args.max_downloads,
        purpose=purpose,
    )
    if len(token.encode("utf-8")) > MAX_TOKEN_BYTES:
        raise ValueError("Token przekracza skonfigurowany limit; użyj mniejszego zestawu")
    print(token)
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Reports go out as JSON with ensure_ascii=False, so one Polish file
        # name — or one diagnostic — is enough to end the command with a
        # UnicodeEncodeError on a console still using the system code page.
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    parser = _parser()
    args = parser.parse_args(argv)
    command = args.command or "serve"
    try:
        config = _load(args.config)
        if command == "serve":
            configure_logging(default_log_dir(config.source_path))
            logging.getLogger("media_server").info(
                "service starting",
                # What it reads the disks at: a scheduled task's default starts it
                # below normal, which every FFmpeg it starts inherits (priority.py).
                extra={"event": "service_starting", "io_priority": io_priority()},
            )
            uvicorn.run(
                create_app(config),
                host=config.server.host,
                port=config.server.port,
                access_log=False,
                server_header=False,
                proxy_headers=False,
                log_config=None,
                # An open film is one long answer; without a limit stopping would wait for its end.
                timeout_graceful_shutdown=5,
            )
            return 0
        if command == "check":
            return _check(config, args.database)
        if command == "migrate":
            migration_dir = args.dir or Path(__file__).resolve().parents[2] / "migrations"
            applied = apply_migrations(_migration_account(args, config), migration_dir)
            print(json.dumps({"applied": applied, "status": "ok"}, indent=2))
            return 0
        if command == "scan":
            root_path = config.roots.get(args.root)
            if root_path is None:
                raise ValueError("Folder tego źródła nie istnieje")
            # Two reads per file (the first and last 64 KiB), about 30 ms each on
            # a spinning disk: a backlog of thousands is minutes, not a night.
            _bounded(args.fingerprint_limit, "--fingerprint-limit", 0, 100000)
            report = scan_catalog(
                database=config.database,
                root_slug=args.root,
                root_path=root_path,
                root_kind=args.kind,
                apply=args.apply,
                metadata_enabled=args.metadata,
                batch_size=args.batch_size,
                allow_mass_missing=args.allow_mass_missing,
                fingerprint_limit=args.fingerprint_limit,
            )
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if command == "join-moved":
            print(json.dumps(join_earlier_moves(database=config.database, apply=args.apply), ensure_ascii=False, indent=2))
            return 0
        if command == "clear-episode-years":
            print(json.dumps(clear_episode_years(config.database, apply=args.apply), ensure_ascii=False, indent=2))
            return 0
        if command == "roots":
            return _roots(args, config)
        if command == "metadata-worker":
            report = run_metadata_worker(
                database=config.database,
                roots=config.roots,
                limit=args.limit,
                minutes=args.minutes,
                timeout_seconds=args.timeout_seconds,
                ffprobe_path=ffprobe_for(config.stereo.ffmpeg_path),
            )
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if command == "title-worker":
            return _title_worker(args, config)
        if command == "maintenance":
            return _maintenance(args, config)
        if command == "cache-prune":
            only = CACHES
            if args.only:
                only = tuple(name.strip() for name in args.only.split(",") if name.strip())
            report = prune_caches(
                config=config,
                apply=args.apply,
                grace_days=args.grace_days,
                allow_mass_delete=args.allow_mass_delete,
                only=only,
            )
            print(json.dumps(report, ensure_ascii=False, indent=2))
            # "skipped" (a source is not mounted) and "partial" (a cache was left
            # alone because most of it looked stale) both want a person to look.
            return 0 if report["status"] == "ok" else 1
        if command == "token":
            return _diagnostic_token(args, config)
        if command == "account-create":
            return _account_create(args, config)
        if command == "account-password":
            return _account_password(args, config)
        parser.error("Nieznane polecenie")
    except (
        CatalogError,
        ConfigError,
        MetadataWorkerError,
        MigrationError,
        MovedError,
        PruneError,
        TitleWorkerError,
        OSError,
        ProbeError,
        ValueError,
    ) as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
        return 1
    except pymysql.MySQLError as exc:
        # A database that is down, or an account it refuses: said in one line.
        # It used to leave as a traceback, which reads like a bug in the program.
        print(f"Błąd bazy danych: {exc}", file=sys.stderr)
        return 1
    return 1


# `python -m media_server.cli …` runs this module as a script; without the guard it
# defined `main` and returned without doing anything (`python -m media_server`
# goes through __main__.py, which always had one).
if __name__ == "__main__":
    raise SystemExit(main())
