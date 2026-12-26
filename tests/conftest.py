from __future__ import annotations

import os
from pathlib import Path

import pymysql
import pytest

from media_server.config import (
    AppConfig,
    DatabaseConfig,
    SecurityConfig,
    ServerConfig,
    TransferConfig,
)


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
    """Whatever plays a whole stand-in Debian machine takes seconds a test: `-m "not slow"` leaves it out."""
    for item in items:
        if "site" in getattr(item, "fixturenames", ()) and not config.getoption("--browser"):
            item.add_marker(pytest.mark.skip(reason="prawdziwa przeglądarka tylko z --browser"))
        code = getattr(getattr(item, "function", None), "__code__", None)
        if "lifecycle" in getattr(item, "fixturenames", ()) or (code is not None and "Machine" in code.co_names):
            item.add_marker(pytest.mark.slow)


@pytest.fixture
def transfer_key() -> bytes:
    return bytes(range(32))


# -- MySQL-backed bridge tests (tests/test_bridge_*.py, see tests/bridge_harness.py) --------------
#
# Session-scoped and lazy: nothing here runs unless a test asks for it, and every piece
# skips when PHP, MySQL or the test database is missing.


@pytest.fixture(scope="session")
def _bridge_database_session():
    from bridge_harness import BridgeDatabase, database_config, php_binary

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
    return _bridge_server_session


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
    _site_session.unreachable = False
    return _site_session


@pytest.fixture(scope="session")
def _browser_session():
    playwright = pytest.importorskip("playwright.sync_api", reason="potrzebny playwright (python -m pip install playwright)")
    with playwright.sync_playwright() as started:
        browser = started.chromium.launch(channel=os.environ.get("MEDIA_SERVER_TEST_BROWSER", "chrome"),
                                          args=["--autoplay-policy=no-user-gesture-required"])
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
    assert faults == [], "błędy na stronie"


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
            max_token_ttl_seconds=900,
            clock_skew_seconds=0,
            max_token_bytes=65536,
        ),
        transfer=TransferConfig(
            chunk_size=4,
            max_concurrent_transfers=2,
            queue_timeout_seconds=1,
            max_archive_entries=100,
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
