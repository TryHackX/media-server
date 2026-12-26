"""The administrator's panel and the account page in a real browser: nothing typed is lost, and every outcome is said."""
from __future__ import annotations

import json
import re

import pytest
from bridge_harness import TEST_PASSWORD
from browser_harness import Viewer

NEW_PASSWORD = "calkiem nowe haslo 7"


@pytest.fixture
def operator(_songs_session, site, viewer: Viewer) -> Viewer:
    site.catalogue()
    site.database.user("szef", role="super_admin")
    viewer.sign_in("szef")
    return viewer


def _panel(viewer: Viewer, section: str) -> None:
    if "/admin/" not in viewer.page.url:
        viewer.page.goto(f"{viewer.site.url}/admin/#{section}")
    else:
        viewer.page.locator(f"button[data-section={section}]").click()
    viewer.page.wait_for_selector(".admin-stage:not([aria-busy]) > *")


def _card(viewer: Viewer, name: str):
    return viewer.page.locator(".admin-user", has=viewer.page.locator(".admin-user__identity strong", has_text=re.compile(f"^{name}$")))


def _create_account(viewer: Viewer, name: str, again: str = NEW_PASSWORD) -> None:
    form = viewer.page.locator(".admin-create")
    form.get_by_label("Nazwa użytkownika").fill(name)
    form.get_by_label("Hasło", exact=True).fill(NEW_PASSWORD)
    form.get_by_label("Powtórz hasło").fill(again)
    form.get_by_role("button", name="Utwórz konto").click()


def test_a_password_repeated_wrong_once_can_be_put_right(operator: Viewer) -> None:
    page = operator.page
    _panel(operator, "accounts")
    _create_account(operator, "ola", "inne-haslo-wpisane")
    page.wait_for_timeout(300)
    assert _card(operator, "ola").count() == 0
    page.locator(".admin-create").get_by_label("Powtórz hasło").fill(NEW_PASSWORD)
    page.get_by_role("button", name="Utwórz konto").click()
    _card(operator, "ola").wait_for()

    page.goto(f"{operator.site.url}/account/#security")
    form = page.locator("form", has=page.get_by_role("heading", name="Zmiana hasła"))
    form.get_by_label("Obecne hasło").fill(TEST_PASSWORD)
    form.get_by_label("Nowe hasło", exact=True).fill(NEW_PASSWORD)
    form.get_by_label("Powtórz nowe hasło").fill("pomylka-w-hasle")
    form.get_by_role("button", name="Zmień hasło").click()
    page.wait_for_timeout(300)
    form.get_by_label("Powtórz nowe hasło").fill(NEW_PASSWORD)
    form.get_by_role("button", name="Zmień hasło").click()
    page.get_by_text("Hasło zmienione.").wait_for()


def test_somebody_invited_with_a_link_sets_a_password_and_signs_in(operator: Viewer) -> None:
    page = operator.page
    _panel(operator, "accounts")
    page.locator(".admin-create").get_by_label("Nazwa użytkownika").fill("ola")
    page.get_by_role("button", name="Zaproś linkiem").click()
    window = page.get_by_role("dialog", name="Zaproszenie dla ola")
    window.get_by_role("img", name="Kod QR do zeskanowania telefonem").wait_for()
    address = window.get_by_role("textbox", name="Adres linku").input_value()
    page.goto(f"{operator.site.url}/login/{address.partition('/login/')[2]}")
    page.get_by_text("Konto: ola").wait_for()
    assert page.url == f"{operator.site.url}/login/"
    page.get_by_label("Hasło (min. 12 znaków)").fill(NEW_PASSWORD)
    page.get_by_label("Powtórz hasło").fill(NEW_PASSWORD)
    page.get_by_role("button", name="Zapisz hasło").click()
    page.get_by_text("Hasło ustawione. Możesz się zalogować.").wait_for()
    assert page.locator("#username").input_value() == "ola"
    page.locator("#password").fill(NEW_PASSWORD)
    page.locator("#password").press("Enter")
    page.wait_for_url(lambda url: "/login/" not in url)
    # The link has done its work, and to who keeps it says so.
    page.goto(f"{operator.site.url}/login/{address.partition('/login/')[2]}")
    page.get_by_text("Ten link został już wykorzystany.").wait_for()


