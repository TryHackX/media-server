"""An uploaded playlist in a real browser: left in the middle, found again, decided and written.

Run by hand before a release that touches the import (see browser_harness.py).
"""
from __future__ import annotations

import hashlib

import pytest
from browser_harness import Viewer

SUMMARY = "Dopasowane: {} · Do rozstrzygnięcia: {} · Nieodnalezione: {} · Pominięte: {}"


@pytest.fixture
def importer(listener: Viewer) -> Viewer:
    """A second album holds a file of the same name, so that name alone does not say which one is meant."""
    database = listener.site.database
    known = database.rows("SELECT * FROM media_items WHERE relative_path = 'Album/01 - Plik.flac'")[0]
    path = "Inny/01 - Plik.flac"
    database.insert("media_items", root_id=known["root_id"], relative_path=path, path_hash=hashlib.sha256(path.encode()).digest(), media_kind="audio",
                    mime_type="audio/flac", file_extension="flac", title="Inny utwór", size_bytes=1000, catalog_status="ready")
    listener.page.goto(f"{listener.site.url}/account/#data")
    return listener


def _upload(viewer: Viewer, lines: list[str]) -> None:
    viewer.page.set_input_files(".import-form__drop input", {"name": "Wieczór.m3u", "mimeType": "audio/x-mpegurl", "buffer": "\n".join(["#EXTM3U", *lines]).encode()})
    viewer.page.get_by_role("button", name="Wczytaj plik").click()


def _wait_for(viewer: Viewer, *counts: int) -> None:
    viewer.page.get_by_text(SUMMARY.format(*counts)).wait_for()


def _wait_until_none_waits(viewer: Viewer) -> None:
    viewer.wait(lambda: viewer.page.get_by_role("button", name="Wróć do importu").count() == 0, "import został na liście")


def test_an_import_left_in_the_middle_is_found_again_and_finished(importer: Viewer) -> None:
    """After a reload there was no way back to it, and ten of those closed the import for three months."""
    page, database = importer.page, importer.site.database
    _upload(importer, ["a/01 - Plik.flac", "b/01 - Plik.flac", "02 - Plik.mp3", "02 - Plik.mp3", "nie ma.mp3"])
    _wait_for(importer, 2, 2, 1, 0)
    page.reload()
    page.get_by_role("button", name="Wróć do importu").click()
    _wait_for(importer, 2, 2, 1, 0)
    _wait_until_none_waits(importer)
    page.get_by_text("Czego nie ma w bibliotece (1)").click()
    assert page.locator(".import-form__missing li").all_inner_texts() == ["nie ma.mp3"]
    page.get_by_role("button", name="To ten").first.click()
    _wait_for(importer, 3, 1, 1, 0)
    assert page.evaluate("document.activeElement.textContent") == "To ten"
    page.get_by_role("button", name="Utwórz playlistę").click()
    question = page.get_by_role("dialog", name="Zapisać bez wyboru?").or_(page.get_by_role("alertdialog", name="Zapisać bez wyboru?"))
    assert "1 pozycja czeka na Twój wybór" in question.inner_text()
    question.get_by_role("button", name="Zapisz", exact=True).click()
    page.get_by_text("Zapisano 2 pozycje. Pominięto 1 powtórkę.").wait_for()
    assert database.value("SELECT COUNT(*) FROM user_collection_items") == 2 and database.value("SELECT name FROM user_collections") == "Wieczór"


def test_an_import_is_thrown_away_from_the_list(importer: Viewer) -> None:
    page = importer.page
    _upload(importer, ["01 - Plik.flac"])
    _wait_for(importer, 0, 1, 0, 0)
    page.reload()
    page.get_by_role("button", name="Odrzuć import").click()
    page.get_by_role("alertdialog").or_(page.get_by_role("dialog")).get_by_role("button", name="Odrzuć import").click()
    page.get_by_text("Import odrzucony.").wait_for()
    _wait_until_none_waits(importer)
    assert importer.site.database.value("SELECT status FROM playlist_imports") == "discarded"


def test_the_questions_after_the_first_five_hundred_come_too(importer: Viewer) -> None:
    page = importer.page
    _upload(importer, ["01 - Plik.flac"] * 502)
    _wait_for(importer, 0, 502, 0, 0)
    skip = page.get_by_role("button", name="Pomiń tę pozycję")
    assert skip.count() == 500
    skip.evaluate_all("(buttons) => { for (const button of buttons) button.click(); }")
    _wait_for(importer, 0, 2, 0, 500)
    importer.wait(lambda: skip.count() == 2, "dalsze pytania nie przyszły")
    for left in (1, 0):
        skip.first.click()
        _wait_for(importer, 0, left, 0, 502 - left)
