"""What the bridge and the service say to people: in Polish, whole sentences, and each with its English."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAID = ("BridgeAccountStateException", "BridgeAuthorizationException", "BridgeCaptchaRequiredException", "BridgeConfirmationException", "BridgeRateLimitException",
        "BridgeRequestException", "BridgeUnavailableException", "CatalogItemNotFoundException")


def _known(*parts: str) -> set[str]:
    dictionary = "".join((ROOT / f"frontend/src/shared/i18n-en/{part}.ts").read_text(encoding="utf-8") for part in parts)
    return {json.loads(f'"{key}"') for key in re.findall(r'^  "((?:[^"\\]|\\.)*)":', dictionary, re.MULTILINE)}


def test_every_message_is_a_sentence_the_dictionary_knows() -> None:
    known = _known("app", "server", "genres")
    unknown, put_together, count = [], [], 0
    sources = {file: file.read_text(encoding="utf-8") for file in sorted((ROOT / "integrations/php").rglob("*.php"))}
    constants = dict(re.findall(r"const (\w+) = '((?:[^'\\]|\\.)*)';", "\n".join(sources.values())))
    for file, source in sources.items():
        for match in re.finditer(r"new (" + "|".join(SAID) + r")\(\s*(.)", source):
            place = f"{file.name}:{source[: match.start()].count(chr(10)) + 1}"
            words = re.match(r"\(\s*'((?:[^'\\]|\\.)*)'\s*([,)])", source[match.end(1):])
            named = re.match(r"\(\s*\w+::([A-Z_]+)\s*[,)]", source[match.end(1):])
            if named:
                count += 1
                if constants[named.group(1)] not in known:
                    unknown.append(f"{place} {constants[named.group(1)]}")
                continue
            if words is None:
                # Nothing said (the class has its own words), or a message made elsewhere: a constant, a variable.
                if match.group(2) in "'\"":
                    put_together.append(place)
                continue
            count += 1
            if words.group(1).replace("\\'", "'") not in known:
                unknown.append(f"{place} {words.group(1)}")
    assert count > 100
    assert put_together == [], "a sentence put together of pieces has no translation"
    assert unknown == []


def _sentences(module: str) -> set[str]:
    """The sentence of every error raised (told.py), and of every line put together with a tab."""
    said: set[str] = set()
    for node in ast.walk(ast.parse((ROOT / f"src/media_server/{module}.py").read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and re.search("(Error|Timeout|Unavailable)$", node.func.id):
            node = node.args[0] if node.args else node
        elif not (isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search("\t|^[A-ZŻŹĆĄŚĘŁÓŃ][^\n]*[ąćęłńóśźż][^\n]*$", node.value)):
            continue
        if isinstance(node, ast.Constant):
            said.add(node.value.partition("\t")[0])
    return said - {""}


def test_every_sentence_the_service_writes_down_has_its_english_one() -> None:
    """The panel shows them, in the reader's language."""
    said = set().union(*(_sentences(module) for module in ("catalog", "filmweb", "metadata", "metadata_worker", "paths", "probe", "title_worker", "told")))
    assert len(said) > 50
    assert sorted(said - _known("app", "server", "admin")) == []