def test_accounts_made_one_after_another_get_the_same_group_and_a_failed_refresh_is_no_failure(operator: Viewer) -> None:
    page, database = operator.page, operator.site.database
    _panel(operator, "groups")
    _card(operator, "Użytkownicy").get_by_role("button", name="Zapisz").click()
    _card(operator, "Użytkownicy").get_by_text("Zapisano").wait_for()
    _panel(operator, "accounts")
    for name in ("ola", "ala"):
        _create_account(operator, name)
        page.get_by_text(f"Konto {name} utworzone.").wait_for()
        _card(operator, name).wait_for()
    page.route(re.compile(r"action=admin$"), lambda route: route.abort())
    _create_account(operator, "ula")
    page.get_by_text("Konto ula utworzone.").wait_for()
    page.get_by_text("Zapisano, ale nie udało się odświeżyć listy").wait_for()
    page.unroute_all()
    groups = database.rows("SELECT u.username, g.slug FROM users u JOIN permission_groups g ON g.id = u.permission_group_id WHERE u.username IN ('ola', 'ala', 'ula')")
    assert {row["slug"] for row in groups} == {"user"} and len(groups) == 3
    _create_account(operator, "ola")
    page.get_by_text("Konto o tej nazwie już istnieje.").wait_for()


def test_what_is_being_filled_in_survives_everything_done_beside_it(operator: Viewer) -> None:
    page, database = operator.page, operator.site.database
    database.user("ola")
    database.user("ala")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url) if request.url.endswith("action=admin") else None)
    _panel(operator, "accounts")
    ola = _card(operator, "ola")
    ola.get_by_label("Nowe hasło", exact=True).fill("zaczete-haslo")
    _panel(operator, "groups")
    rights = _card(operator, "Goście").get_by_label("Ocenianie")
    rights.check()
    page.get_by_label("Nazwa nowej grupy").fill("Rodzina")
    page.get_by_role("button", name="Dodaj grupę").click()
    _card(operator, "Rodzina").wait_for()
    assert rights.is_checked()
    # The new group is on the lists at once, and so is what was typed there before.
    _panel(operator, "accounts")
    assert ola.get_by_label("Nowe hasło", exact=True).input_value() == "zaczete-haslo"
    ola.get_by_label("Grupa uprawnień").select_option(label="Rodzina")
    _card(operator, "ala").get_by_label("Konto aktywne").uncheck()
    _card(operator, "ala").get_by_role("button", name="Zapisz").click()
    _card(operator, "ala").get_by_text("Wyłączone").wait_for()
    assert ola.get_by_label("Nowe hasło", exact=True).input_value() == "zaczete-haslo"
    for section in ("overview", "security", "library", "scans", "genres", "stats", "activity"):
        _panel(operator, section)
    assert len(asked) == 2, "one reading for all nine tabs, and one after the account was saved"
    # Refreshing the tab would throw the password away, so it asks first.
    _panel(operator, "accounts")
    page.get_by_role("button", name="Odśwież").click()
    page.get_by_role("alertdialog").get_by_role("button", name="Anuluj").click()
    assert ola.get_by_label("Nowe hasło", exact=True).input_value() == "zaczete-haslo"


