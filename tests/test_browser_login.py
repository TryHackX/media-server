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
    """An answer over an empty sign-in form would look like a sign-out."""
    site.database.user("zalogowany")
    viewer.sign_in("zalogowany")
    page = viewer.page
    page.goto(f"{site.url}/login/?email_change={'a' * 43}")
    page.get_by_role("alert").wait_for()
    assert page.locator("input").count() == 0
    page.get_by_role("link", name="Przejdź do biblioteki").click()
    page.locator(".app-shell, .sidebar").first.wait_for()


def _sign_up(viewer: Viewer, name: str) -> None:
    page = viewer.page
    page.fill("input[name=username]", name)
    page.fill("input[name=email]", "nowa@example.test")
    page.fill("input[name=password]", "wystarczajaco dlugie")
    page.get_by_role("button", name="Załóż konto").click()


def test_signing_up_says_who_opens_the_account(site: Site, viewer: Viewer) -> None:
    """On a server without mail everybody waited for a letter that was never sent."""
    site.database.setting("registration_enabled", "1")
    # Who registers is not a robot here: the question is somebody else's test.
    site.database.setting("captcha_protect_registration", "0")
    page = viewer.page
    page.goto(f"{site.url}/login/")
    page.get_by_role("button", name="Nie masz konta?").click()
    page.get_by_text("Konto uruchomi administrator. Ten serwer nie wysyła poczty.").wait_for()
    for wrong in ("żółta łódź", "ab", "a/b/c"):
        _sign_up(viewer, wrong)
        assert not page.evaluate("document.querySelector('#username').validity.valid"), wrong
        assert not any("action=register" in query for _method, _path, query, _status in site.requests), "poszło do serwera"
    _sign_up(viewer, "nowa.osoba-1")
    page.get_by_text("Konto założone. Ten serwer nie wysyła poczty, więc konto uruchomi administrator.").wait_for()
    assert page.get_by_text("Nie dotarł link aktywacyjny?").count() == 0
    page.fill("input[name=username]", "nowa.osoba-1")
    page.fill("input[name=password]", "wystarczajaco dlugie")
    page.press("input[name=password]", "Enter")
    page.get_by_text("To konto czeka, aż uruchomi je administrator.").wait_for()


def test_a_refused_sign_up_says_why_and_keeps_the_password(site: Site, viewer: Viewer) -> None:
    for name, value in (("registration_enabled", "1"), ("captcha_protect_registration", "0"), ("registration_requires_activation", "0")):
        site.database.setting(name, value)
    site.database.user("zajeta")
    page = viewer.page
    page.goto(f"{site.url}/login/")
    page.get_by_role("button", name="Nie masz konta?").click()
    page.get_by_text("Zalogujesz się od razu po założeniu konta.").wait_for()
    _sign_up(viewer, "zajeta")
    page.get_by_text("Ta nazwa użytkownika jest już zajęta.").wait_for()
    assert page.input_value("input[name=password]") == "wystarczajaco dlugie"
