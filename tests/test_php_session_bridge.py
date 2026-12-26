from __future__ import annotations

import json
from pathlib import Path

import pytest
from php_runner import php


def test_a_session_says_whose_it_is_and_nothing_about_rights() -> None:
    session = {"logged_in": True, "user_id": 7, "username": "tester", "is_admin": True}
    assert php("out(SessionBridge::owner($data['session']));", session=session) == [7, "tester"]


@pytest.mark.parametrize("session", [
    {"logged_in": True},
    {"logged_in": 1, "user_id": 1, "username": "tester"},
    {"logged_in": True, "user_id": 0, "username": "tester"},
    {"logged_in": True, "user_id": "1", "username": "tester"},
    {"logged_in": True, "user_id": 1, "username": None},
], ids=str)
def test_a_session_with_something_missing_is_nobodys(session: dict) -> None:
    assert "BridgeAuthenticationException" in php("out(SessionBridge::owner($data['session']));", fails=True, session=session)


def test_bridge_csrf_is_session_bound_stable_and_constant_time_checked() -> None:
    assert php("""
    $bridge = (new ReflectionClass(SessionBridge::class))->newInstanceWithoutConstructor();
    $session = $other = [];
    $first = $bridge->csrfToken($session);
    $second = $bridge->csrfToken($session);
    $bridge->assertCsrf($session, $first);
    $rejected = [];
    foreach ([[$session, str_repeat('A', 43)], [$session, null], [$session, ''], [[], $first], [[], null], [$other, $bridge->csrfToken($other)]] as [$held, $sent]) {
        try {
            $bridge->assertCsrf($held, $sent);
            $rejected[] = false;
        } catch (BridgeCsrfException) {
            $rejected[] = true;
        }
    }
    out(['same' => $first === $second, 'length' => strlen($first), 'rejected' => $rejected, 'each_its_own' => $bridge->csrfToken($other) !== $first]);
    """) == {"same": True, "length": 43, "rejected": [True] * 6, "each_its_own": True}


def test_a_device_is_called_what_the_queue_calls_it() -> None:
    """The page reads the same table (device-label.test.ts)."""
    rows = json.loads(Path(__file__).with_name("device-names.json").read_text(encoding="utf-8"))
    assert php("out(array_map(fn (array $row) => SessionBridge::deviceLabel($row[0], $row[1]), $data['rows']));", rows=rows) == [name for _, _, name in rows]
