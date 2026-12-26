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


def test_the_other_form_takes_the_keyboard_with_it(site: Site, viewer: Viewer) -> None:
    site.database.setting("registration_enabled", "1")
    page = viewer.page
    page.goto(f"{site.url}/login/")
    page.get_by_role("button", name="Nie masz konta?").click()
    assert page.title() == "Rejestracja · TryHackX Media"
    assert page.evaluate("document.activeElement.id") == "username"


def test_a_link_from_a_letter_leaves_somebody_signed_in_signed_in(site: Site, viewer: Viewer) -> None:
    """The answer stood over an empty sign-in form, as if they had been signed out (M05-N31)."""
    site.database.user("zalogowany")
    viewer.sign_in("zalogowany")
    page = viewer.page
    page.goto(f"{site.url}/login/?email_change={'a' * 43}")
    page.get_by_role("alert").wait_for()
    assert page.locator("input").count() == 0
    page.get_by_role("link", name="Przejdź do biblioteki").click()
    page.locator(".app-shell, .sidebar").first.wait_for()
