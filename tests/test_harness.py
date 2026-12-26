from __future__ import annotations

import bridge_harness
import pymysql
import pytest


@pytest.fixture(autouse=True)
def _nothing_promised(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MEDIA_SERVER_TEST_DB_REQUIRED", raising=False)


def test_without_a_named_port_no_database_is_tried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MEDIA_SERVER_TEST_DB_PORT", raising=False)
    with pytest.raises(pytest.skip.Exception, match="MEDIA_SERVER_TEST_DB_PORT"):
        bridge_harness.database_config()


@pytest.mark.parametrize("name", ["media_server", "media_server_stage", "x_test; DROP DATABASE y"])
def test_a_database_that_is_not_a_test_one_is_refused(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv("MEDIA_SERVER_TEST_DB_PORT", "1")
    monkeypatch.setenv("MEDIA_SERVER_TEST_DB_NAME", name)
    with pytest.raises(pytest.skip.Exception, match="_test"):
        bridge_harness.database_config()


def test_a_database_that_was_promised_and_is_not_there_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEDIA_SERVER_TEST_DB_REQUIRED", "1")
    monkeypatch.delenv("MEDIA_SERVER_TEST_DB_PORT", raising=False)
    with pytest.raises(pytest.fail.Exception, match="MEDIA_SERVER_TEST_DB_PORT"):
        bridge_harness.database_config()

    monkeypatch.setenv("MEDIA_SERVER_TEST_DB_PORT", "1")
    monkeypatch.setattr(pymysql, "connect", lambda **_kwargs: (_ for _ in ()).throw(pymysql.err.OperationalError(2003, "x")))
    with pytest.raises(pytest.fail.Exception, match="niedostępna"):
        bridge_harness.BridgeDatabase(bridge_harness.database_config())


@pytest.mark.parametrize("where", [{"port": 3306}, {}])
def test_a_test_cannot_reach_a_database_nobody_named(where: dict[str, int]) -> None:
    with pytest.raises(pymysql.err.OperationalError, match="MEDIA_SERVER_TEST_DB_PORT"):
        pymysql.connect(host="127.0.0.1", **where)
