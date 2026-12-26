"""MySQL-backed harness for the PHP bridge (``tests/test_bridge_*.py``).

The bridge classes speak MySQL (``ON DUPLICATE KEY``, ``JSON_EXTRACT``, ``FOR UPDATE``, generated
columns), so SQLite cannot stand in for it. This harness gives them a database of their own:

* ``media_server_test`` on the server ``MEDIA_SERVER_TEST_DB_PORT`` names (host, name, user and
  password have variables of the same shape), **never** the installation's database: without
  a named port nothing is tried, and a name that does not end with ``_test`` is refused;
* created when it is missing and then dropped at the end, rebuilt from ``migrations/`` once per
  session and emptied before every test;
* a tiny library of real (empty) files catalogued by the real scanner;
* the classes run in a PHP process, and the bridge itself behind PHP's built-in server.

Everything skips cleanly when PHP, MySQL or the port is not there, so the gate on a machine
without MySQL passes without them; with ``MEDIA_SERVER_TEST_DB_REQUIRED=1`` (CI) the same is a
failure. Runs side by side need a ``MEDIA_SERVER_TEST_DB_NAME`` each.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import http.cookiejar
import itertools
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable

import pymysql
import pytest
from php_runner import PHP_INTEGRATION, php_binary, run_php, unavailable

from media_server.catalog import scan_catalog
from media_server.config import DatabaseConfig
from media_server.database import SQL_MODE, apply_migrations

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = PROJECT_ROOT / "migrations"

# Filled by migrations and never touched by a test.
_KEPT_TABLES = frozenset({"schema_migrations", "media_genres"})
# Filled by migrations and changed by tests: emptied and refilled from a snapshot.
_RESTORED_TABLES = ("permission_groups", "app_settings")

# How long a second run on the same database waits for the first one to finish.
_BUSY_SECONDS = 300

# The password every test account shares; hashed once per session by PHP itself.
TEST_PASSWORD = "correct horse battery staple"


def database_config() -> DatabaseConfig:
    port = os.environ.get("MEDIA_SERVER_TEST_DB_PORT", "")
    if not port:
        unavailable("MEDIA_SERVER_TEST_DB_PORT nie jest ustawione, a testy nie zgadują, której bazy wolno im użyć")
    name = os.environ.get("MEDIA_SERVER_TEST_DB_NAME", "media_server_test")
    if re.fullmatch(r"[A-Za-z0-9_]+_test", name) is None:
        unavailable("MEDIA_SERVER_TEST_DB_NAME musi kończyć się na _test — testy nie dotykają żadnej innej bazy")
    return DatabaseConfig(
        host=os.environ.get("MEDIA_SERVER_TEST_DB_HOST", "127.0.0.1"),
        port=int(port),
        name=name,
        user=os.environ.get("MEDIA_SERVER_TEST_DB_USER", "root"),
        password=os.environ.get("MEDIA_SERVER_TEST_DB_PASSWORD", ""),
    )


class BridgeDatabase:
    """The test database: rebuilt once, emptied per test, with a few inserts worth naming."""

    def __init__(self, config: DatabaseConfig) -> None:
        self.config = config
        self.created = False
        try:
            self.connection = pymysql.connect(
                host=config.host, port=config.port, user=config.user, password=config.password,
                charset="utf8mb4", autocommit=True,
                connect_timeout=3, read_timeout=60, write_timeout=60,
                cursorclass=pymysql.cursors.DictCursor,
                init_command=f"SET SESSION sql_mode = '{SQL_MODE}'",
            )
            # Before the database is looked at: the run that made it also drops it.
            self._wait_for_our_turn()
            if not self.rows("SELECT 1 FROM information_schema.schemata WHERE schema_name = %s", (config.name,)):
                self.execute(f"CREATE DATABASE `{config.name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
                self.created = True
            self.connection.select_db(config.name)
        except pymysql.MySQLError as error:
            unavailable(f"baza testowa {config.name} jest niedostępna ({error.args[0]})")
        self._snapshot: dict[str, list[dict[str, Any]]] = {}
        self._tables: list[str] = []
        self.password_hash = ""
        # Where the server sees this machine: "localhost" beside it, a network address in front of a container.
        self._client_host = str(self.value("SELECT SUBSTRING_INDEX(USER(), '@', -1)"))
        # The account PHP connects with: data only, like the application's own
        # (migrations run as an administrator, the bridge never does).
        self.app_user = ""
        self.app_password = ""

    # -- session set-up ---------------------------------------------------

    def rebuild(self) -> None:
        """Drop every table and run the migrations: the schema under test is the one in the tree."""
        with self.connection.cursor() as cursor:
            cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
            cursor.execute("SHOW FULL TABLES WHERE Table_type = 'BASE TABLE'")
            for row in cursor.fetchall():
                cursor.execute(f"DROP TABLE `{next(iter(row.values()))}`")
            cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
        apply_migrations(self.config, MIGRATIONS)
        with self.connection.cursor() as cursor:
            cursor.execute("SHOW FULL TABLES WHERE Table_type = 'BASE TABLE'")
            self._tables = [str(next(iter(row.values()))) for row in cursor.fetchall()]
        for table in _RESTORED_TABLES:
            self._snapshot[table] = self.rows(f"SELECT * FROM `{table}`")
        self._prepare_app_account()
        self.password_hash = run_php("-r", "echo password_hash(stream_get_contents(STDIN), PASSWORD_DEFAULT);", input=TEST_PASSWORD, check=True).stdout.strip()

    def _prepare_app_account(self) -> None:
        """The bridge refuses an empty database password, and should not test as an administrator.

        Either the environment names an account that already exists
        (``MEDIA_SERVER_TEST_DB_APP_USER`` / ``_APP_PASSWORD``), or one is made for
        this database and this session alone, with data rights on nothing else.
        """
        named = os.environ.get("MEDIA_SERVER_TEST_DB_APP_USER", "")
        if named:
            self.app_user = named
            self.app_password = os.environ.get("MEDIA_SERVER_TEST_DB_APP_PASSWORD", "")
            return
        user = self._own_name("ms_test_")
        password = secrets.token_urlsafe(24)
        try:
            with self.connection.cursor() as cursor:
                cursor.execute(f"CREATE USER IF NOT EXISTS '{user}'@%s IDENTIFIED BY %s", (self._client_host, password))
                cursor.execute(f"ALTER USER '{user}'@%s IDENTIFIED BY %s", (self._client_host, password))
                cursor.execute(
                    f"GRANT SELECT, INSERT, UPDATE, DELETE ON `{self.config.name}`.* TO '{user}'@%s", (self._client_host,)
                )
        except pymysql.MySQLError as error:
            unavailable(f"nie można przygotować konta bazy testowej ({error.args[0]})")
        self.app_user = user
        self.app_password = password

    def _wait_for_our_turn(self) -> None:
        deadline = time.monotonic() + _BUSY_SECONDS
        while self.value("SELECT GET_LOCK(%s, 20)", (self._own_name("tryhackx_media_test_"),)) != 1:
            if time.monotonic() > deadline:
                pytest.fail(f"baza testowa {self.config.name} jest zajęta przez inny przebieg testów", pytrace=False)

    def _own_name(self, prefix: str) -> str:
        """A server-wide name (a lock, an account) that belongs to this database only."""
        return prefix + hashlib.sha256(self.config.name.encode("utf-8")).hexdigest()[:20]

    def reset(self) -> None:
        """Back to what the migrations left: no accounts, no library, the seeded settings and groups."""
        with self.connection.cursor() as cursor:
            cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
            for table in self._tables:
                if table not in _KEPT_TABLES:
                    cursor.execute(f"DELETE FROM `{table}`")
            for table, rows in self._snapshot.items():
                for row in rows:
                    columns = ", ".join(f"`{name}`" for name in row)
                    marks = ", ".join(["%s"] * len(row))
                    cursor.execute(f"INSERT INTO `{table}` ({columns}) VALUES ({marks})", list(row.values()))
            cursor.execute("SET FOREIGN_KEY_CHECKS = 1")

    def close(self) -> None:
        try:
            self.execute(f"DROP USER IF EXISTS '{self._own_name('ms_test_')}'@%s", (self._client_host,))
            if self.created:
                self.execute(f"DROP DATABASE `{self.config.name}`")
            self.connection.close()
        except pymysql.MySQLError:
            pass

    # -- plain SQL --------------------------------------------------------

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self.connection.cursor() as cursor:
            cursor.execute(sql, tuple(params))
            return int(cursor.lastrowid or 0)

    def rows(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        with self.connection.cursor() as cursor:
            cursor.execute(sql, tuple(params))
            return list(cursor.fetchall())

    def row(self, sql: str, params: Iterable[Any] = ()) -> dict[str, Any] | None:
        found = self.rows(sql, params)
        return found[0] if found else None

    def value(self, sql: str, params: Iterable[Any] = ()) -> Any:
        found = self.row(sql, params)
        return None if found is None else next(iter(found.values()))

    def insert(self, table: str, **columns: Any) -> int:
        names = ", ".join(f"`{name}`" for name in columns)
        marks = ", ".join(["%s"] * len(columns))
        return self.execute(f"INSERT INTO `{table}` ({names}) VALUES ({marks})", columns.values())

    # -- things tests keep needing ----------------------------------------

    def setting(self, key: str, value: str | None) -> None:
        if value is None:
            self.execute("DELETE FROM app_settings WHERE setting_key = %s", (key,))
            return
        self.execute(
            "INSERT INTO app_settings (setting_key, setting_value) VALUES (%s, %s)"
            " ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value)",
            (key, value),
        )

    def group_id(self, slug: str) -> int:
        return int(self.value("SELECT id FROM permission_groups WHERE slug = %s", (slug,)))

    def group(self, slug: str, **flags: Any) -> int:
        """A permission group of the test's own; every right off unless named."""
        columns = {
            "can_download_file": 0, "can_download_selection": 0, "can_download_folder": 0,
            "can_download_library": 0, "can_rate": 0, "can_favorite": 0, "can_create_collections": 0,
            "can_browse_collections": 0, "can_browse_profiles": 0, "can_share": 0,
            "can_access_music": 0, "can_access_movies": 0, "can_stream_compat": 0, "can_edit_metadata": 0,
        }
        columns.update(flags)
        return self.insert("permission_groups", slug=slug, name=slug, **columns)

    def user(
        self,
        username: str,
        *,
        role: str = "user",
        guest: bool = False,
        group: int | str | None = "user",
        active: bool = True,
        email: str | None = None,
        verified: bool = True,
    ) -> int:
        group_id = self.group_id("guest" if guest and group == "user" else group) if isinstance(group, str) else group
        user_id = self.insert(
            "users", username=username, email=email or f"{username}@example.test",
            password_hash=self.password_hash, role=role, is_guest=int(guest), is_active=int(active),
            permission_group_id=group_id,
        )
        if verified:
            self.execute("UPDATE users SET email_verified_at = CURRENT_TIMESTAMP(6) WHERE id = %s", (user_id,))
        return user_id

    def item_id(self, relative_path: str, root: str | None = None) -> int:
        # Byte for byte: the column's collation would take "Café" for "Cafe".
        sql = (
            "SELECT mi.id FROM media_items mi INNER JOIN media_roots mr ON mr.id = mi.root_id"
            " WHERE mi.relative_path = %s COLLATE utf8mb4_bin"
        )
        params: list[Any] = [relative_path]
        if root is not None:
            sql += " AND mr.slug = %s"
            params.append(root)
        found = self.value(sql, params)
        assert found is not None, f"no catalogued file {relative_path!r}"
        return int(found)

    def directory_id(self, relative_path: str, root: str) -> int:
        found = self.value(
            "SELECT md.id FROM media_directories md INNER JOIN media_roots mr ON mr.id = md.root_id"
            " WHERE md.relative_path = %s COLLATE utf8mb4_bin AND mr.slug = %s",
            (relative_path, root),
        )
        assert found is not None, f"no catalogued folder {relative_path!r}"
        return int(found)

    def tag(self, relative_path: str, **columns: Any) -> int:
        """Set catalogue columns of one file (title, artist, album, duration_ms, ...)."""
        item_id = self.item_id(relative_path)
        assignments = ", ".join(f"`{name}` = %s" for name in columns)
        self.execute(f"UPDATE media_items SET {assignments} WHERE id = %s", [*columns.values(), item_id])
        return item_id


