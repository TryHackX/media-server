"""A session that ends in the middle of something, two tabs, and the password asked for once more, in a real browser."""
from __future__ import annotations

import re
from typing import Any

import pytest
from bridge_harness import TEST_PASSWORD
from browser_harness import Site, Viewer, make_film

FILM = "Dlugi.mp4"


@pytest.fixture(scope="module")
def film(_site_session: Site) -> None:
    make_film(_site_session.media / "movies" / FILM, seconds=150, megabits=2, tones=["pol"], embedded_subtitles=False)


def _end_session(site: Site) -> None:
    site.database.execute("UPDATE user_sessions SET revoked_at = CURRENT_TIMESTAMP(6)")


def _new_list(viewer: Viewer, name: str) -> None:
    """Fills in the form of a new playlist, down to its button."""
    viewer.page.goto(f"{viewer.site.url}/account/#collections")
    viewer.page.get_by_text("Utwórz nową listę").click()
    viewer.page.get_by_placeholder(re.compile("Np\\.|Nazwa")).first.fill(name)


def _lists(site: Site) -> list[str]:
    return [row["name"] for row in site.database.rows("SELECT name FROM user_collections ORDER BY id")]


def test_what_was_typed_is_saved_after_signing_in_again_on_the_same_page(site: Site, viewer: Viewer) -> None:
    site.database.user("ola")
    viewer.sign_in("ola")
    _new_list(viewer, "Na wieczór")
    address = viewer.page.url
    _end_session(site)
    viewer.page.get_by_role("button", name=re.compile("Utwórz")).last.click()
    dialog = viewer.page.get_by_role("dialog", name="Sesja wygasła")
    dialog.wait_for()
    assert dialog.get_by_label("Użytkownik").input_value() == "ola"
    dialog.get_by_label("Hasło").fill("nie to hasło")
    dialog.get_by_role("button", name="Zaloguj się").click()
    dialog.get_by_text("Nieprawidłowy login lub hasło.").wait_for()
    dialog.get_by_label("Hasło").fill(TEST_PASSWORD)
    dialog.get_by_role("button", name="Zaloguj się").click()
    viewer.wait_until(lambda: _lists(site) == ["Na wieczór"], "lista nie powstała po zalogowaniu")
    assert viewer.page.url == address and dialog.count() == 0


def test_a_puzzle_this_page_cannot_show_is_solved_on_the_sign_in_page_in_another_tab(site: Site, viewer: Viewer) -> None:
    for key, value in {"captcha_provider": "turnstile", "captcha_site_key_turnstile": "public", "captcha_secret_key_turnstile": "secret",
                       "captcha_login_mode": "after", "captcha_login_after": "1"}.items():
        site.database.setting(key, value)
    site.database.user("ola")
    viewer.sign_in("ola")
    _new_list(viewer, "Po zagadce")
    _end_session(site)
    viewer.page.context.clear_cookies()
    viewer.page.get_by_role("button", name=re.compile("Utwórz")).last.click()
    dialog = viewer.page.get_by_role("dialog", name="Sesja wygasła")
    for password in ("nie to hasło", TEST_PASSWORD):
        dialog.get_by_label("Hasło").fill(password)
        dialog.get_by_role("button", name="Zaloguj się").click()
        viewer.page.wait_for_timeout(300)
    with viewer.page.expect_popup() as opened:
        dialog.get_by_role("link", name="Otwórz stronę logowania").click()
    second = opened.value
    second.wait_for_load_state()
    site.database.setting("captcha_provider", "none")
    Viewer(second, site).sign_in("ola")
    viewer.page.evaluate("window.dispatchEvent(new Event('focus'))")
    viewer.wait_until(lambda: _lists(site) == ["Po zagadce"], "lista nie powstała po zalogowaniu w drugiej karcie")


