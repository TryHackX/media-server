"""Downloads that leave room for whoever is watching (pace.py), from the setting in the panel to the piece that waits."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from media_tools import ticket

from media_server.app import create_app
from media_server.config import AppConfig
from media_server.pace import Line
from media_server.security import TokenError, open_grant, seal_grant

MB = 1_000_000


class _Clock:
    """Time that passes only while somebody waits."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += max(0.0, seconds)


def _line(watched: bool = False) -> tuple[Line, _Clock]:
    clock = _Clock()
    return Line(watched=lambda: watched, clock=clock, sleep=clock.sleep), clock


def _took(line: Line, clock: _Clock, rates: list[tuple[int, int]], pieces: int) -> float:
    """Seconds for so many pieces of a megabyte of every download, sent in turns."""
    async def send() -> None:
        waits = [line.pace(rate) for rate in rates]
        for _ in range(pieces):
            for wait in waits:
                assert wait is not None
                await wait(MB)
    began = clock.now
    asyncio.run(send())
    return clock.now - began


def test_a_download_keeps_to_its_speed_and_to_a_half_of_it_while_somebody_watches() -> None:
    assert _took(*_line(), [(2 * MB, 0)], 10) == pytest.approx(5)
    assert _took(*_line(watched=True), [(2 * MB, 0)], 10) == pytest.approx(10)


def test_all_of_them_together_keep_to_the_speed_of_the_line() -> None:
    assert _took(*_line(), [(0, 4 * MB)] * 2, 10) == pytest.approx(5)
    # The slower of the two limits decides.
    assert _took(*_line(), [(MB, 4 * MB)], 10) == pytest.approx(10)


def test_time_nobody_used_is_not_saved_up() -> None:
    line, clock = _line()
    wait = line.pace((MB, MB))
    assert wait is not None
    asyncio.run(wait(MB))
    clock.now += 3600
    began = clock.now
    asyncio.run(wait(MB))
    assert clock.now - began == pytest.approx(1)


def test_without_a_limit_nothing_waits() -> None:
    assert _line()[0].pace((0, 0)) is None


@pytest.mark.parametrize("rate", [[1], [1, 2, 3], ["1", 2], [-1, 0], [True, 0], {"0": 1}, 5, [10**12 + 1, 0]], ids=str)
def test_a_ticket_with_a_limit_that_makes_no_sense_opens_nothing(app_config: AppConfig, rate: object) -> None:
    from test_token_purpose import _legacy_payload, _seal_raw

    key = app_config.security.transfer_key
    payload = _legacy_payload(disposition="attachment") | {"purpose": "download"}
    assert open_grant(_seal_raw(key, payload | {"rate": [5, 7]}), key=key, clock_skew_seconds=0, now=100).rate == (5, 7)
    with pytest.raises(TokenError):
        open_grant(_seal_raw(key, payload | {"rate": rate}), key=key, clock_skew_seconds=0, now=100)


def test_the_service_slows_a_download_and_never_what_is_played(app_config: AppConfig, media_root: Path) -> None:
    (media_root / "film.mp4").write_bytes(b"x" * 300_000)
    (media_root / "song.txt").write_bytes(b"y" * 100_000)
    config = replace(app_config, transfer=replace(app_config.transfer, chunk_size=65536))
    app = create_app(config)
    waited: list[float] = []

    async def noted(seconds: float) -> None:
        waited.append(seconds)

    app.state.line.sleep = noted
    with TestClient(app) as client:
        slow = {"purpose": "download", "disposition": "attachment", "rate": (100_000, 0)}
        assert len(client.get(f"/v1/files/{ticket(config, 'film.mp4', **slow)}").content) == 300_000
        assert max(waited) == pytest.approx(3, abs=0.4), "300 kB przy 100 kB/s to trzy sekundy"
        waited.clear()
        assert client.get(f"/v1/archives/{ticket(config, 'film.mp4', 'song.txt', kind='archive', rate=(100_000, 0))}").status_code == 200
        assert waited, "archiwum idzie bez ograniczenia"
        waited.clear()
        assert client.get(f"/v1/files/{ticket(config, 'film.mp4', purpose='play', disposition='inline', rate=(100_000, 0))}").status_code == 200
        assert client.get(f"/v1/files/{ticket(config, 'film.mp4', purpose='download', disposition='attachment')}").status_code == 200
        assert waited == []


def test_only_a_visitor_from_outside_has_the_speed_of_the_panel(bridge_behind_proxy, bridge_db, bridge_library, bridge_php) -> None:
    bridge_library.scan("music", "music", ["Album/01.mp3", "Album/02.mp3"])
    bridge_db.user("ola")
    songs = [bridge_db.item_id("Album/01.mp3"), bridge_db.item_id("Album/02.mp3")]

    def rates(address: str) -> list[tuple[int, int]]:
        client = bridge_behind_proxy.client(proto="https", address=address)
        assert client.sign_in("ola").status == 200
        tickets = [client.post("file", {"media_item_id": songs[0], "inline": inline}).json["transfer"]["url"].rpartition("/")[2] for inline in (False, True)]
        tickets.append(client.post("archive", {"media_item_ids": songs}).json["transfer"]["form"]["token"])
        return [open_grant(sealed, key=bridge_php.transfer_key, clock_skew_seconds=5).rate for sealed in tickets]

    assert rates("8.8.8.8") == [(0, 0)] * 3, "po aktualizacji nic się nie zmienia"
    bridge_db.setting("download_speed_one", "8")
    bridge_db.setting("download_speed_all", "20")
    assert rates("8.8.8.8") == [(MB, 2_500_000), (0, 0), (MB, 2_500_000)]
    assert rates("192.168.1.20") == [(0, 0)] * 3


def test_a_limit_is_sealed_only_into_a_download(app_config: AppConfig) -> None:
    from media_server.security import GrantItem

    key = app_config.security.transfer_key
    for disposition, purpose, rate in (("attachment", "download", (5, 6)), ("inline", "play", (0, 0))):
        sealed = seal_grant(key=key, kind="file", items=[GrantItem("music", "a.mp3")], download_name="a.mp3", disposition=disposition, purpose=purpose, rate=(5, 6), now=100)
        assert open_grant(sealed, key=key, clock_skew_seconds=0, now=100).rate == rate
