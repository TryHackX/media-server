"""Which devices the queue panel offers (PlaybackQueues::visibleQueueDevices).

Rows carry the session that saved them, so a phone that signed out is not offered for "Przejmij".
"""
from __future__ import annotations

from php_runner import php


def _visible(rows: list[dict], device_id: str = "this-device") -> list[dict]:
    return php("out(PlaybackQueues::visibleQueueDevices($data['rows'], $data['device']));", rows=rows, device=device_id)


def _row(device: str, label: str, state: str, recent: int = 1) -> dict:
    return {"device_id": device, "device_label": label, "session_state": state, "is_recent": recent}


def _shown(rows: list[dict]) -> list[tuple[str, bool]]:
    return [(row["device_id"], row["is_live"]) for row in rows]


def test_a_signed_out_device_is_not_offered() -> None:
    shown = _visible([
        _row("phone", "Android · Chrome", "closed"),
        _row("laptop", "Windows · Firefox", "open"),
    ])
    assert _shown(shown) == [("laptop", True)]


def test_an_open_session_is_live_and_an_expired_one_is_only_recent() -> None:
    shown = _visible([
        _row("laptop", "Windows · Firefox", "open"),
        _row("phone", "Android · Chrome", "idle"),
        _row("tablet", "iOS · Safari", "unknown"),
    ])
    assert _shown(shown) == [("laptop", True), ("phone", False), ("tablet", False)]


def test_a_device_idle_for_more_than_a_week_is_gone() -> None:
    shown = _visible([
        _row("phone", "Android · Chrome", "idle", recent=0),
        _row("tv", "Linux · Chrome", "open", recent=0),
    ])
    assert _shown(shown) == [("tv", True)], "a live device stays however old its queue is"


def test_one_browser_under_two_ids_is_listed_once() -> None:
    # Site data cleared on the phone: a new device id, the same name, twice "Android · Chrome".
    shown = _visible([
        _row("phone-new", "Android · Chrome", "idle"),
        _row("phone-old", "Android · Chrome", "unknown"),
    ])
    assert _shown(shown) == [("phone-new", False)]


def test_a_live_device_wins_over_a_newer_idle_row_of_its_name() -> None:
    shown = _visible([
        _row("phone-old", "Android · Chrome", "idle"),
        _row("phone", "Android · Chrome", "open"),
    ])
    assert _shown(shown) == [("phone", True)]


def test_the_asking_device_is_kept_and_its_name_hides_nothing() -> None:
    # Another computer of the same make, or this browser before its data was cleared:
    # either way a queue that can still be resumed here.
    shown = _visible([
        _row("laptop", "Windows · Chrome", "idle"),
        _row("this-device", "Windows · Chrome", "closed"),
    ])
    assert _shown(shown) == [("laptop", False), ("this-device", True)]


def test_devices_without_a_name_are_not_merged() -> None:
    shown = _visible([
        _row("a", "", "idle"),
        _row("b", "", "idle"),
    ])
    assert _shown(shown) == [("a", False), ("b", False)]