def test_somebody_else_signing_in_repeats_nothing(site: Site, viewer: Viewer) -> None:
    site.database.user("ola")
    site.database.user("jan")
    viewer.sign_in("ola")
    _new_list(viewer, "Oli")
    _end_session(site)
    viewer.page.get_by_role("button", name=re.compile("Utwórz")).last.click()
    dialog = viewer.page.get_by_role("dialog", name="Sesja wygasła")
    dialog.get_by_label("Użytkownik").fill("jan")
    dialog.get_by_label("Hasło").fill(TEST_PASSWORD)
    with viewer.page.expect_navigation():
        dialog.get_by_role("button", name="Zaloguj się").click()
    viewer.page.locator(".user-chip__name", has_text="jan").wait_for()
    assert _lists(site) == []


def test_a_tab_from_before_another_sign_in_goes_on_working(site: Site, viewer: Viewer) -> None:
    site.database.user("ola")
    viewer.sign_in("ola")
    _new_list(viewer, "Z pierwszej karty")
    second = viewer.page.context.new_page()
    second.goto(f"{site.url}/login/")
    second.wait_for_url(lambda url: "/login/" not in url)
    second.get_by_role("button", name="Wyloguj").click()
    second.wait_for_url(re.compile("/login/"))
    second.get_by_text("Wylogowano.").wait_for()
    Viewer(second, site).sign_in("ola")
    viewer.page.get_by_role("button", name=re.compile("Utwórz")).last.click()
    viewer.wait_until(lambda: _lists(site) == ["Z pierwszej karty"], "pierwsza karta nie zapisuje")
    assert viewer.page.get_by_role("dialog").count() == 0


def test_a_film_goes_on_when_its_session_has_ended(film: None, site: Site, viewer: Viewer) -> None:
    site.catalogue()
    site.database.user("ola")
    viewer.sign_in("ola")
    viewer.open_film(FILM)
    _end_session(site)
    viewer.hurry(8)
    toast = viewer.page.locator(".toast", has_text="Sesja wygasła")
    toast.wait_for(timeout=20_000)
    viewer.hurry(1)
    viewer.page.wait_for_timeout(1500)
    assert not viewer.state()["video"]["paused"] and "/movies/" in viewer.page.url and toast.count() == 1

    def place() -> int:
        return site.database.value("SELECT MAX(last_position_ms) FROM playback_stats") or 0

    saved = place()
    toast.get_by_role("button", name="Zaloguj się").click()
    dialog = viewer.page.get_by_role("dialog", name="Sesja wygasła")
    dialog.get_by_label("Hasło").fill(TEST_PASSWORD)
    dialog.get_by_role("button", name="Zaloguj się").click()
    dialog.wait_for(state="hidden")
    assert not viewer.state()["video"]["paused"]
    viewer.wait_until(lambda: viewer.clock() * 1000 > saved + 6000, "film nie idzie dalej")
    viewer.page.keyboard.press("Space")
    viewer.wait_until(lambda: place() > saved, "miejsce się nie zapisuje")


def test_stars_given_without_a_network_reach_the_server_when_it_is_back(site: Site, viewer: Viewer) -> None:
    for name in ("01 - Utwór.mp3", "02 - Drugi.mp3"):
        (site.media / "music" / "Album").mkdir(parents=True, exist_ok=True)
        (site.media / "music" / "Album" / name).write_bytes(name.encode())
    site.catalogue()
    site.database.user("ola")
    viewer.sign_in("ola")
    viewer.page.goto(f"{site.url}/music/?directory={site.database.directory_id('Album', 'music')}")
    cards = viewer.page.locator(".media-card")
    cards.first.wait_for()
    viewer.page.context.set_offline(True)
    cards.nth(0).get_by_role("button", name="Ulubione").click()
    viewer.page.get_by_text("Brak połączenia. Zapisze się, gdy wróci.").first.wait_for()
    cards.nth(1).get_by_role("button", name="Ulubione").click()
    viewer.page.wait_for_timeout(500)

    def hearts() -> list[str]:
        return [row["relative_path"] for row in site.database.rows(
            "SELECT mi.relative_path FROM user_ratings ur INNER JOIN media_items mi ON mi.id = ur.media_item_id WHERE ur.favorite = 1 ORDER BY mi.relative_path")]
    assert hearts() == [] and cards.nth(1).get_by_role("button", name="Ulubione").get_attribute("aria-pressed") == "true"
    viewer.page.context.set_offline(False)
    viewer.wait_until(lambda: len(hearts()) == 2, "serca nie doszły po powrocie sieci")


