"""A television and its remote control, in a real browser: four arrows, OK, and nothing else.

Run by hand before a release that touches the look of the pages or the film window (see browser_harness.py).
"""
from __future__ import annotations

import pytest
from bridge_harness import TEST_PASSWORD
from browser_harness import Site, Viewer, make_film

TELEVISION = {"viewport": {"width": 1920, "height": 1080},
              "user_agent": "Mozilla/5.0 (SMART-TV; LINUX; Tizen 8.0) AppleWebKit/537.36 (KHTML, like Gecko) 108.0.5359.1/8.0 TV Safari/537.36"}
FILMS = [f"Film {letter}.mkv" for letter in "ABCDEFG"]


@pytest.fixture(scope="module")
def films(_site_session: Site) -> None:
    folder = _site_session.media / "movies" / "Pilot"
    folder.mkdir(parents=True, exist_ok=True)
    for name in FILMS:
        make_film(folder / name, seconds=60, size="160x90", rate=5)


@pytest.fixture
def household(films: None, site: Site, viewer: Viewer) -> Viewer:
    site.catalogue()
    site.database.user("widz")
    viewer.sign_in("widz")
    _open(viewer)
    return viewer


def _open(viewer: Viewer) -> None:
    """A folder of its own: what other tests left stands beside it."""
    viewer.page.goto(f"{viewer.site.url}/movies/?directory={viewer.site.database.directory_id('Pilot', 'movies')}")
    viewer.page.locator(".media-card__open").nth(len(FILMS) - 1).wait_for()


def _press(viewer: Viewer, *keys: str) -> str:
    """Press the keys of the remote; what the mark stands on afterwards."""
    for key in keys:
        viewer.page.keyboard.press(key)
        viewer.page.wait_for_timeout(350)
    return viewer.page.evaluate("() => document.activeElement.getAttribute('aria-label') ?? document.activeElement.textContent.trim()")


@pytest.mark.parametrize("viewer", [TELEVISION], indirect=True)
def test_the_remote_walks_the_cards_the_menu_and_the_film(household: Viewer) -> None:
    page = household.page
    assert _press(household, "ArrowDown") == "Odtwórz Film A"
    assert _press(household, "ArrowRight", "ArrowRight") == "Odtwórz Film C"
    # Six cards in the first row of a television, one in the second: down leads there from every column, and up again.
    row = page.evaluate("() => { const cards = [...document.querySelectorAll('.media-card')]; return cards.filter((card) => card.offsetTop === cards[0].offsetTop).length; }")
    assert 3 < row < 7 and _press(household, "ArrowDown") == f"Odtwórz {FILMS[-1 if row > 4 else min(row + 2, 6)][:-4]}"
    # Left of the first column stands the menu, and its last entries are not under the cards.
    _press(household, "ArrowUp", *["ArrowLeft"] * 6)
    assert page.evaluate("() => document.activeElement.closest('.sidebar') !== null")
    assert _press(household, "ArrowRight").startswith("Odtwórz Film")

    _open(household)
    _press(household, "ArrowDown", "Enter")
    household.wait_for_picture()
    household.wait(lambda: page.evaluate("() => document.fullscreenElement !== null"), "film nie zajął całego ekranu")
    before = household.clock()
    assert _press(household, "ArrowRight") == "Pauza"
    household.wait(lambda: household.clock() > before + 9, "strzałka w prawo nie przewinęła filmu")
    assert _press(household, "ArrowDown") == "Napisy i dźwięk"
    assert _press(household, "ArrowLeft") == "Pauza"
    _press(household, "Enter")
    household.wait(lambda: household.state()["video"]["paused"], "OK nie zatrzymało filmu")


def test_on_a_computer_the_arrows_scroll_until_the_keyboard_is_among_the_cards(household: Viewer) -> None:
    page = household.page
    page.evaluate("() => { document.body.style.minHeight = '4000px'; }")
    page.keyboard.press("ArrowDown")
    household.wait(lambda: page.evaluate("window.scrollY") > 0, "strzałka nie przewinęła strony")
    assert page.evaluate("document.activeElement === document.body")
    page.locator(".media-card__open").first.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    assert _press(household, "ArrowRight") == "Odtwórz Film B"


@pytest.mark.parametrize("viewer", [TELEVISION], indirect=True)
def test_a_phone_lets_the_television_in(site: Site, viewer: Viewer) -> None:
    site.database.user("ola")
    screen = viewer.page
    screen.goto(f"{site.url}/login/?next=/movies/")
    letters = screen.locator(".device-code__letters")
    letters.wait_for()
    code = letters.inner_text().replace(" ", "")
    # The phone is not signed in yet: the question waits until it is.
    phone = screen.context.browser.new_context(viewport={"width": 390, "height": 844}, locale="pl-PL").new_page()
    phone.goto(f"{site.url}/account/?device={code}")
    phone.wait_for_url("**/login/**")
    phone.fill("input[name=username]", "ola")
    phone.fill("input[name=password]", TEST_PASSWORD)
    phone.press("input[name=password]", "Enter")
    question = phone.get_by_role("dialog", name="Zalogować to urządzenie?")
    question.get_by_text("Telewizor prosi o zalogowanie na konto ola").wait_for()
    assert "device=" not in phone.url
    question.get_by_role("button", name="Zaloguj to urządzenie").click()
    phone.get_by_text("Urządzenie jest zalogowane.").wait_for()
    screen.wait_for_url("**/movies/", timeout=15000)
    screen.locator(".sidebar").get_by_text("ola").wait_for()
    phone.context.close()


@pytest.mark.parametrize("viewer", [TELEVISION], indirect=True)
def test_a_refused_television_says_so_and_offers_another_code(site: Site, viewer: Viewer) -> None:
    site.database.user("ola")
    screen = viewer.page
    screen.goto(f"{site.url}/login/")
    letters = screen.locator(".device-code__letters")
    letters.wait_for()
    first = letters.inner_text()
    phone = screen.context.browser.new_context(locale="pl-PL").new_page()
    other = Viewer(phone, site)
    other.sign_in("ola")
    phone.goto(f"{site.url}/account/#security")
    phone.get_by_label("Kod z telewizora").fill(first.lower())
    phone.get_by_role("button", name="Dalej").click()
    phone.get_by_role("button", name="Odmów").click()
    screen.get_by_text("Na telefonie odmówiono tego logowania.").wait_for()
    # OK on the remote is enough: the button has the mark.
    screen.keyboard.press("Enter")
    letters.wait_for()
    assert letters.inner_text() != first
    screen.get_by_role("button", name="Zaloguj hasłem").click()
    assert screen.evaluate("document.activeElement.name") == "username"
    phone.context.close()
