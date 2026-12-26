"""Playlists in a real browser: taking a track off, putting it back, moving it, sharing."""
from __future__ import annotations

import hashlib
import subprocess

import pytest
from browser_harness import Viewer

CARDS = "Array.from(document.querySelectorAll('.media-card--track .media-card__title'), (title) => title.textContent)"


def _shown(viewer: Viewer) -> list[str]:
    return viewer.page.evaluate(CARDS)


def _menu(viewer: Viewer, title: str, entry: str) -> None:
    viewer.page.locator(".media-card", has_text=title).first.locator(".media-card__more").click()
    viewer.page.get_by_role("menuitem", name=entry).click()


def _list(viewer: Viewer, name: str, tracks: list[int], **more: object) -> int:
    answer = viewer.bridge("collection_create", {"name": name, "media_kind": "music", **more})
    assert answer["status"] == 201, answer
    made = answer["body"]["id"]
    for track in tracks:
        assert viewer.bridge("collection_item", {"collection_id": made, "media_item_id": track, "included": True})["status"] == 200
    return made


def _tracks(viewer: Viewer, *numbers: int) -> list[int]:
    return [viewer.site.database.value("SELECT id FROM media_items WHERE title = %s", (f"Utwór {number}",)) for number in numbers]


def _open(viewer: Viewer, playlist: int, count: int) -> None:
    viewer.page.goto(f"{viewer.site.url}/music/?collection={playlist}")
    viewer.wait(lambda: len(_shown(viewer)) == count, "lista się nie otworzyła")


def test_a_track_is_taken_off_a_list_and_put_back(listener: Viewer) -> None:
    playlist = _list(listener, "Wieczór", _tracks(listener, 3, 1, 2))
    _open(listener, playlist, 3)
    assert _shown(listener) == ["Utwór 3", "Utwór 1", "Utwór 2"]
    _menu(listener, "Utwór 1", "Usuń z playlisty")
    listener.wait(lambda: _shown(listener) == ["Utwór 3", "Utwór 2"], "utwór został na liście")
    assert "2 pozycje" in listener.page.locator(".library-toolbar__summary").inner_text()
    listener.page.get_by_role("button", name="Cofnij").click()
    listener.wait(lambda: _shown(listener) == ["Utwór 3", "Utwór 2", "Utwór 1"], "cofnięcie nic nie dało")
    listener.page.reload()
    listener.wait(lambda: _shown(listener) == ["Utwór 3", "Utwór 2", "Utwór 1"], "po odświeżeniu jest inaczej")


def test_the_arrows_do_what_the_page_shows(listener: Viewer) -> None:
    tracks = _tracks(listener, 1, 2, 3)
    playlist = _list(listener, "Układana", tracks)
    listener.site.database.execute("UPDATE media_items SET deleted_at = NOW() WHERE id = %s", (tracks[1],))
    _open(listener, playlist, 2)
    card = listener.page.locator(".media-card--track")
    assert card.first.locator(".media-reorder__up").is_disabled() and card.last.locator(".media-reorder__down").is_disabled()
    card.last.locator(".media-reorder__up").click()
    listener.wait(lambda: _shown(listener) == ["Utwór 3", "Utwór 1"], "strzałka nic nie zrobiła")
    assert card.first.locator(".media-reorder__up").is_disabled() and card.first.locator(".media-reorder__down").is_enabled()
    listener.page.reload()
    listener.wait(lambda: _shown(listener) == ["Utwór 3", "Utwór 1"], "serwer zapisał inną kolejność")


def test_a_smart_list_leaves_the_order_of_the_others_alone(listener: Viewer) -> None:
    """After a look at one, every list made by hand opened from A to Z and without its arrows."""
    by_hand = _list(listener, "Ręczna", _tracks(listener, 3, 1, 2))
    smart = _list(listener, "Z reguł", [], rules={"query": "Plik"})
    page = listener.page
    for playlist, count, first, sort in ((by_hand, 3, "Utwór 3", "position"), (smart, 8, "Utwór 1", "title_asc"), (by_hand, 3, "Utwór 3", "position")):
        page.goto(f"{listener.site.url}/music/")
        page.locator(f".media-card[data-collection-id='{playlist}'] .media-card__open").click()
        listener.wait(lambda: len(_shown(listener)) == count, "lista się nie otworzyła")
        assert _shown(listener)[0] == first and page.get_by_label("Sortowanie playlisty").input_value() == sort


