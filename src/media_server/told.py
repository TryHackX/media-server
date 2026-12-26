from __future__ import annotations

SCHEMA_BEHIND = "Baza nie jest zaktualizowana. Uruchom media-server migrate."


class ToldError(RuntimeError):
    """``text`` is a sentence the panel can translate; ``detail`` (a path, numbers, another program's words) stands beside it as it is."""

    def __init__(self, text: str, detail: str = "") -> None:
        super().__init__(f"{text} ({detail})" if detail else text)
        self.note = f"{text}\t{detail}" if detail else text