class Library:
    """Real folders of empty files, catalogued by the real scanner."""

    def __init__(self, database: BridgeDatabase, base: Path) -> None:
        self.database = database
        self.base = base
        # The order of a draw is made of a seed and these numbers: a test has to get the same ones whatever ran before it.
        database.execute("ALTER TABLE media_items AUTO_INCREMENT = 1")

    def root_path(self, slug: str) -> Path:
        return self.base / slug

    def scan(self, slug: str, kind: str, files: Iterable[str] = (), *, allow_mass_missing: bool = False, **options: Any) -> dict[str, Any]:
        """Create ``files`` under the root (paths with ``/``) and scan it."""
        root = self.root_path(slug)
        root.mkdir(parents=True, exist_ok=True)
        for relative in files:
            target = root.joinpath(*relative.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                # A few distinct bytes: the scanner fingerprints content, and
                # every empty file would be "the same file".
                target.write_bytes(f"{slug}:{relative}".encode("utf-8"))
        return scan_catalog(
            database=self.database.config, root_slug=slug, root_path=root, root_kind=kind,
            allow_mass_missing=allow_mass_missing, **{"apply": True, **options},
        )


class PhpRunner:
    """Runs a snippet against the bridge classes with a PDO connection to the test database."""

    PRELUDE = r"""<?php
declare(strict_types=1);
require __INTEGRATION__ . '/autoload.php';
use TryHackX\Media\Integration\{Access, AccountGateway, AppSettings, ArchiveSelection, ArtworkAndTags, AuditLog, BridgeAccountStateException,
    BridgeAuthenticationException, BridgeAuthorizationException, BridgeCache, BridgeCaptchaRequiredException,
    BridgeException, BridgeRateLimitException, BridgeRequestException, BridgeTime, CaptchaGuard,
    CatalogItemNotFoundException, CatalogTransferGateway, CollectionExport, CollectionRules, Collections, Database,
    GuestLinks, HomeCards, HomeDismissals, HomePicks, HomeShelves, Identity, IndexingStatus, Input, LibraryBrowser,
    LibraryDigest, LibraryFilters, LibraryFolders, LibrarySearch, Mailer, MediaItem, NextUp, PermissionGroups,
    PlaybackActions, PlaybackQueues, PlaylistImporter, PlaylistParser, PlayQueue, Preferences, Profiles,
    ProofOfWork, RandomDraw, MediaService, ServerHealth, SessionBridge, Sessions, SessionStore, StepUpGuard, TitleReview, TransferToken,
    TrustedProxy, TwoFactor, UserAdmin, Visualizers};
/** Every part of the bridge that a snippet may ask, under one name. */
final class CatalogActions {
    private const PARTS = [Access::class, AuditLog::class, Visualizers::class, PlaybackActions::class, PlaybackQueues::class, Sessions::class, Profiles::class, Preferences::class, CollectionRules::class, Collections::class, CollectionExport::class, ArtworkAndTags::class, TitleReview::class, IndexingStatus::class, AppSettings::class, UserAdmin::class];
    public function __construct(private readonly PDO $database) {
    }
    public function __call(string $name, array $arguments): mixed {
        $part = self::part($name);
        return (new $part($this->database))->$name(...$arguments);
    }
    public static function __callStatic(string $name, array $arguments): mixed {
        return self::part($name)::$name(...$arguments);
    }
    private static function part(string $name): string {
        foreach (self::PARTS as $part) {
            if (method_exists($part, $name)) {
                return $part;
            }
        }
        throw new BadMethodCallException($name);
    }
}
$db = Database::open((string) getenv('MEDIA_TEST_DSN'), (string) getenv('MEDIA_TEST_DB_USER'), (string) getenv('MEDIA_TEST_DB_PASSWORD'));
$transferKey = (string) getenv('MEDIA_TEST_TRANSFER_KEY');
$spool = (string) getenv('MEDIA_TEST_SPOOL');
$mailer = new Mailer(['spool_path' => $spool]);
function identity(PDO $db, string $username): Identity {
    $statement = $db->prepare('SELECT id, username, role, is_guest FROM users WHERE username = :name');
    $statement->execute(['name' => $username]);
    return Identity::fromDatabaseRow($statement->fetch());
}
/** What a call did, as data: its value, or the class and message of what it refused with. */
function attempt(callable $call): array {
    try {
        return ['ok' => true, 'value' => $call()];
    } catch (BridgeException $error) {
        return ['ok' => false, 'error' => (new ReflectionClass($error))->getShortName(), 'message' => $error->getMessage()]
            + ($error instanceof BridgeRateLimitException ? ['retry_after' => $error->retryAfter] : []);
    }
}
function out(mixed $value): void {
    echo json_encode($value, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
}
"""

    def __init__(self, database: BridgeDatabase, work: Path, transfer_key: bytes) -> None:
        self.work = work
        self.spool = work / "mail"
        self.spool.mkdir(parents=True, exist_ok=True)
        # What the classes say through error_log() is kept with the run, and stays out of the log of the machine's own PHP.
        self.error_log = work / "php-cli-error.log"
        self.transfer_key = transfer_key
        self.encoded_key = base64.urlsafe_b64encode(transfer_key).rstrip(b"=").decode("ascii")
        config = database.config
        self.environment = os.environ.copy()
        self.environment.update({
            "MEDIA_TEST_DSN": f"mysql:host={config.host};port={config.port};dbname={config.name};charset=utf8mb4",
            "MEDIA_TEST_DB_USER": database.app_user,
            "MEDIA_TEST_DB_PASSWORD": database.app_password,
            "MEDIA_TEST_TRANSFER_KEY": self.encoded_key,
            "MEDIA_TEST_SPOOL": str(self.spool),
        })
        self.database = database
        self._counter = itertools.count(1)

    def at_once(self, lock: str, params: Iterable[Any], body: str, count: int = 2) -> list[Any]:
        """Run ``body`` in ``count`` processes that all wait for the row ``lock`` holds, and let go of it.

        PHP's built-in server on Windows answers one request at a time, so what two requests do to
        each other can only be seen like this.
        """
        config = self.database.config
        holder = pymysql.connect(host=config.host, port=config.port, user=config.user, password=config.password.encode("utf-8"),
                                 database=config.name, charset="utf8mb4", autocommit=False)
        try:
            with holder.cursor() as cursor:
                cursor.execute(lock, tuple(params))
            with ThreadPoolExecutor(count) as pool:
                running = [pool.submit(self.run, body) for _ in range(count)]
                deadline = time.monotonic() + 20
                while self.database.value(
                    "SELECT COUNT(*) FROM information_schema.innodb_trx waiting INNER JOIN information_schema.processlist asking"
                    " ON asking.id = waiting.trx_mysql_thread_id WHERE asking.db = %s AND waiting.trx_state = 'LOCK WAIT'", (config.name,)
                ) < count:
                    assert time.monotonic() < deadline, "nobody waits for the lock"
                    for one in running:
                        assert not one.done(), f"did not wait for the lock: {one.result()}"
                    # InnoDB answers from an old copy for as long as it is asked more often than every 0.1 s.
                    time.sleep(0.25)
                holder.rollback()
                return [one.result() for one in running]
        finally:
            holder.close()

    def run(self, body: str, timeout: float = 60) -> Any:
        script = self.work / f"case-{next(self._counter)}.php"
        script.write_text(
            self.PRELUDE.replace("__INTEGRATION__", _php_string(str(PHP_INTEGRATION))) + body,
            encoding="utf-8",
        )
        result = run_php(str(script), error_log=self.error_log, env=self.environment, timeout=timeout)
        if result.returncode != 0 or result.stderr.strip():
            raise AssertionError(f"PHP failed ({result.returncode}):\n{result.stdout[-2000:]}\n{result.stderr[-4000:]}")
        return json.loads(result.stdout)

    def mail(self) -> list[str]:
        """Messages spooled so far, oldest first (the Mailer writes ``.eml`` files without a mail host)."""
        return [path.read_text(encoding="utf-8") for path in sorted(self.spool.glob("*.eml"))]

    def clear_mail(self) -> None:
        for path in self.spool.glob("*.eml"):
            path.unlink()


class BridgeServer:
    """``stage/bridge.php`` behind PHP's built-in server, against the test database.

    With ``behind_proxy`` it trusts 127.0.0.1 to say who is asking and whether over HTTPS, and
    makes no exception for a request without it — the way a server behind a VPS is set up.
    """

    def __init__(self, runner: PhpRunner, database: BridgeDatabase, work: Path, *, behind_proxy: bool = False, sessions: Path | None = None,
                 settings: dict[str, dict[str, str]] | None = None) -> None:
        self.work = work
        work.mkdir(parents=True, exist_ok=True)
        self.sessions = sessions or work / "sessions"
        config = database.config
        config_file = work / "bridge-config.php"
        config_file.write_text(
            "<?php\nreturn " + _php_array({
                "database": {
                    "dsn": f"mysql:host={config.host};port={config.port};dbname={config.name};charset=utf8mb4",
                    "user": database.app_user,
                    "password": database.app_password,
                    **(settings or {}).get("database", {}),
                },
                "transfer": {
                    "key": runner.encoded_key,
                    "base_url": "/media-transfer",
                    # Nothing listens there: the jobs these tests ask for must fail closed.
                    "internal_url": "http://127.0.0.1:9",
                    **(settings or {}).get("transfer", {}),
                },
                "session": {"name": "TRYHACKXTESTSESSID", "require_https": True, "path": str(self.sessions)},
                "mail": {"spool_path": str(runner.spool), **(settings or {}).get("mail", {})},
                "app": {"base_url": "http://media.test/"},
                "proxy": {"trusted": "127.0.0.1" if behind_proxy else "", **(settings or {}).get("proxy", {})},
            }) + ";\n",
            encoding="utf-8",
        )
        router = work / "router.php"
        router.write_text(
            "<?php\n"
            "if (parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH) === '/media-next-api') {\n"
            f"    require {_php_string(str(PHP_INTEGRATION / 'stage' / 'bridge.php'))};\n"
            "    return true;\n"
            "}\n"
            "http_response_code(404);\n",
            encoding="utf-8",
        )
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        environment = os.environ.copy()
        environment["TRYHACKX_BRIDGE_CONFIG"] = str(config_file)
        environment["TRYHACKX_BRIDGE_ALLOW_HTTP_LOCAL"] = "0" if behind_proxy else "1"
        # Nothing of a test leaves this machine: to these servers a provider of puzzles is always out of reach,
        # by curl and by the way around it for a PHP without certificates (allow_url_fopen below).
        environment["https_proxy"] = environment["HTTPS_PROXY"] = "http://127.0.0.1:9"
        self.error_log = work / "php-error.log"
        self.process = subprocess.Popen(
            [php_binary(), "-d", f"session.save_path={work}", "-d", "log_errors=1",
             "-d", f"error_log={self.error_log}", "-d", "display_errors=0", "-d", "allow_url_fopen=0",
             "-S", f"127.0.0.1:{self.port}", str(router)],
            env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(work),
        )
        self.base = f"http://127.0.0.1:{self.port}/media-next-api"
        deadline = time.monotonic() + 15
        while True:
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    break
            except OSError:
                if self.process.poll() is not None or time.monotonic() > deadline:
                    self.stop()
                    pytest.fail(f"wbudowany serwer PHP nie wystartował: {self.errors()[-500:]}", pytrace=False)
                time.sleep(0.05)

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)

    def edit_session(self, client: "BridgeClient", pattern: str, replacement: str) -> None:
        """Change what the session of a browser remembers, the way time does."""
        file = self.sessions / f"sess_{client.cookie('TRYHACKXTESTSESSID')}"
        text, changed = re.subn(pattern, replacement, file.read_text(encoding="utf-8"))
        assert changed == 1, text
        file.write_text(text, encoding="utf-8")

    def client(self, *, proto: str | None = None, address: str | None = None) -> "BridgeClient":
        """One browser; ``proto`` and ``address`` are what a proxy in front would say about it."""
        said = {"X-Forwarded-Proto": proto, "X-Forwarded-For": address}
        return BridgeClient(self.base, {name: value for name, value in said.items() if value is not None})

    def errors(self) -> str:
        return self.error_log.read_text(encoding="utf-8", errors="replace") if self.error_log.exists() else ""

    @contextlib.contextmanager
    def watched(self) -> Iterator["BridgeServer"]:
        """No warning of PHP goes unseen. A test that breaks something on purpose names it in ``expected``."""
        self.expected: list[str] = []
        read = len(self.errors())
        yield self
        faults = [line for line in self.errors()[read:].splitlines()
                  if re.search(r"PHP (?:Warning|Notice|Deprecated|Fatal error|Parse error)|TryHackX bridge failure", line)]
        faults = [line for line in faults if not any(part in line for part in self.expected)]
        assert not faults, "ostrzeżenia PHP w dzienniku:\n" + "\n".join(faults)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class Response:
    def __init__(self, status: int, headers: Any, body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body
        try:
            self.json: Any = json.loads(body) if body else None
        except ValueError:
            self.json = None

    def header_values(self, name: str) -> list[str]:
        return [value for key, value in self.headers.items() if key.lower() == name.lower()]


OWN_TOKEN = "the token the bridge handed out"


class BridgeClient:
    """One browser: a cookie jar and the CSRF token the bridge handed out."""

    def __init__(self, base: str, headers: dict[str, str] | None = None) -> None:
        self.base = base
        self.headers = headers or {}
        # A "Secure" cookie goes back over plain HTTP too: the TLS of these tests is only said to be there.
        self.jar = http.cookiejar.CookieJar(http.cookiejar.DefaultCookiePolicy(secure_protocols=("http", "https")))
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect())
        self.csrf = ""

    def request(self, method: str, action: str, payload: Any = None, headers: dict[str, str] | None = None,
                *, csrf: str | None = OWN_TOKEN, **query: Any) -> Response:
        """``csrf`` is sent instead of the token the bridge handed out; None sends no such header at all."""
        parts = [f"action={urllib.request.quote(action)}"]
        parts += [f"{urllib.request.quote(str(key))}={urllib.request.quote(str(value))}" for key, value in query.items()]
        sent = {"Accept": "application/json", **self.headers, **(headers or {})}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            sent.setdefault("Content-Type", "application/json")
            if csrf is not None:
                sent.setdefault("X-CSRF-Token", self.csrf if csrf is OWN_TOKEN else csrf)
        request = urllib.request.Request(f"{self.base}?{'&'.join(parts)}", data=data, headers=sent, method=method)
        try:
            with self.opener.open(request, timeout=30) as answer:
                response = Response(answer.status, answer.headers, answer.read())
        except urllib.error.HTTPError as error:
            response = Response(error.code, error.headers, error.read())
        if isinstance(response.json, dict) and isinstance(response.json.get("csrf_token"), str):
            self.csrf = response.json["csrf_token"]
        return response

    def get(self, action: str, **query: Any) -> Response:
        return self.request("GET", action, None, None, **query)

    def post(self, action: str, payload: Any = None, **query: Any) -> Response:
        return self.request("POST", action, {} if payload is None else payload, None, **query)

    def sign_in(self, username: str, password: str = TEST_PASSWORD, **more: Any) -> Response:
        self.get("auth_state")
        return self.post("login", {"username": username, "password": password, **more})

    def confirm(self, password: str = TEST_PASSWORD) -> Response:
        """Type the password again, as the panel asks before anything that gives lasting access."""
        return self.post("confirm_password", {"password": password})

    def cookie(self, name: str) -> str | None:
        for cookie in self.jar:
            if cookie.name == name:
                return cookie.value
        return None


