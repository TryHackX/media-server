from __future__ import annotations

from .texts import Sentence

SCHEMA_BEHIND = "Baza nie jest zaktualizowana. Uruchom media-server migrate."


class ToldError(RuntimeError):
    """``text`` is a sentence the panel can translate; ``detail`` (a path, numbers, another program's words) stands beside it as it is."""

    def __init__(self, text: str, detail: str = "") -> None:
        english, beside = ENGLISH.get(text, getattr(text, "english", text)), f" ({detail})" if detail else ""
        super().__init__(Sentence(text + beside, english + beside))
        self.note = f"{text}\t{detail}" if detail else text


ENGLISH = {
    "Nie ma folderu tej biblioteki. Podłącz dysk i uruchom skan jeszcze raz.":
        "The folder of this library is not there. Connect the disk and run the scan again.",
    "Nieznany rodzaj źródła": "Unknown kind of source",
    "Dysk z biblioteką był przez chwilę niedostępny, więc niczego nie ukryto. Uruchom skan jeszcze raz.":
        "The library's disk was away for a moment, so nothing was hidden. Run the scan again.",
    "Zniknęła większość plików, więc niczego nie ukryto. Sprawdź, czy dysk jest podłączony. Jeśli pliki usunięto celowo, użyj polecenia scan z --allow-mass-missing.":
        "Most of the files are gone, so nothing was hidden. Check that the disk is connected. If the files were removed on purpose, use the scan command with --allow-mass-missing.",
    "Baza nie jest zaktualizowana. Uruchom media-server migrate.": "The database is not up to date. Run media-server migrate.",
    "Ścieżka tej biblioteki jest za długa": "The path of this library is too long",
    "Nie udało się zapisać tej biblioteki w bazie": "This library could not be saved in the database",
    "Porcja musi mieścić się w zakresie 10..5000": "A batch must be between 10 and 5000",
    "Baza odrzuciła zapis skanu": "The database refused to save the scan",
    "Nie udało się odczytać plików tej biblioteki": "The files of this library could not be read",
    "Folder leży poza swoją biblioteką": "The folder lies outside its library",
    "Stan skanu zmienił się w trakcie pracy": "The state of the scan changed while it was working",
    "Nie można otworzyć folderu tej biblioteki": "The folder of this library cannot be opened",
    "Skan tej biblioteki już trwa": "This library is already being scanned",
    "Skan się nie udał": "The scan failed",
    "Nieprawidłowy numer pliku w kolejce": "The queue holds an invalid file number",
    "Tego pliku nie ma już w katalogu": "This file is no longer in the catalogue",
    "Nie ustawiono programu ffprobe": "The ffprobe program is not set",
    "Liczba plików musi mieścić się w zakresie 1..100000": "The number of files must be between 1 and 100000",
    "Czas na plik musi mieścić się w zakresie 0.1..300 sekund": "The time for one file must be between 0.1 and 300 seconds",
    "Baza odrzuciła zapis danych pliku": "The database refused to save the file's data",
    "Kolejka odczytu plików zmieniła się w trakcie pracy": "The queue of files to read changed while it was being worked on",
    "Inny odczyt plików jeszcze trwa": "Another reading of files is still running",
    "Tego źródła nie ma w ustawieniach": "This source is not in the settings",
    "To źródło nie było jeszcze skanowane": "This source has not been scanned yet",
    "Liczba tytułów musi mieścić się w zakresie 1..5000": "The number of titles must be between 1 and 5000",
    "Baza odrzuciła zapis wyniku wyszukiwania": "The database refused to save the result of the search",
    "Inne wyszukiwanie gatunków jeszcze trwa": "Another search for genres is still running",
    "W pliku nie ma ani obrazu, ani dźwięku": "The file has neither a picture nor sound",
    "Nie udało się odczytać tego filmu": "This film could not be read",
    "Program ffprobe odpowiedział w nieznany sposób": "ffprobe gave an answer nobody expected",
    "Nie ma programu ffprobe": "The ffprobe program is missing",
    "Odczyt filmu trwał za długo": "Reading the film took too long",
    "Nie udało się uruchomić ffprobe": "ffprobe could not be started",
}
