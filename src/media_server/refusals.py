"""The page a person sees in place of a file they asked to save."""
from __future__ import annotations

_SENTENCES = {
    403: ("Ten adres pobierania już wygasł. Wróć na poprzednią kartę i pobierz jeszcze raz.",
          "This download address has run out. Go back to the previous tab and download again."),
    404: ("Tych plików nie ma już na dysku serwera.", "These files are no longer on the server's disk."),
    429: ("Masz już tyle pobrań naraz, na ile pozwala Twoja grupa. Spróbuj, gdy któreś się skończy.",
          "You already have as many downloads at once as your group allows. Try again when one of them ends."),
    503: ("Serwer jest teraz zajęty. Spróbuj ponownie za chwilę.", "The server is busy. Try again in a moment."),
}
_OTHER = ("Nie udało się pobrać plików.", "The files could not be downloaded.")


def refusal_page(status: int, languages: str) -> str:
    polish, english = _SENTENCES.get(status, _OTHER)
    language, sentence = ("pl", polish) if languages.lower().startswith("pl") else ("en", english)
    return (f'<!doctype html><html lang="{language}"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f'<meta name="color-scheme" content="dark light"><title>TryHackX Media</title><p>{sentence}</p></html>')