def test_an_account_switched_off_ends_at_the_sign_in_page_and_another_one_gets_in(site: Site, viewer: Viewer) -> None:
    user = site.database.user("ola")
    site.database.user("jan")
    viewer.sign_in("ola")
    # The start page still asking would be sent to sign in by itself, across the visit below.
    viewer.page.wait_for_load_state("networkidle")
    site.database.execute("UPDATE users SET is_active = 0, disabled_at = CURRENT_TIMESTAMP(6) WHERE id = %s", (user,))
    loads: list[str] = []
    viewer.page.on("request", lambda request: loads.append(request.url) if request.is_navigation_request() else None)
    viewer.page.goto(f"{site.url}/collections/")
    viewer.page.wait_for_url(re.compile("/login/"))
    viewer.page.wait_for_timeout(2500)
    assert "/login/" in viewer.page.url and len(loads) == 2, loads
    viewer.page.fill("input[name=username]", "ola")
    viewer.page.fill("input[name=password]", TEST_PASSWORD)
    viewer.page.press("input[name=password]", "Enter")
    viewer.page.get_by_text("To konto jest wyłączone. Włączyć je może administrator.").wait_for()
    assert viewer.page.input_value("input[name=password]") == TEST_PASSWORD
    viewer.page.fill("input[name=username]", "jan")
    viewer.page.press("input[name=password]", "Enter")
    viewer.page.wait_for_url(re.compile("/collections/"))


def test_an_unconfirmed_account_is_shown_the_way_to_a_new_link(site: Site, viewer: Viewer) -> None:
    site.database.user("ola", active=False, verified=False)

    def as_if_it_sent_mail(route: Any) -> None:
        answer = route.fetch()
        route.fulfill(response=answer, json={**answer.json(), "sends_mail": True})

    viewer.page.route(re.compile("action=auth_state"), as_if_it_sent_mail)
    viewer.page.goto(f"{site.url}/login/")
    viewer.page.fill("input[name=username]", "ola")
    viewer.page.fill("input[name=password]", TEST_PASSWORD)
    viewer.page.press("input[name=password]", "Enter")
    viewer.page.get_by_label("Adres e-mail użyty przy rejestracji").wait_for()


def test_signing_out_without_a_connection_says_that_it_did_not_work(site: Site, viewer: Viewer) -> None:
    site.database.user("ola")
    viewer.sign_in("ola")
    viewer.page.locator(".user-chip__name").wait_for()
    viewer.page.route(re.compile("action=logout"), lambda route: route.abort())
    viewer.page.get_by_role("button", name="Wyloguj").click()
    viewer.page.locator(".toast", has_text="Nie udało się wylogować").wait_for()
    assert "/login/" not in viewer.page.url and viewer.page.get_by_role("button", name="Wyloguj").is_enabled()


def test_a_server_that_wakes_up_late_still_takes_the_form(site: Site, viewer: Viewer) -> None:
    site.database.user("ola")
    refusals = [503, 503]
    viewer.page.route(re.compile("action=auth_state"), lambda route: route.fulfill(status=refusals.pop(), body="{}") if refusals else route.continue_())
    viewer.page.goto(f"{site.url}/login/")
    viewer.page.fill("input[name=username]", "ola")
    viewer.page.fill("input[name=password]", TEST_PASSWORD)
    viewer.page.press("input[name=password]", "Enter")
    viewer.page.get_by_text("Serwer nie odpowiada. Próbuję ponownie…").wait_for()
    viewer.page.wait_for_url(lambda url: "/login/" not in url, timeout=20_000)


def test_a_borrowed_device_forgets_with_the_browser(site: Site, viewer: Viewer) -> None:
    site.database.user("ola")

    def lasts() -> bool:
        return next(cookie["expires"] for cookie in viewer.page.context.cookies() if cookie["name"] == "TRYHACKXTESTSESSID") > 0

    viewer.sign_in("ola")
    assert lasts()
    viewer.page.context.clear_cookies()
    viewer.page.goto(f"{site.url}/login/")
    viewer.page.fill("input[name=username]", "ola")
    viewer.page.fill("input[name=password]", TEST_PASSWORD)
    viewer.page.get_by_label("To nie jest moje urządzenie.").check()
    viewer.page.press("input[name=password]", "Enter")
    viewer.page.wait_for_url(lambda url: "/login/" not in url, wait_until="domcontentloaded")
    assert not lasts()