def test_the_list_of_files_that_failed_stays_open_while_the_numbers_move(operator: Viewer) -> None:
    page, database = operator.page, operator.site.database
    item = database.value("SELECT id FROM media_items WHERE media_kind = 'audio' ORDER BY id LIMIT 1")
    database.insert("background_jobs", job_type="metadata", payload_json=json.dumps({"media_item_id": item}), status="failed", attempts=1, last_error="Nie udało się odczytać tagów\tcan't sync")
    _panel(operator, "scans")
    page.locator(".admin-failures > summary").click()
    assert page.locator(".admin-failures__reason").inner_text() == "Nie udało się odczytać tagów can't sync"
    again = page.get_by_role("button", name=re.compile("^Spróbuj ponownie odczytać"))
    again.focus()
    live = [0]

    def status(route) -> None:
        answer = route.fetch()
        body = answer.json()
        live[0] += 1
        body["indexing"]["metadata"]["done"] = 1000 + live[0]
        route.fulfill(response=answer, json=body)

    page.route(re.compile("action=admin_indexing_status"), status)
    operator.wait(lambda: page.get_by_text(re.compile(r"^1\s?002$")).count() == 1, "liczniki się nie odświeżają", 15)
    assert again.is_visible() and again.evaluate("(button) => button === document.activeElement")
    page.unroute_all()


def test_the_progress_of_subtitles_goes_on_after_a_visit_elsewhere_and_after_a_break_in_the_network(operator: Viewer) -> None:
    page = operator.page
    answers = {"done": 0, "broken": False}

    def service(route) -> None:
        if answers["broken"]:
            route.abort()
            return
        answers["done"] += 1
        route.fulfill(json={"subtitles": {"state": "running", "finished": False, "total_files": 300, "processed_files": answers["done"],
                                          "generated_tracks": 0, "cached_tracks": 0, "errors": 0, "current_file": ""}})

    page.route(re.compile("action=admin_subtitles"), service)
    shown = lambda: int((re.search(r"Filmy: (\d+) z 300", page.locator(".admin-subtitle-cache__status").text_content() or "") or [0, "0"])[1])  # noqa: E731
    _panel(operator, "scans")
    operator.wait(lambda: shown() >= 2, "postęp nie rusza")
    _panel(operator, "library")
    page.wait_for_timeout(2500)
    _panel(operator, "scans")
    before = shown()
    operator.wait(lambda: shown() > before + 1, "po powrocie licznik stoi")
    answers["broken"] = True
    page.get_by_text("Brak odpowiedzi, pytam dalej").wait_for()
    answers["broken"] = False
    before = answers["done"]
    operator.wait(lambda: shown() > before, "po przerwie w sieci licznik stoi")
    page.unroute_all()


def test_a_saved_setting_works_at_once_and_a_field_out_of_sight_stops_nothing(operator: Viewer) -> None:
    page = operator.page
    _panel(operator, "security")
    page.get_by_label("Kto sprawdza").select_option("recaptcha_v3")
    page.get_by_label("Minimalny wynik reCAPTCHA v3").fill("5")
    page.get_by_label("Kto sprawdza").select_option("none")
    page.get_by_label("Zezwól na linki gościnne").check()
    page.get_by_role("button", name="Zapisz", exact=True).click()
    question = page.get_by_role("dialog", name="Podaj swoje hasło")
    question.get_by_label("Hasło").fill(TEST_PASSWORD)
    question.get_by_role("button", name="Potwierdź").click()
    page.get_by_text("Ustawienia zapisane.").wait_for()
    page.locator(".sidebar a[href$='/music/']").click()
    page.wait_for_selector(".media-card:not(.media-card--skeleton)")
    page.locator(".media-card", has_text="Album").locator("[aria-haspopup=menu]").click()
    page.get_by_text("Link dla osoby bez konta").first.wait_for()


def test_the_outcome_of_saving_the_library_settings_is_on_the_screen(operator: Viewer) -> None:
    page = operator.page
    _panel(operator, "library")
    page.route(re.compile("action=admin_settings"), lambda route: route.abort())
    save = page.get_by_role("button", name="Zapisz ustawienia")
    save.click()
    failed = page.get_by_text("Nie udało się zapisać ustawień.")
    failed.wait_for()
    assert (failed.bounding_box() or {}).get("width", 0) > 50
    page.unroute_all()
    save.click()
    page.get_by_text("Ustawienia zapisane.").wait_for()


