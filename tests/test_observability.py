from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from media_server.app import create_app
from media_server.config import AppConfig
from media_server.observability import JsonFormatter, RuntimeMetrics, configure_logging, sanitize_route


@pytest.mark.filterwarnings("ignore:Duplicate Operation ID")
def test_no_route_leaves_its_token_in_the_log(app_config: AppConfig) -> None:
    """Read from the application: a route missing in the list wrote a live token into the log every few seconds."""
    routes = [path for path in create_app(app_config).openapi()["paths"] if "{token}" in path]
    assert len(routes) >= 9
    for route in routes:
        assert sanitize_route(route.replace("{token}", "secret-token")) == route
    assert sanitize_route("/health/live") == "/health/live"


def test_json_formatter_is_machine_readable() -> None:
    record = logging.LogRecord("media", logging.INFO, __file__, 1, "request complete", (), None)
    record.route = "/v1/files/{token}"
    record.status = 206
    payload = json.loads(JsonFormatter().format(record))
    assert payload["message"] == "request complete"
    assert payload["route"] == "/v1/files/{token}"
    assert payload["status"] == 206


def test_json_formatter_keeps_what_a_failure_was_about() -> None:
    """Fields not listed are dropped: every failed scan logged without its root and its error."""
    record = logging.LogRecord(
        "media_server.subtitle_jobs", logging.WARNING, __file__, 1, "subtitle cache: track failed", (), None
    )
    fields = {
        "event": "subtitle_cache_failure", "root": "movies", "path": "The Coast Patrol (2010)/E01.mkv",
        "track": 0, "codec": "subrip", "state": "failed", "reason": "Decode error rate 0.8 exceeds maximum 0.67",
        "error": "Root is offline",
    }
    for name, value in fields.items():
        setattr(record, name, value)
    payload = json.loads(JsonFormatter().format(record))
    # Track 0 is a track, not an absent one.
    assert {name: payload.get(name) for name in fields} == fields


def test_runtime_metrics_classifies_requests_and_transfers() -> None:
    metrics = RuntimeMetrics()
    metrics.record_request(200)
    metrics.record_request(404)
    metrics.record_request(503)
    metrics.start_transfer()
    metrics.add_bytes(1000)
    assert metrics.snapshot(max_concurrent_transfers=4)["bytes_streamed"] == 1000, "counted while it is still going out"
    metrics.add_bytes(24)
    metrics.finish_transfer("cancelled")
    snapshot = metrics.snapshot(max_concurrent_transfers=8)
    assert snapshot["requests_total"] == 3
    assert snapshot["responses_4xx"] == 1
    assert snapshot["responses_5xx"] == 1
    assert snapshot["transfers_cancelled"] == 1
    assert snapshot["transfers_active"] == 0
    assert snapshot["bytes_streamed"] == 1024


def test_health_status_exposes_only_operational_counters(app_config: AppConfig) -> None:
    with TestClient(create_app(app_config)) as client:
        client.get("/health/live")
        response = client.get("/health/status")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    payload = response.json()
    assert payload["requests_total"] >= 1
    assert payload["max_concurrent_transfers"] == app_config.transfer.max_concurrent_transfers
    assert "transfer_key" not in response.text
    assert "password" not in response.text


def test_json_log_rotates_at_configured_size(tmp_path: Path) -> None:
    log_path = configure_logging(tmp_path, max_bytes=256, backup_count=2)
    logger = logging.getLogger("media_server.rotation_test")
    for index in range(20):
        logger.info("rotation probe %s %s", index, "x" * 80, extra={"event": "rotation_probe"})

    root = logging.getLogger()
    for handler in list(root.handlers):
        handler.flush()
        handler.close()
        root.removeHandler(handler)

    assert log_path.is_file()
    assert (tmp_path / "media-server.jsonl.1").is_file()
    assert len(list(tmp_path.glob("media-server.jsonl*"))) <= 3
    for path in tmp_path.glob("media-server.jsonl*"):
        for line in path.read_text(encoding="utf-8").splitlines():
            assert json.loads(line)["event"] == "rotation_probe"


def test_a_stream_somebody_left_does_not_fill_the_log(tmp_path: Path) -> None:
    log_path = configure_logging(tmp_path)
    log = logging.getLogger("asyncio")
    try:
        for _ in range(90):
            log.warning("socket.send() raised exception.")
        log.warning("Executing %s took %.3f seconds", "a callback", 0.2)
        (line,) = log_path.read_text(encoding="utf-8").splitlines()
        assert json.loads(line)["message"] == "Executing a callback took 0.200 seconds"
    finally:
        for handler in logging.getLogger().handlers:
            handler.close()
        logging.getLogger().handlers.clear()


def test_picture_subtitle_routes_are_sanitized() -> None:
    # Polled every few seconds, and the address holds a ticket.
    assert sanitize_route("/v1/subtitle-pictures/secret-token") == "/v1/subtitle-pictures/{token}"
    assert sanitize_route("/v1/subtitle-picture/secret-token") == "/v1/subtitle-picture/{token}"
