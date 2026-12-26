"""The bridge with the real service behind it: the key of the panel's jobs, the addresses of files, and the first account."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from dataclasses import replace
from types import SimpleNamespace

import pytest
import uvicorn
from bridge_harness import TEST_PASSWORD, BridgeServer
from php_runner import php_binary

from media_server import accounts, app, routes_jobs
from media_server.config import BackupConfig, SecurityConfig, ThumbnailConfig, TransferConfig


@pytest.fixture
def together(bridge_db, bridge_php, bridge_library, app_config, tmp_path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Iterator[SimpleNamespace]:
    # The service writes its diary beside the program, and looks for films only where it is told: here is nothing to ask Filmweb about.
    for module in (app, routes_jobs):
        monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    bridge_library.scan("music", "music", [f"Album {number // 20:02}/{number:03} - Bardzo długa nazwa utworu, żeby lista była duża.mp3" for number in range(300)])
    config = replace(app_config, security=SecurityConfig(transfer_key=bridge_php.transfer_key), transfer=TransferConfig(), database=bridge_db.config,
                     thumbnails=ThumbnailConfig(cache_path=tmp_path / "thumbnails"), roots={"music": bridge_library.root_path("music")},
                     backup=BackupConfig(tmp_path, tmp_path / "haslo.txt") if getattr(request, "param", "") == "copies" else BackupConfig())
    service = uvicorn.Server(uvicorn.Config(app.create_app(config), host="127.0.0.1", port=0, log_config=None, access_log=False))
    thread = threading.Thread(target=service.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 20
        while not service.started:
            assert thread.is_alive() and time.monotonic() < deadline, "usługa nie wstała"
            time.sleep(0.02)
        address = f"http://127.0.0.1:{service.servers[0].sockets[0].getsockname()[1]}"
        bridge = BridgeServer(bridge_php, bridge_db, tmp_path / "bridge", settings={"transfer": {"internal_url": address}})
        try:
            with bridge.watched():
                yield SimpleNamespace(bridge=bridge, address=address)
        finally:
            bridge.stop()
    finally:
        service.should_exit = True
        thread.join(timeout=20)


def _fetch(together: SimpleNamespace, transfer: dict) -> tuple[int, bytes]:
    """What the page does with a transfer: an address to open, or a form to send."""
    assert transfer["url"].startswith("/media-transfer/")
    form = urllib.parse.urlencode(transfer["form"]).encode() if transfer["method"] == "POST" else None
    try:
        with urllib.request.urlopen(together.address + transfer["url"].removeprefix("/media-transfer"), form, timeout=20) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as refused:
        return refused.code, b""


def test_a_watcher_from_outside_hears_that_everything_answers(together) -> None:
    watcher = together.bridge.client()
    assert (watcher.get("health").status, watcher.get("health").json) == (200, {"status": "up"})
    asked = watcher.request("HEAD", "health")
    assert (asked.status, asked.body) == (200, b"")


def test_every_job_of_the_panel_reaches_the_service(together, bridge_db) -> None:
    """The key both sides work out for themselves was written down twice and compared nowhere: one letter, and the panel had no jobs."""
    bridge_db.user("owner", role="super_admin")
    client = together.bridge.client()
    assert client.sign_in("owner").status == 200
    for action, payload in (("admin_stats", {"hours": 24}), ("admin_subtitles", {"operation": "status"}), ("admin_metadata", {"limit": 1}),
                            ("admin_title_worker", {"limit": 1, "root": "music"}), ("admin_scan", {"root": "music", "kind": "music"})):
        answer = client.post(action, payload)
        assert answer.status in {200, 202}, (action, answer.status, answer.json)


def test_what_the_bridge_hands_out_the_service_sends(together, bridge_db, bridge_library) -> None:
    bridge_db.user("listener", role="admin")
    client = together.bridge.client()
    assert client.sign_in("listener").status == 200
    one = bridge_db.rows("SELECT id, relative_path FROM media_items ORDER BY id LIMIT 1")[0]
    bridge_library.root_path("music").joinpath(one["relative_path"]).write_bytes(b"sound")
    transfer = client.post("file", {"media_item_id": one["id"], "inline": False}).json["transfer"]
    assert _fetch(together, transfer) == (200, b"sound")

    everything = [row["id"] for row in bridge_db.rows("SELECT id FROM media_items ORDER BY id")]
    transfer = client.post("archive", {"media_item_ids": everything, "download_name": "wszystko.zip"}).json["transfer"]
    status, body = _fetch(together, transfer)
    assert status == 200 and body.count(b"PK\x01\x02") == 300
    # A list this long is kept in the database, and only for as long as it is good.
    assert bridge_db.value("SELECT COUNT(*) FROM archive_manifests") == 1
    bridge_db.execute("UPDATE archive_manifests SET expires_at = DATE_SUB(NOW(6), INTERVAL 1 SECOND)")
    assert _fetch(together, transfer)[0] == 403


def test_the_first_account_opens_the_panel(bridge_db, bridge_http) -> None:
    """Made from the command line on a fresh installation: when it is wrong, nobody gets in at all."""
    made = {"username": "Owner", "email": "owner@example.test", "role": "super_admin",
            "password_hash": accounts.php_password_hash(TEST_PASSWORD, php_binary())}
    owner = accounts.create_account(bridge_db.config, **made)
    client = bridge_http.client()
    signed = client.sign_in(made["username"])
    assert signed.status == 200 and client.get("admin").status == 200
    row = bridge_db.rows("SELECT u.role, u.is_guest, g.slug FROM users u INNER JOIN permission_groups g ON g.id = u.permission_group_id WHERE u.id = %s", (owner,))
    assert row == [{"role": "super_admin", "is_guest": 0, "slug": "user"}]
    assert bridge_db.value("SELECT COUNT(*) FROM audit_log WHERE action LIKE 'user.create%%' AND target_id = %s", (str(owner),)) == 1
    for taken in ({"username": made["username"].upper(), "email": "other@example.test"}, {"username": "other"}):
        with pytest.raises(accounts.AccountError, match="już istnieje"):
            accounts.create_account(bridge_db.config, **made | taken)


def test_one_folder_is_checked_at_once_and_says_what_it_found(together, bridge_db, bridge_library) -> None:
    """A new film showed only after the night, or after a scan of the whole library."""
    bridge_db.user("owner", role="super_admin")
    client = together.bridge.client()
    assert client.sign_in("owner").status == 200
    folder = bridge_library.root_path("music") / "Album 00"
    gone = next(folder.iterdir())
    gone.unlink()
    (folder / "nowy.mp3").write_bytes(b"just copied here")
    (bridge_library.root_path("music") / "Album 01" / "obok.mp3").write_bytes(b"somebody else's folder")
    asked = {"kind": "music", "directory_id": bridge_db.directory_id("Album 00", "music")}
    answer = client.post("admin_scan", asked)
    found = answer.json["scan"]
    assert (answer.status, found["status"], found["new"], found["moved"], found["missing"]) == (202, "completed", 1, 0, 1)
    assert bridge_db.value("SELECT COUNT(*) FROM media_items WHERE relative_path = 'Album 01/obok.mp3'") == 0
    assert client.post("admin_scan", asked).json["scan"]["new"] == 0
    assert client.get("admin_indexing_status").json["indexing"]["scans"][0]["part"] == "Album 00"
    # The top of the library is the whole of it, which nobody waits for.
    assert client.post("admin_scan", asked | {"directory_id": bridge_db.directory_id("", "music")}).json["scan"]["status"] == "started"


def test_a_copy_is_asked_for_with_the_password_and_says_what_it_lacks(together, bridge_db) -> None:
    bridge_db.user("owner", role="super_admin")
    client = together.bridge.client()
    assert client.sign_in("owner").status == 200
    assert client.post("admin_backup").json["backup"] == {"ready": False, "state": "idle", "reason": None}
    assert client.post("admin_backup", {"operation": "start"}).json["error"] == "confirm_password"
    assert client.confirm().status == 200
    # Nothing in the settings file says where copies go, so none is begun, and none is written down as begun.
    assert client.post("admin_backup", {"operation": "start"}).json["backup"]["state"] == "idle"
    assert bridge_db.value("SELECT COUNT(*) FROM audit_log WHERE action = 'backup.start'") == 0


@pytest.mark.parametrize("together", ["copies"], indirect=True)
@pytest.mark.parametrize(("language", "said"), [("pl", "Nie ma takiego pliku konfiguracji"), ("en", "There is no such settings file")])
def test_why_a_copy_failed_is_said_in_the_language_of_the_account(together, bridge_db, language: str, said: str) -> None:
    owner = bridge_db.user("owner", role="super_admin")
    bridge_db.execute("UPDATE users SET preferences_json = %s WHERE id = %s", (json.dumps({"language": language}), owner))
    client = together.bridge.client()
    assert client.sign_in("owner").status == 200 and client.confirm().status == 200
    now, deadline = client.post("admin_backup", {"operation": "start"}).json["backup"], time.monotonic() + 30
    while now["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.1)
        now = client.post("admin_backup").json["backup"]
    assert now["state"] == "failed" and now["reason"]["text"] == "Kopia się nie udała" and now["reason"]["detail"].startswith(said)