def test_a_link_of_somebody_else_is_withdrawn_from_the_panel(operator: Viewer) -> None:
    site = operator.site
    site.database.user("gospodarz")
    site.database.setting("guest_links_enabled", "1")
    site.runner.run(
        "(new GuestLinks($db))->issue(identity($db, 'gospodarz'), ['target_kind' => 'directory', 'target_id' => %d], ''); out(1);" % site.database.directory_id("Album", "music")
    )
    page = operator.page
    _panel(operator, "activity")
    row = page.get_by_role("row", name=re.compile("^gospodarz Album"))
    row.get_by_role("button", name="Wycofaj").click()
    page.get_by_text("Nikt niczego nie udostępnia.").wait_for()
    page.get_by_label("Które linki").select_option("all")
    row.get_by_text("wycofany").wait_for()


def test_every_film_waiting_for_a_decision_is_shown(operator: Viewer) -> None:
    """Twenty decided, and the next page began twenty further on: half of the queue was never seen."""
    page, database = operator.page, operator.site.database
    root = database.value("SELECT id FROM media_roots WHERE slug = 'movies'")
    for number in range(45):
        database.execute("INSERT INTO media_title_lookups (root_id, subject_hash, subject_key, query_title, status, confidence, candidates_json, external_url, matched_title, matched_year)"
                         " VALUES (%s, UNHEX(SHA2(%s, 256)), %s, %s, IF(%s = 44, 'matched', 'review'), 50, NULL, 'https://www.filmweb.pl/film/-0-1', 'Trafiony', 1999)",
                         (root, number, f"Film {number}", f"Film {number:02}", number))
    genre = database.insert("media_genres", slug="proba", name_pl="Próba", name_en="Trial")
    _panel(operator, "genres")
    cards = page.locator(".admin-lookup")
    operator.wait(lambda: cards.count() == 20, "nie ma pierwszej strony")
    for card in cards.all():
        card.get_by_role("button", name="Żadne z tych").click()
    page.get_by_text("Zapisano dla:").nth(19).wait_for()
    more = page.get_by_role("button", name="Pokaż więcej")
    for count in (40, 44):
        more.click()
        operator.wait(lambda: cards.count() == count, "nie doszła następna strona")  # noqa: B023 - waited for before the next turn
    assert not more.is_visible()

    # A form with nothing in it is not a decision, and a year alone leaves the question open.
    last = cards.last
    last.get_by_text("Ustaw ręcznie").click()
    last.get_by_role("button", name="Zapisz ręcznie").click()
    last.get_by_text("Wybierz gatunek albo podaj rok.").wait_for()
    last.get_by_label("Rok", exact=True).last.fill("1987")
    last.get_by_role("button", name="Zapisz ręcznie").click()
    last.get_by_text("Pozycja czeka dalej na gatunek.").wait_for()
    last.get_by_label("Próba").check()
    last.get_by_role("button", name="Zapisz ręcznie").click()
    last.get_by_text("Zapisano dla:").wait_for()
    assert database.value("SELECT COUNT(*) FROM media_title_lookups WHERE source = 'manual' AND status = 'matched'") == 1 and genre

    page.get_by_label("Stan dopasowania").select_option("matched")
    operator.wait(lambda: cards.count() == 2, "nie ma dopasowanych")
    settled = page.locator(".admin-lookup", has_text="Film 44")
    assert "Dopasowano: Trafiony (1999) · zdecydował program" in settled.inner_text() and settled.get_by_role("button", name="Usuń dopasowanie").count() == 1
    assert "zdecydowało konto szef" in page.locator(".admin-lookup", has_text="ustawione ręcznie").inner_text()


