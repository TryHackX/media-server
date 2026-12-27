from __future__ import annotations

import datetime
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pymysql
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from media_server.config import (
    AppConfig,
    DatabaseConfig,
    SecurityConfig,
    ServerConfig,
    TransferConfig,
)

# The tests read Polish sentences, and by itself every script speaks the language of the computer.
os.environ["MEDIA_SERVER_LANGUAGE"] = "pl"


@pytest.fixture(scope="session", autouse=True)
def _only_the_named_database():
    """No test may reach a database nobody named: on 3306 there usually stands somebody's real one."""
    connect = pymysql.connect
    allowed = os.environ.get("MEDIA_SERVER_TEST_DB_PORT", "")

    def guarded(*args: object, **kwargs: object):
        if str(kwargs.get("port", 3306)) != allowed:
            raise pymysql.err.OperationalError(2003, "testy łączą się tylko z MEDIA_SERVER_TEST_DB_PORT")
        return connect(*args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pymysql, "connect", guarded)
        yield


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--browser", action="store_true", help="run the tests that need a real browser (tests/browser_harness.py)")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if "site" in getattr(item, "fixturenames", ()) and not config.getoption("--browser"):
            item.add_marker(pytest.mark.skip(reason="prawdziwa przeglądarka tylko z --browser"))


@pytest.fixture(scope="session")
def origin_certificate() -> str:
    """A certificate of a home server, as both installers make it."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "origin")])
    start = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
    certificate = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(start)
        .not_valid_after(start + datetime.timedelta(days=3650)).sign(key, hashes.SHA256())
    )
    return certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")


@pytest.fixture(scope="module")
def ffmpeg(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., Path]:
    """Makes a small real film; the options are FFmpeg's own, between a picture, a sound and the name of the file."""
    program = shutil.which("ffmpeg")
    if program is None:
        pytest.skip("FFmpeg nie jest dostępny w PATH")
    folder = tmp_path_factory.mktemp("films")
    cover = folder / "cover.jpg"
    subprocess.run([program, "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=64x64", "-frames:v", "1", str(cover)], check=True)

    def make(name: str, *options: str) -> Path:
        film = folder / name
        subprocess.run([program, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=128x72:r=10:d=2", "-f", "lavfi", "-i", "sine=d=2", "-i", str(cover),
                        *options, str(film)], check=True, capture_output=True)
        return film

    return make


@pytest.fixture
def transfer_key() -> bytes:
    return bytes(range(32))


# -- MySQL-backed bridge tests (tests/test_bridge_*.py, see tests/bridge_harness.py) --------------
# Lazy: every piece skips when PHP, MySQL or the test database is missing.


@pytest.fixture(scope="session")
def _bridge_database_session():
    from bridge_harness import BridgeDatabase, database_config
    from php_runner import php_binary

    php_binary()
    database = BridgeDatabase(database_config())
    try:
        database.rebuild()
        yield database
    finally:
        database.close()


@pytest.fixture
def bridge_db(_bridge_database_session):
    """The test database, emptied back to what the migrations leave."""
    _bridge_database_session.reset()
    return _bridge_database_session


@pytest.fixture(scope="session")
def _bridge_runner_session(_bridge_database_session, tmp_path_factory: pytest.TempPathFactory):
    from bridge_harness import PhpRunner, new_transfer_key

    return PhpRunner(_bridge_database_session, tmp_path_factory.mktemp("bridge-php"), new_transfer_key())


@pytest.fixture
def bridge_php(bridge_db, _bridge_runner_session):
    """Run PHP against the bridge classes: ``bridge_php.run("...; out($value);")``."""
    _bridge_runner_session.clear_mail()
    return _bridge_runner_session


@pytest.fixture
def bridge_library(bridge_db, tmp_path: Path):
    """Folders of empty files under ``tmp_path``, catalogued by the real scanner."""
    from bridge_harness import Library

    return Library(bridge_db, tmp_path / "library")


@pytest.fixture(scope="session")
def _bridge_server_session(_bridge_database_session, _bridge_runner_session, tmp_path_factory: pytest.TempPathFactory):
    from bridge_harness import BridgeServer

    server = BridgeServer(_bridge_runner_session, _bridge_database_session, tmp_path_factory.mktemp("bridge-http"))
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture
def bridge_http(bridge_db, bridge_php, _bridge_server_session):
    """``stage/bridge.php`` over HTTP (PHP's built-in server): ``bridge_http.client()`` is one browser."""
    with _bridge_server_session.watched():
        yield _bridge_server_session


