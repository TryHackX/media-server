"""Stopping the running service: what it waits for, and for how long."""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from media_server.security import GrantItem, seal_grant
from scripts import install

KEY = bytes(range(32))


def test_an_open_film_does_not_hold_the_service(tmp_path: Path) -> None:
    films = tmp_path / "films"
    films.mkdir()
    with open(films / "long.mp4", "wb") as film:
        film.truncate(256 * 1024 * 1024)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    config = tmp_path / "config" / "config.local.toml"
    config.parent.mkdir()
    args = install._parser().parse_args(["--port", str(port)])
    text = install._build_config(args, {"films": films}, "database-password", tmp_path / "thumbnails", tmp_path / "subtitles")
    generated = next(line for line in text.splitlines() if line.startswith("transfer_key"))
    config.write_text(text.replace(generated, f'transfer_key = "{install.base64.urlsafe_b64encode(KEY).rstrip(b"=").decode()}"'), encoding="utf-8")

    logs = tmp_path / "logs"
    windows = os.name == "nt"
    service = subprocess.Popen(
        [sys.executable, "-m", "media_server", "--config", str(config), "serve"],
        env={**os.environ, "MEDIA_SERVER_LOG_DIR": str(logs)},
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if windows else 0,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                viewer = socket.create_connection(("127.0.0.1", port), timeout=10)
                break
            except OSError:
                assert service.poll() is None and time.monotonic() < deadline
                time.sleep(0.2)
        token = seal_grant(key=KEY, kind="file", items=[GrantItem(root="films", path="long.mp4")], download_name="long.mp4",
                           disposition="inline")
        viewer.sendall(f"GET /v1/files/{token} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
        assert viewer.recv(1024).startswith(b"HTTP/1.1 200")

        asked = time.monotonic()
        service.send_signal(signal.CTRL_BREAK_EVENT if windows else signal.SIGTERM)
        service.wait(timeout=20)
        assert time.monotonic() - asked < 12
        viewer.close()
    finally:
        service.kill()
        service.wait()
    assert '"service_stopped"' in (logs / "media-server.jsonl").read_text(encoding="utf-8")