def test_a_puzzle_an_ad_blocker_stopped_is_explained_and_can_be_asked_for_again(site: Site, viewer: Viewer) -> None:
    for key, value in {"captcha_provider": "turnstile", "captcha_site_key_turnstile": "public", "captcha_secret_key_turnstile": "secret",
                       "captcha_login_mode": "always"}.items():
        site.database.setting(key, value)
    site.database.user("ola")
    asked: list[str] = []

    def blocked(route) -> None:
        asked.append(route.request.url)
        route.abort()

    viewer.page.route(re.compile("challenges.cloudflare.com"), blocked)
    viewer.page.goto(f"{site.url}/login/")
    viewer.page.get_by_text("Nie udało się wczytać sprawdzenia antybotowego.").wait_for()
    viewer.page.fill("input[name=username]", "ola")
    viewer.page.fill("input[name=password]", TEST_PASSWORD)
    viewer.page.press("input[name=password]", "Enter")
    viewer.page.get_by_role("alert").get_by_text("Wyłącz blokowanie reklam").wait_for()
    assert viewer.page.input_value("input[name=password]") == TEST_PASSWORD
    viewer.page.locator(".captcha-widget").get_by_role("button", name="Spróbuj ponownie").click()
    viewer.wait_until(lambda: len(asked) == 2, "skrypt nie był proszony drugi raz")


def test_the_panel_asks_for_the_password_and_then_does_what_was_asked(site: Site, viewer: Viewer) -> None:
    site.database.user("szefowa", role="super_admin")
    person = site.database.user("ola")
    viewer.sign_in("szefowa")
    viewer.page.goto(f"{site.url}/admin/#accounts")
    card = viewer.page.locator(".admin-user", has_text="ola@example.test")
    card.get_by_label("Rola").select_option("admin")
    card.get_by_role("button", name="Zapisz").click()
    dialog = viewer.page.get_by_role("dialog", name="Podaj swoje hasło")
    dialog.get_by_label("Hasło").fill("nie to hasło")
    dialog.get_by_role("button", name="Potwierdź").click()
    dialog.get_by_text("Obecne hasło jest nieprawidłowe.").wait_for()
    dialog.get_by_label("Hasło").fill(TEST_PASSWORD)
    dialog.get_by_role("button", name="Potwierdź").click()
    viewer.wait_until(lambda: site.database.value("SELECT role FROM users WHERE id = %s", (person,)) == "admin", "rola się nie zmieniła")


def test_a_shared_account_keeps_its_choices_in_the_browser_and_has_no_security_of_its_own(site: Site, viewer: Viewer) -> None:
    site.database.user("goscie", guest=True, group="guest")
    viewer.sign_in("goscie")
    viewer.page.goto(f"{site.url}/account/#settings")
    viewer.page.get_by_role("button", name="Ustawienia").wait_for()
    assert viewer.page.get_by_role("button", name="Bezpieczeństwo").count() == 0
    assert viewer.page.get_by_role("button", name="Udostępnij profil").count() == 0
    language = viewer.page.locator("article", has=viewer.page.get_by_role("heading", name="Język interfejsu"))
    language.get_by_label("Język").select_option("en")
    language.get_by_role("button", name="Zapisz").click()
    viewer.page.get_by_role("button", name="Settings").wait_for()
    # The second choice must not take the first one back.
    viewer.page.get_by_role("radio", name=re.compile("Estoril Blue")).or_(viewer.page.get_by_role("button", name=re.compile("Estoril Blue"))).first.click()
    viewer.wait_until(lambda: "blue" in viewer.page.evaluate("localStorage.getItem('media-guest-preferences')"), "wybór motywu się nie zapisał")
    viewer.page.reload()
    viewer.page.get_by_role("button", name="Settings").wait_for()
    assert viewer.page.evaluate("document.documentElement.dataset.theme") == "blue"
    assert site.database.value("SELECT preferences_json FROM users") is None