def solve(challenge: dict) -> str:
    """The page's side of the proof of work: try numbers until the digest matches."""
    for number in range(challenge["maxnumber"] + 1):
        if hashlib.sha256(f"{challenge['salt']}{number}".encode()).hexdigest() == challenge["challenge"]:
            payload = {key: challenge[key] for key in ("algorithm", "challenge", "salt", "signature")} | {"number": number}
            return base64.b64encode(json.dumps(payload).encode()).decode("ascii")
    raise AssertionError("no solution below maxnumber")


def totp(secret: str, step: int = 0) -> str:
    """The six digits an authenticator shows, ``step`` half-minutes from now."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", int(time.time()) // 30 + step), hashlib.sha1).digest()
    at = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[at:at + 4])[0] & 0x7FFFFFFF) % 1_000_000:06}"


def settle_code() -> None:
    """Not in the last seconds of a half-minute, where "now" and "the next one" change under a test."""
    left = 30 - time.time() % 30
    if left < 8:
        time.sleep(left + 0.1)


def _php_array(value: Any, indent: int = 0) -> str:
    pad = "    " * (indent + 1)
    if isinstance(value, dict):
        rows = [f"{pad}{_php_string(key)} => {_php_array(item, indent + 1)}," for key, item in value.items()]
        return "[\n" + "\n".join(rows) + "\n" + "    " * indent + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return _php_string(str(value))


def _php_string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def new_transfer_key() -> bytes:
    return secrets.token_bytes(32)