@pytest.fixture(scope="session")
def _bridge_proxied_session(_bridge_database_session, _bridge_runner_session, tmp_path_factory: pytest.TempPathFactory):
    from bridge_harness import BridgeServer

    server = BridgeServer(_bridge_runner_session, _bridge_database_session, tmp_path_factory.mktemp("bridge-proxied"), behind_proxy=True)
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture
def bridge_behind_proxy(bridge_db, bridge_php, _bridge_proxied_session):
    """The same behind a reverse proxy: ``bridge_behind_proxy.client(proto="https", address="203.0.113.1")``."""
    with _bridge_proxied_session.watched():
        yield _bridge_proxied_session


# -- a real browser in front of all of it (tests/test_browser_*.py, see tests/browser_harness.py) --


@pytest.fixture(scope="session")
def _site_session(_bridge_database_session, _bridge_runner_session, _bridge_server_session, tmp_path_factory: pytest.TempPathFactory):
    from browser_harness import Site

    site = Site(_bridge_database_session, _bridge_runner_session, _bridge_server_session, tmp_path_factory.mktemp("site"))
    try:
        yield site
    finally:
        site.stop()


@pytest.fixture
def site(bridge_http, _site_session):
    """The whole installation behind one address, with an empty database."""
    _site_session.requests.clear()
    _site_session.flows.clear()
    _site_session.unreachable = False
    _site_session.reserve = None
    _site_session.bury()
    return _site_session


@pytest.fixture(scope="session")
def _playwright_session():
    playwright = pytest.importorskip("playwright.sync_api", reason="potrzebny playwright (python -m pip install playwright)")
    with playwright.sync_playwright() as started:
        yield started


@pytest.fixture(scope="session")
def _browser_session(_playwright_session):
    browser = _playwright_session.chromium.launch(channel=os.environ.get("MEDIA_SERVER_TEST_BROWSER", "chrome"),
                                                  args=["--autoplay-policy=no-user-gesture-required"])
    yield browser
    browser.close()


@pytest.fixture(scope="session")
def _engine_session(request: pytest.FixtureRequest):
    name = request.param
    if name == "chrome":
        yield request.getfixturevalue("_browser_session")
        return
    engine = getattr(request.getfixturevalue("_playwright_session"), name)
    if not Path(engine.executable_path).exists():
        pytest.skip(f"brak przeglądarki (python -m playwright install {name})")
    browser = engine.launch(**({"firefox_user_prefs": {"media.volume_scale": "0.0", "media.autoplay.default": 0}} if name == "firefox" else {}))
    yield browser
    browser.close()


@pytest.fixture
def viewer(site, _browser_session, request: pytest.FixtureRequest):
    """Somebody at a computer; ``@pytest.mark.parametrize("viewer", [{...}], indirect=True)`` gives them another screen."""
    from browser_harness import Viewer

    context = _browser_session.new_context(**{"viewport": {"width": 1500, "height": 900}, "locale": "pl-PL", **getattr(request, "param", {})})
    page = context.new_page()
    faults: list[str] = []
    page.on("pageerror", lambda error: faults.append(str(error)))
    yield Viewer(page, site)
    context.close()
    site.bury()
    site.settle()
    assert faults == [], "błędy na stronie"


@pytest.fixture(scope="session")
def _songs_session(_site_session) -> None:
    """An album of eight; the titles run against the order of the file names, and every other file is lossless."""
    from browser_harness import ffmpeg_binary

    folder = _site_session.media / "music" / "Album"
    folder.mkdir(parents=True, exist_ok=True)
    for number in range(1, 9):
        subprocess.run([ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={200 + number * 40}:duration=40",
                        "-metadata", f"title=Utwór {9 - number}", str(folder / f"{number:02} - Plik.{'flac' if number % 2 else 'mp3'}")], check=True)


@pytest.fixture
def listener(_songs_session, site, viewer):
    """Signed in, with the album in the library."""
    site.catalogue()
    site.database.user("sluchacz", group=site.database.group("sluchacze", can_access_music=1, can_download_selection=1, can_edit_metadata=1, can_create_collections=1))
    viewer.sign_in("sluchacz")
    return viewer


@pytest.fixture
def media_root(tmp_path: Path) -> Path:
    root = tmp_path / "media"
    root.mkdir()
    return root


@pytest.fixture
def app_config(tmp_path: Path, media_root: Path, transfer_key: bytes) -> AppConfig:
    return AppConfig(
        source_path=tmp_path / "config.local.toml",
        server=ServerConfig(),
        security=SecurityConfig(
            transfer_key=transfer_key,
            clock_skew_seconds=0,
        ),
        transfer=TransferConfig(
            chunk_size=4,
            max_concurrent_transfers=2,
            queue_timeout_seconds=1,
        ),
        database=DatabaseConfig(
            host="127.0.0.1",
            port=1,
            name="media_server_test",
            user="test",
            password="test",
        ),
        roots={"music": media_root},
    )
