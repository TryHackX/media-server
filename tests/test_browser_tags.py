"""The window with the words and the cover of a title, in a real browser: what is saved is what is on the screen.

Run by hand before a release that touches the editor or the cards (see browser_harness.py).
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from browser_harness import Viewer, ffmpeg_binary


def _picture(tmp_path: Path, colour: str, size: str = "900x700") -> str:
    file = tmp_path / f"{colour}.png"
    subprocess.run([ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s={size}",
                    "-frames:v", "1", str(file)], check=True)
    return str(file)


def _card(viewer: Viewer, title: str):
    return viewer.page.locator(".media-card", has_text=title).first


def _edit(viewer: Viewer, title: str) -> None:
    _card(viewer, title).locator(".media-card__more").click()
    viewer.page.get_by_role("menuitem", name="Edytuj metadane").click()
    viewer.page.locator(".metadata-form").wait_for()


def _save(viewer: Viewer, said: str) -> None:
    viewer.page.get_by_role("button", name="Zapisz zmiany").click()
    viewer.page.get_by_text(said, exact=True).wait_for()


def _colour(viewer: Viewer, image: str) -> str:
    """The middle of a picture that has loaded: red, green or blue."""
    viewer.wait(lambda: viewer.page.evaluate("(at) => { const image = document.querySelector(at); return !!image && image.complete && image.naturalWidth > 0; }", image),
                f"obraz {image} się nie wczytał")
    red, green, blue = viewer.page.evaluate("""(at) => {
        const canvas = document.createElement("canvas"), image = document.querySelector(at);
        canvas.width = canvas.height = 1;
        const pen = canvas.getContext("2d");
        pen.drawImage(image, image.naturalWidth / 2, image.naturalHeight / 2, 1, 1, 0, 0, 1, 1);
        return [...pen.getImageData(0, 0, 1, 1).data].slice(0, 3);
    }""", image)
    return max((red, "red"), (green, "green"), (blue, "blue"))[1]


def test_a_cover_that_was_only_chosen_is_saved_with_the_words(listener: Viewer, tmp_path: Path) -> None:
    """The window said the cover was saved, and only the words had gone out."""
    page, on_card = listener.page, '.media-card--track[data-media-id] .media-preview__image.is-active'
    page.goto(f"{listener.site.url}/music/?q=Utwór 3")
    _edit(listener, "Utwór 3")
    page.get_by_label("Artysta").fill("Ktoś nowy")
    # Saved in the very moment the file is chosen, before the picture has been read.
    page.evaluate("""document.querySelector(".cover-editor__input").addEventListener("change",
        () => document.querySelector(".metadata-form button[type=submit]").click(), { once: true })""")
    page.locator(".cover-editor__input").set_input_files(_picture(tmp_path, "red"))
    page.get_by_text("Tagi i okładka zapisane.").wait_for()
    page.get_by_role("button", name="Anuluj").last.click()
    page.locator(".dialog").wait_for(state="detached")
    # The card is drawn anew at once, and the keyboard is where it was.
    assert "Ktoś nowy" in _card(listener, "Utwór 3").inner_text() and _colour(listener, on_card) == "red"
    assert page.evaluate("document.activeElement.classList.contains('media-card__more')")

    _edit(listener, "Utwór 3")
    page.locator(".cover-editor__input").set_input_files(_picture(tmp_path, "blue"))
    _save(listener, "Okładka zapisana.")
    page.get_by_role("button", name="Anuluj").last.click()
    assert _colour(listener, on_card) == "blue"
    page.reload()
    assert _colour(listener, on_card) == "blue"


def test_a_frame_can_be_set_again_and_the_same_file_chosen_again(listener: Viewer, tmp_path: Path) -> None:
    page, stage = listener.page, listener.page.locator(".cover-editor__crop-stage")
    page.goto(f"{listener.site.url}/music/?q=Utwór 3")
    _edit(listener, "Utwór 3")
    file = _picture(tmp_path, "red")
    page.locator(".cover-editor__input").set_input_files(file)
    page.locator(".cropper-crop-box").wait_for()
    page.get_by_role("button", name="Zastosuj kadr").click()
    stage.wait_for(state="hidden")
    page.get_by_role("button", name="Edytuj kadr").click()
    page.locator(".cropper-crop-box").wait_for()
    # Of the whole picture, and not of the square cut out of it.
    assert page.evaluate("document.querySelector('.cover-editor__crop-image').naturalWidth") == 900
    stage.get_by_role("button", name="Anuluj").click()
    stage.wait_for(state="hidden")
    page.locator(".cover-editor__input").set_input_files(file)
    page.locator(".cropper-crop-box").wait_for()


def test_a_cleared_field_is_empty_and_the_tags_of_the_file_come_back(listener: Viewer) -> None:
    page = listener.page
    listener.site.database.execute("UPDATE media_items SET artist = 'Zły artysta', album = 'Płyta' WHERE title = 'Utwór 3'")
    page.goto(f"{listener.site.url}/music/?q=Utwór 3")
    _edit(listener, "Utwór 3")
    page.get_by_label("Artysta").fill("")
    _save(listener, "Tagi zapisane.")
    page.reload()
    card = _card(listener, "Utwór 3")
    card.wait_for()
    assert "Zły artysta" not in card.inner_text() and "Płyta" in card.inner_text()
    _edit(listener, "Utwór 3")
    page.get_by_role("button", name="Przywróć tagi z pliku").click()
    page.get_by_role("button", name="Przywróć", exact=True).click()
    page.get_by_text("Przywrócono tagi z pliku.").wait_for()
    assert page.get_by_label("Artysta").input_value() == "Zły artysta" and "Zły artysta" in _card(listener, "Utwór 3").inner_text()


def test_a_heart_does_not_fetch_the_cover_again(listener: Viewer) -> None:
    listener.site.database.execute("UPDATE permission_groups SET can_favorite = 1")
    page = listener.page
    page.goto(f"{listener.site.url}/music/?q=Utwór 3")
    _card(listener, "Utwór 3").locator(".media-card__preview").click()
    listener.wait(lambda: page.evaluate("document.querySelector('.audio-dock__artwork-image')?.naturalWidth > 0 || document.querySelector('.audio-dock__title')?.textContent === 'Utwór 3'"), "utwór nie gra")
    address = "document.querySelector('.audio-dock__artwork-image').src"
    before = page.evaluate(address)
    page.locator(".audio-dock__favorite").click()
    page.locator(".audio-dock__favorite.is-active").wait_for()
    assert page.evaluate(address) == before != ""


def test_a_film_takes_a_wide_cover(_songs_session, viewer: Viewer, tmp_path: Path) -> None:
    site, page = viewer.site, viewer.page
    folder = site.media / "movies" / "Okładka"
    folder.mkdir()
    try:
        subprocess.run([ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=green:s=640x360:d=3:r=10",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(folder / "Okładka.mkv")], check=True)
        site.catalogue()
        site.database.user("kinoman", group=site.database.group("kino", can_access_movies=1, can_edit_metadata=1))
        viewer.sign_in("kinoman")
        page.goto(f"{site.url}/movies/?q=Okładka")
        page.locator(".media-card--film").first.wait_for()
        page.locator(".media-card--film .media-card__more").first.click()
        page.get_by_role("menuitem", name="Edytuj metadane").click()
        page.locator(".cover-editor__input").set_input_files(_picture(tmp_path, "red", "1200x900"))
        _save(viewer, "Okładka zapisana.")
        width, height = page.evaluate("(() => { const image = document.querySelector('.cover-editor__image'); return [image.naturalWidth, image.naturalHeight]; })()")
        assert (width, height) == (960, 540)
        page.get_by_role("button", name="Usuń okładkę").click()
        _save(viewer, "Okładka usunięta.")
        page.get_by_role("button", name="Anuluj").last.click()
        assert _colour(viewer, ".media-card--film .media-preview__image.is-active") == "green"
    finally:
        shutil.rmtree(folder)
