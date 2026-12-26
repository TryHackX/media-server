"""The sign-in page in a real browser. Run by hand before a release that touches it (see browser_harness.py)."""
from __future__ import annotations

import re

import pytest
from bridge_harness import TEST_PASSWORD
from browser_harness import Site, Viewer


@pytest.mark.parametrize("password", [TEST_PASSWORD, "zupelnie-inne-haslo"])
def test_a_form_sent_before_the_server_answered_is_sent_once_it_has(site: Site, viewer: Viewer, password: str) -> None:
    site.database.user("szybki")
    held: list = []
    viewer.page.route(re.compile("action=auth_state"), lambda route: held.append(route))
    sent: list[str] = []
    viewer.page.on("request", lambda request: sent.append(request.url) if "action=login" in request.url else None)
    viewer.page.goto(f"{site.url}/login/")
    viewer.page.fill("input[name=username]", "szybki")
    viewer.page.fill("input[name=password]", password)
    viewer.page.press("input[name=password]", "Enter")
    viewer.page.wait_for_timeout(500)
    assert held and not sent and viewer.page.get_by_role("button", name="Sprawdzanie…").is_disabled()
    held.pop().continue_()
    if password == TEST_PASSWORD:
        viewer.page.wait_for_url(lambda url: "/login/" not in url)
    else:
        viewer.page.get_by_role("alert").wait_for()
        assert viewer.page.input_value("input[name=username]") == "szybki"
    assert len(sent) == 1