@pytest.fixture
def long_list(listener: Viewer) -> int:
    """Two hundred and thirty tracks, all but eight known to the catalogue only."""
    database = listener.site.database
    known = database.rows("SELECT * FROM media_items WHERE title = 'Utwór 1'")[0]
    playlist = _list(listener, "Długa", [])
    for number in range(230):
        path = f"Album/lista {number:03}.mp3"
        item = database.insert("media_items", root_id=known["root_id"], relative_path=path, path_hash=hashlib.sha256(path.encode()).digest(),
                               directory_hash=known["directory_hash"], media_kind="audio", mime_type="audio/mpeg", file_extension="mp3",
                               title=f"Pozycja {number:03}", duration_ms=1000, size_bytes=1000, catalog_status="ready")
        database.insert("user_collection_items", collection_id=playlist, media_item_id=item, position=number + 1)
    return playlist


def test_nothing_is_lost_from_a_long_list_after_one_is_taken_off(listener: Viewer, long_list: int) -> None:
    """Counted in pages, the next part began one place too far on."""
    _open(listener, long_list, 100)
    _menu(listener, "Pozycja 003", "Usuń z playlisty")
    listener.wait(lambda: "Pozycja 003" not in _shown(listener), "pozycja została")
    # The last of those that are here goes below one that has not come yet.
    listener.page.locator(".media-card", has_text="Pozycja 099").locator(".media-reorder__down").click()

    def there() -> bool:
        listener.page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        return len(_shown(listener)) == 229

    listener.wait(there, "nie doszły wszystkie")
    order = _shown(listener)
    expected = [f"Pozycja {number:03}" for number in range(230) if number != 3]
    at = expected.index("Pozycja 099")
    expected[at], expected[at + 1] = expected[at + 1], expected[at]
    assert order == expected


def test_lists_of_the_house_stand_after_ones_own(listener: Viewer) -> None:
    database = listener.site.database
    _list(listener, "Zimowa moja", _tracks(listener, 1))
    other = database.user("domownik")
    for number in range(8):
        database.insert("user_collections", user_id=other, name=f"Lista domownika {number}", media_kind="music", is_shared=int(number != 7))
    database.execute("UPDATE permission_groups SET can_browse_collections = 1 WHERE slug = 'sluchacze'")
    page = listener.page
    page.goto(f"{listener.site.url}/music/")
    page.wait_for_selector(".media-card[data-collection-id]")
    names = page.locator(".media-card[data-collection-id] .media-card__title").all_inner_texts()
    assert names == ["Zimowa moja", *(f"Lista domownika {number}" for number in range(6))]
    assert "domownik" in page.locator(".media-card", has_text="Lista domownika 0").inner_text()
    assert "jeszcze 1" in page.locator(".media-card", has_text="Playlisty domowników").inner_text()
    page.goto(f"{listener.site.url}/music/?directory={database.directory_id('Album', 'music')}")
    page.wait_for_selector(".media-card--track")
    _menu(listener, "Utwór 2", "Dodaj do kolekcji")
    listener.wait(lambda: page.locator(".collection-picker option").all_inner_texts() == ["Zimowa moja"], "do wyboru są nie tylko własne listy")


def test_a_refused_clipboard_still_shows_the_address_of_a_list_now_public(listener: Viewer) -> None:
    database = listener.site.database
    playlist = _list(listener, "Dla Oli", _tracks(listener, 1), rules=None)
    smart = _list(listener, "Moje serca", [], rules={"favorite": "yes"})
    database.execute("UPDATE permission_groups SET can_share = 1, can_browse_collections = 1 WHERE slug = 'sluchacze'")
    page = listener.page
    page.add_init_script("navigator.clipboard.writeText = () => Promise.reject(new DOMException('no', 'NotAllowedError'));")
    page.goto(f"{listener.site.url}/collections/")
    page.get_by_role("button", name="Udostępnij Dla Oli").click()
    dialog = page.get_by_role("dialog", name="Skopiuj link")
    dialog.wait_for()
    assert "już udostępniona" in dialog.inner_text() and dialog.get_by_label("Adres").input_value() == f"{listener.site.url}/music/?collection={playlist}"
    dialog.get_by_role("button", name="Gotowe").click()
    assert database.value("SELECT is_shared FROM user_collections WHERE id = %s", (playlist,)) == 1
    # Rules about its author are told to others only after a word about it.
    for answer, shared in (("Anuluj", 0), ("Udostępnij", 1)):
        page.get_by_role("button", name="Udostępnij Moje serca").click()
        question = page.get_by_role("alertdialog").or_(page.get_by_role("dialog", name="Udostępnić listę?")).first
        assert "co lubisz" in question.inner_text()
        question.get_by_role("button", name=answer, exact=True).click()
        listener.wait(lambda: database.value("SELECT is_shared FROM user_collections WHERE id = %s", (smart,)) == shared, answer)
    # A group that lost both rights still lets one hide a list and throw it away.
    database.execute("UPDATE permission_groups SET can_share = 0, can_create_collections = 0 WHERE slug = 'sluchacze'")
    page.reload()
    page.get_by_role("button", name="Przestań udostępniać Dla Oli").click()
    listener.wait(lambda: database.value("SELECT is_shared FROM user_collections WHERE id = %s", (playlist,)) == 0, "lista dalej jest publiczna")
    page.get_by_role("button", name="Usuń kolekcję Dla Oli").click()
    page.get_by_role("button", name="Usuń", exact=True).click()
    listener.wait(lambda: database.value("SELECT COUNT(*) FROM user_collections WHERE id = %s", (playlist,)) == 0, "lista dalej jest")