def test_a_playlist_being_edited_stays_open_while_the_list_is_searched(operator: Viewer) -> None:
    page = operator.page
    for name in ("Poranna", "Wieczorna"):
        operator.bridge("collection_create", {"name": name, "media_kind": "music"})
    page.goto(f"{operator.site.url}/collections/")
    page.get_by_role("button", name="Edytuj Poranna").click()
    form = page.locator(".collection-card__edit")
    form.get_by_label("Opis").fill("Do kawy")
    page.get_by_role("searchbox", name="Szukaj kolekcji").fill("wiecz")
    assert form.get_by_label("Opis").input_value() == "Do kawy" and page.get_by_text("1 kolekcja").is_visible()
    form.get_by_role("button", name="Zapisz").click()
    page.get_by_text("Do kawy").wait_for()
    page.get_by_role("searchbox", name="Szukaj kolekcji").fill("")
    assert page.locator(".collection-card").count() == 2


def test_a_smart_list_with_a_wrong_number_out_of_sight_can_still_be_made(operator: Viewer) -> None:
    page = operator.page
    page.goto(f"{operator.site.url}/account/#collection-builder")
    form = page.locator(".collection-create")
    form.get_by_label("Nazwa").fill("Moja lista")
    form.get_by_label("Tryb").select_option("smart")
    form.get_by_label("Średnia ocena od").fill("7")
    form.get_by_role("button", name="Utwórz").click()
    page.wait_for_timeout(300)
    assert page.locator(".collection-card").count() == 0, "a wrong number in sight is still refused"
    form.get_by_label("Tryb").select_option("manual")
    form.get_by_role("button", name="Utwórz").click()
    page.get_by_role("button", name="Edytuj Moja lista").wait_for()


def test_a_theme_chosen_here_leaves_the_language_chosen_elsewhere(operator: Viewer) -> None:
    page = operator.page
    page.goto(f"{operator.site.url}/account/#settings")
    page.get_by_role("radio", name=re.compile("Estoril")).wait_for()
    operator.bridge("account_preferences", {"preferences": {"language": "en", "queue": {"rating": "none"}}})
    page.get_by_role("radio", name=re.compile("Estoril")).click()
    page.get_by_text("Zapisano — motyw należy do konta").wait_for()
    kept = json.loads(operator.site.database.value("SELECT preferences_json FROM users WHERE username = 'szef'"))
    assert (kept["language"], kept["theme"], kept["queue"]["rating"]) == ("en", "blue", "none")


def test_files_that_lie_twice_are_listed_when_somebody_asks(operator: Viewer) -> None:
    # The films of the other tests are of one content here and there.
    operator.site.database.execute("UPDATE media_items SET content_fingerprint = NULL")
    operator.site.database.execute("UPDATE media_items SET content_fingerprint = REPEAT('a', 32), size_bytes = 20971520 WHERE media_kind = 'audio' ORDER BY id LIMIT 2")
    _panel(operator, "scans")
    card = operator.page.locator("article", has=operator.page.get_by_role("heading", name="Powtórki w bibliotece"))
    card.get_by_role("button", name="Poszukaj powtórek").click()
    card.get_by_text("1 plik leży tu więcej niż raz. Do odzyskania: 20 MB.").wait_for()
    assert card.locator("li").count() == 1 and card.locator(".admin-lookup__path").count() == 2


def test_a_copy_is_started_waited_for_and_said_to_be_ready(operator: Viewer) -> None:
    page = operator.page
    answers = [(False, "idle"), (True, "idle"), (True, "running"), (True, "running"), (True, "done")]

    def service(route) -> None:
        ready, state = answers.pop(0) if len(answers) > 1 else answers[0]
        route.fulfill(json={"backup": {"ready": ready, "state": state, "reason": None}})

    page.route(re.compile("action=admin_backup"), service)
    _panel(operator, "overview")
    card = page.locator("section", has=page.get_by_role("heading", name="Stan serwera"))
    card.get_by_text("Kopie z panelu ruszą, gdy w pliku ustawień serwera będzie sekcja [backup].").wait_for()
    make = card.get_by_role("button", name="Zrób kopię teraz")
    assert make.is_disabled()
    page.reload()
    make.click()
    card.get_by_text("Kopia się robi.").wait_for()
    assert make.is_disabled()
    card.get_by_text("Kopia gotowa.").wait_for()
    assert make.is_enabled() and answers == [(True, "done")]
