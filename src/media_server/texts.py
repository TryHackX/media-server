from __future__ import annotations

import os


def language() -> str:
    spoken = os.environ.get("MEDIA_SERVER_LANGUAGE", "")
    if not spoken and os.name == "nt":
        import ctypes

        spoken = "pl" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x15 else "en"
    if not spoken:
        spoken = next((os.environ[name] for name in ("LC_ALL", "LC_MESSAGES", "LANG") if os.environ.get(name)), "")
    return "pl" if spoken == "pl" or spoken.startswith("pl_") else "en"


class Sentence(str):
    english: str

    def __new__(cls, polish: str, english: str) -> Sentence:
        both = super().__new__(cls, polish)
        both.english = english
        return both


def say(polish: object, english: str = "") -> str:
    if language() == "pl":
        return str(polish)
    carried = polish.args[0] if isinstance(polish, BaseException) and polish.args else polish
    return english or getattr(carried, "english", str(polish))