def test_a_cover_is_what_stood_in_the_frame_and_the_frame_stays_on_the_picture(listener: Viewer) -> None:
    playlist = _list(listener, "Z okładką", _tracks(listener, 1))
    _open(listener, playlist, 1)
    page = listener.page
    page.get_by_role("button", name="Okładka").click()
    # Red on the left, blue on the right, twice as wide as the frame can be.
    picture = subprocess.run([listener.site.ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", "color=red:s=300x300", "-f", "lavfi", "-i", "color=blue:s=300x300",
                              "-filter_complex", "hstack", "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"], check=True, capture_output=True).stdout
    page.locator(".cover-editor__input").set_input_files({"name": "dwa.png", "mimeType": "image/png", "buffer": picture})
    page.get_by_text("Ustaw kadr i kliknij").wait_for()
    page.get_by_role("button", name="Zastosuj kadr").scroll_into_view_if_needed()
    page.wait_for_timeout(500)
    stage = page.locator(".cover-editor__crop-canvas").bounding_box()
    middle = (stage["x"] + stage["width"] / 2, stage["y"] + stage["height"] / 2)
    page.mouse.move(*middle)
    page.mouse.down()
    page.mouse.move(middle[0] + stage["width"], middle[1] + 5, steps=12)
    page.mouse.up()
    page.get_by_role("button", name="Zastosuj kadr").click()
    page.get_by_role("button", name="Zapisz okładkę").click()
    page.locator(".cover-editor").wait_for(state="detached")
    corners = page.evaluate("""async (address) => {
      const picture = await createImageBitmap(await (await fetch(address)).blob());
      const canvas = new OffscreenCanvas(picture.width, picture.height);
      const context = canvas.getContext("2d");
      context.drawImage(picture, 0, 0);
      const last = picture.width - 3;
      return [picture.width, picture.height, ...[[2, 2], [last, 2], [2, last], [last, last]].map(([x, y]) => [...context.getImageData(x, y, 1, 1).data])];
    }""", f"/media-next-api?action=collection_preview&collection_id={playlist}")
    assert corners[:2] == [500, 500]
    assert all(blue > 200 and red < 60 for red, _green, blue, _alpha in corners[2:]), corners


def test_the_rules_of_a_smart_list_are_changed_with_the_number_they_find_in_sight(listener: Viewer) -> None:
    made = listener.bridge("collection_create", {"name": "Album", "media_kind": "music", "rules": {"query": "Plik"}})["body"]["id"]
    page = listener.page
    page.goto(f"{listener.site.url}/account/#collections")
    card = page.locator(".collection-card", has_text="Album")
    card.get_by_text("Inteligentna · 8 pozycji").wait_for()
    card.get_by_role("button", name="Reguły listy Album").click()
    dialog = page.get_by_role("dialog", name="Reguły listy")
    dialog.get_by_text("Pasuje 8 pozycji.").wait_for()
    dialog.get_by_label("Wyszukiwanie").fill("Plik 2")
    # One by its title, the other by the number of its file.
    dialog.get_by_text("Pasują 2 pozycje.").wait_for()
    # Escape throws nothing away without a question.
    page.keyboard.press("Escape")
    page.get_by_role("alertdialog").get_by_role("button", name="Anuluj").click()
    dialog.get_by_label("Liczba ocen od").fill("4")
    dialog.get_by_label("Liczba ocen do").fill("3")
    dialog.get_by_role("button", name="Zapisz").click()
    dialog.get_by_text("Minimalna wartość nie może przekraczać maksymalnej.").wait_for()
    dialog.get_by_label("Liczba ocen od").fill("0")
    dialog.get_by_label("Liczba ocen do").fill("0")
    dialog.get_by_role("button", name="Zapisz").click()
    card.get_by_text("Inteligentna · 2 pozycje").wait_for()
    assert dialog.count() == 0 and page.evaluate("document.activeElement.getAttribute('aria-label')") == "Reguły listy Album"
    assert listener.site.database.value("SELECT JSON_UNQUOTE(JSON_EXTRACT(rules_json, '$.query')) FROM user_collections WHERE id = %s", (made,)) == "Plik 2"
