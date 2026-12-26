from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from debian_harness import find_bash
from media_tools import script

from media_server import catalog, cli, metadata_worker, probe, texts, title_worker, told
from scripts import install

ROOT = Path(__file__).resolve().parents[1]
RELEASE_SCRIPT = ROOT / "scripts" / "release-debian.sh"
POLISH = re.compile("[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ„”]")
SPEAKING = [
    *(ROOT / f"src/media_server/{name}.py" for name in (
        "accounts", "cacheprune", "cli", "config", "database", "maintenance", "moved", "observability", "roots", "security", "texts")),
    ROOT / "scripts/check.py", ROOT / "scripts/secret-backup.py",
]
KEPT_IN_POLISH = {
    "Niepoprawny token", "Token wygasł",
    "baza nie odpowiada",
    "rodzaj źródła nie jest znany — pierwszy skan wybiera go raz: media-server scan --root {} --kind music|movies|mixed --apply",
    "ponad połowa wpisów wygląda na zbędne — sprawdź katalog i źródła, a jeśli to zamierzone, powtórz z --allow-mass-delete",
    "źródło jest niedostępne albo nie ma go w konfiguracji: ",
    "ponad połowy skatalogowanych plików nie ma na dysku — najpierw skan albo sprawdzenie dysków",
    "ta sama zawartość w kilku plikach albo wpisach",
    "nowy wpis ma już własne oceny, odtworzenia albo poprawki",
}
SAME_IN_BOTH = {"TryHackX Media Server", "ROOT=RELATIVE_PATH", "php -l: {}", "  Set-ItemProperty 'HKLM:\\{}' LongPathsEnabled 1"}
LANGUAGES = [
    ({"MEDIA_SERVER_LANGUAGE": "en", "LC_ALL": "pl_PL.UTF-8"}, "en"),
    ({"MEDIA_SERVER_LANGUAGE": "pl", "LANG": "en_US.UTF-8"}, "pl"),
    ({"LANG": "pl_PL.UTF-8"}, "pl"),
    ({"LANG": "pl_PL.UTF-8", "LC_ALL": "C.UTF-8"}, "en"),
    ({"LANG": "en_US.UTF-8", "LC_MESSAGES": "pl_PL.UTF-8"}, "pl"),
    ({"LANG": "en_US.UTF-8"}, "en"),
    ({"LANG": "de_DE.UTF-8"}, "en"),
    ({}, "en"),
]


def _only(given: dict[str, str]) -> dict[str, str]:
    kept = {name: value for name, value in os.environ.items() if name not in {"MEDIA_SERVER_LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"}}
    return {**kept, **given}


@pytest.mark.parametrize(("given", "spoken"), LANGUAGES)
def test_the_language_is_the_installers_and_by_hand_that_of_the_system(monkeypatch: pytest.MonkeyPatch, given: dict[str, str], spoken: str) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(texts.os, "environ", _only(given))
        patch.setattr(texts.os, "name", "posix")
        assert texts.language() == spoken
    helped = subprocess.run([find_bash(), RELEASE_SCRIPT.as_posix(), "--help"], capture_output=True, env=_only(given), check=True)
    assert helped.stdout.decode("utf-8").split(":")[0] == {"pl": "Użycie", "en": "Usage"}[spoken]


@pytest.mark.skipif(os.name != "nt", reason="język Windows")
@pytest.mark.parametrize(("windows", "spoken"), [(0x0415, "pl"), (0x0409, "en"), (0x0407, "en")])
def test_on_windows_it_is_the_language_of_windows(monkeypatch: pytest.MonkeyPatch, windows: int, spoken: str) -> None:
    import ctypes

    monkeypatch.delenv("MEDIA_SERVER_LANGUAGE")
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    monkeypatch.setattr(ctypes.windll.kernel32, "GetUserDefaultUILanguage", lambda: windows)
    assert texts.language() == spoken


def _text(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else f"{{{ast.unparse(part.value)}}}" for part in node.values)
    return None


def _loose(node: ast.AST) -> Iterator[str]:
    if isinstance(node, (ast.BinOp, ast.IfExp)):
        for part in (node.left, node.right) if isinstance(node, ast.BinOp) else (node.body, node.orelse):
            yield from _loose(part)
    elif text := _text(node):
        yield re.sub(r"\{.*?\}", "{}", text)


def _name(call: ast.Call) -> str:
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


def _pairs(tree: ast.AST) -> Iterator[tuple[ast.Call, ast.AST, ast.AST]]:
    for call in ast.walk(tree):
        if isinstance(call, ast.Call) and len(call.args) == {"say": 2, "Sentence": 2, "problem": 3, "refuse": 3}.get(_name(call)):
            yield call, *call.args[-2:]


def _values(sentence: str) -> set[str]:
    return {re.sub(r"^say\((.*)\)$|^(?:polish|english)$|\.english$", r"\1", value) for value in re.findall(r"\{(.*?)\}", sentence)}


def _panel(*parts: str) -> dict[str, str]:
    dictionary = "".join((ROOT / f"frontend/src/shared/i18n-en/{part}.ts").read_text(encoding="utf-8") for part in parts)
    entries = re.findall(r'^  ("(?:[^"\\]|\\.)*"): ("(?:[^"\\]|\\.)*")', dictionary, re.MULTILINE)
    return {json.loads(polish): json.loads(english).replace("’", "'") for polish, english in entries}


@pytest.mark.parametrize("file", SPEAKING, ids=lambda file: file.stem)
def test_every_sentence_of_a_command_has_its_english(file: Path) -> None:
    tree, panel = ast.parse(file.read_text(encoding="utf-8")), _panel("app", "server", "admin")
    nodes = list(ast.walk(tree))
    said = {part for node in nodes if isinstance(node, ast.JoinedStr) for part in node.values}
    for call, first, second in _pairs(tree):
        said.update(part for argument in call.args for part in ast.walk(argument))
        polish, english = _text(first), _text(second)
        if polish is None or english is None:
            continue
        assert english != polish and not POLISH.search(english), (call.lineno, english)
        assert _values(polish) == _values(english), (call.lineno, english)
        assert panel.get(polish, english) == english, (call.lineno, english)
    assert {text for node in nodes if node not in said for text in _loose(node) if POLISH.search(text)} - KEPT_IN_POLISH == set()
    calls = [node for node in nodes if isinstance(node, ast.Call)]
    shown = [keyword.value for call in calls for keyword in call.keywords if keyword.arg in {"help", "description", "metavar"}]
    shown += [argument for call in calls if _name(call) in {"print", "getpass", "error"} for argument in call.args]
    shown += [argument for node in nodes if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) for argument in node.exc.args]
    assert {text for node in shown for text in _loose(node) if re.search("[A-Za-z]{3}", text)} - KEPT_IN_POLISH - SAME_IN_BOTH == set()


def test_what_is_kept_for_the_panel_is_said_in_the_terminal_with_the_words_of_the_panel() -> None:
    raised = set()
    for module in (catalog, metadata_worker, probe, title_worker):
        for node in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and issubclass(getattr(module, _name(node.exc), Exception), told.ToldError):
                raised.add(_text(node.exc.args[0]) or getattr(module, ast.unparse(node.exc.args[0])))
    assert raised == set(told.ENGLISH) and len(raised) > 30
    panel = _panel("app", "server", "admin")
    assert {polish: panel.get(polish) for polish in told.ENGLISH} == told.ENGLISH


def test_an_error_of_a_scan_keeps_its_polish_for_the_panel_and_speaks_the_language_of_the_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    error = catalog.CatalogBusyError("Skan tej biblioteki już trwa", "music")
    assert (error.note, str(error), texts.say(error)) == ("Skan tej biblioteki już trwa\tmusic", *["Skan tej biblioteki już trwa (music)"] * 2)
    monkeypatch.setenv("MEDIA_SERVER_LANGUAGE", "en")
    assert (error.note, str(error)) == ("Skan tej biblioteki już trwa\tmusic", "Skan tej biblioteki już trwa (music)")
    assert texts.say(error) == "This library is already being scanned (music)"
    assert texts.say(OSError(28, "No space left on device")) == "[Errno 28] No space left on device"


def _helps(parser: argparse.ArgumentParser, name: str = "") -> Iterator[tuple[str, str]]:
    yield f"{name} description", parser.description or ""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for choice in action._choices_actions:
                yield f"{name} {choice.dest}", choice.help or ""
            for command, sub in action.choices.items():
                yield from _helps(sub, f"{name} {command}")
        elif not isinstance(action, argparse._HelpAction):
            yield f"{name} {action.dest}", action.help or ""


@pytest.mark.parametrize("program", [cli, install, script("secret-backup.py")], ids=["media-server", "install.py", "secret-backup.py"])
def test_the_help_is_wholly_in_one_language(monkeypatch: pytest.MonkeyPatch, program: ModuleType) -> None:
    polish = dict(_helps(program._parser()))
    monkeypatch.setenv("MEDIA_SERVER_LANGUAGE", "en")
    english = dict(_helps(program._parser()))
    assert list(polish) == list(english) and len(english) > 10
    same = {name for name, text in english.items() if text and text == polish[name]}
    assert same <= {" description", " account-create password", " account-password password"}
    assert [text for text in english.values() if POLISH.search(text)] == []


def _settings(folder: Path) -> str:
    given = argparse.Namespace(
        port=8765, db_host="127.0.0.1", db_port=1, db_name="media_server", db_user="media_server", ffmpeg_path="nie-ma-ffmpeg",
        base_url="https://media.example.org/gdzies/", proxy_trusted="203.0.113.10", no_title_lookup=True)
    return install._build_config(given, {"music": folder}, "haslo-do-bazy", folder / "miniatury", folder / "napisy")


@pytest.fixture
def settings(tmp_path: Path) -> Path:
    file = tmp_path / "config.local.toml"
    file.write_text(_settings(tmp_path), encoding="utf-8")
    return file


def _said(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], program: ModuleType, arguments: list[str]) -> tuple[int, str, str]:
    answers = []
    for language in ("pl", "en"):
        monkeypatch.setenv("MEDIA_SERVER_LANGUAGE", language)
        code = program.main(arguments)
        answers.append((code, *capsys.readouterr()))
    (code, polish_out, polish), (again, out, english) = answers
    assert code == again and polish != english and len(polish.splitlines()) == len(english.splitlines())
    assert not POLISH.search(english), english
    assert program is not cli or out == polish_out, "raport JSON jest ten sam w każdym języku"
    return code, out, english


def test_the_check_reports_the_same_and_explains_it_in_english(
    settings: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    page = tmp_path / "strona" / "public" / "assets" / "build"
    page.mkdir(parents=True)
    (page / "index.html").write_text('<meta name="media-app-base" content="/">', encoding="utf-8")
    monkeypatch.setattr(cli, "PROJECT_ROOT", tmp_path / "strona")
    monkeypatch.setattr(cli, "_long_paths_allowed", lambda: False)
    monkeypatch.setattr(cli, "ffmpeg_report", lambda _config: {"ffmpeg": None, "ffprobe": None})
    settings.write_text(settings.read_text(encoding="utf-8").replace("[transfer]\n", "[transfer]\nmax_archive_entries = 5\n")
                        + '[session]\nname = "moja sesja"\n[mail]\nsecurity = "szyfrowane"\nport = "x"\n', encoding="utf-8")
    code, out, said = _said(monkeypatch, capsys, cli, ["--config", str(settings), "check"])
    assert code == 2 and len(json.loads(out)["bridge_warnings"]) == 2
    assert "Error: session.name may have only letters and digits and begins with a letter (line " in said
    assert said.count("Note: ") == 7


@pytest.mark.parametrize("wrong", [
    '[server]\nport = "x"', "[server]\nport = 0", '[server]\nhost = "0.0.0.0"', '[server]\nallow_remote_bind = "x"', "[server]\nhost = []", 'server = "x"', "x =",
    '[transfer]\nqueue_timeout_seconds = "x"', "[transfer]\nqueue_timeout_seconds = 0", '[database]\nname = "a b"', '[database]\nuser = ""', "[database]\npassword = []",
    '[stereo]\nvideo_encoder = "x"', "[thumbnails]\ncache_path = []", '[security]\ntransfer_key = "GENERATE_WITH_INSTALLER"', '[security]\ntransfer_key = "x"',
    '[security]\ntransfer_key = "eA"', '[roots.music]\npath = "x"', '[roots.Muzyka]\npath = "x"', "",
])
def test_a_mistake_in_the_settings_is_named_in_english(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], wrong: str
) -> None:
    file = tmp_path / "config.local.toml"
    key = "" if "[security]" in wrong else f'[security]\ntransfer_key = "{"A" * 43}"\n'
    file.write_text(f"{wrong}\n{key}", encoding="utf-8")
    code, _out, said = _said(monkeypatch, capsys, cli, ["--config", str(file), "check"])
    assert code == 1 and said.startswith("Error: ")
    monkeypatch.setenv("MEDIA_SERVER_LANGUAGE", "en")
    assert install.main(["--check-config", "--config", str(file)]) == 1
    assert said.removeprefix("Error: ") in capsys.readouterr().err


@pytest.mark.parametrize("arguments", [
    ["maintenance", "--only", "sprzatanie"], ["maintenance", "--titles-limit", "9999"], ["scan", "--root", "filmy", "--kind", "movies"],
    ["roots", "sync", "--kind", "music"], ["roots", "sync", "--kind", "filmy=movies"], ["roots", "sync", "--kind", "music=x"],
    ["metadata-worker", "--limit", "0"], ["cache-prune", "--only", "x"], ["cache-prune", "--grace-days", "-1"], ["migrate", "--password-stdin"],
    ["migrate", "--as-user", "root"], ["migrate", "--dir", "nie-ma"], ["account-create", "--username", "x"], ["account-create", "--username", "jan", "--email", "x"],
    ["account-password", "--username", "jan", "--php", "nie-ma-php"], ["token", "file", "music", "a.mp3", "--purpose", "play"],
    ["token", "file", "music", "a.mp3", "--ttl", "0"], ["token", "file", "music", "a.mp3", "--max-streams", "1"], ["token", "archive", "--item", "x"],
], ids=" ".join)
def test_a_refusal_of_a_command_is_in_english(
    settings: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    code, _out, said = _said(monkeypatch, capsys, cli, ["--config", str(settings), *arguments])
    assert code == 1 and said.startswith("Error: ")


def test_a_refused_copy_says_why_in_english(settings: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    backup = script("secret-backup.py")
    monkeypatch.setattr(backup, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(backup, "server_version", lambda _config: "")
    (tmp_path / "haslo.txt").write_text("krotkie\n", encoding="utf-8")
    (tmp_path / "zla.thxbak").write_bytes(b"PK")
    lock = ["--passphrase-file", str(tmp_path / "haslo.txt")]
    for arguments in (
        ["encrypt", "--config", "nie-ma.toml"], ["encrypt", "--config", str(settings), "--mysqldump", "nie-ma"], ["database", "--config", str(settings), "--mysqldump", str(settings), "--keep", "0"],
        ["encrypt", "--config", str(settings), "--no-database", "--include", "nie-ma"], ["encrypt", "--config", str(settings), "--no-database", *lock],
        ["encrypt", "--config", str(settings), "--no-database", "--passphrase-file", "nie-ma"], ["list", str(tmp_path / "zla.thxbak"), *lock],
    ):
        code, _out, said = _said(monkeypatch, capsys, backup, arguments)
        assert code == 1 and said.startswith("Error: "), arguments


def test_the_settings_file_is_explained_in_the_language_of_the_installation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    polish = _settings(tmp_path)
    monkeypatch.setenv("MEDIA_SERVER_LANGUAGE", "en")
    english = _settings(tmp_path)
    comments = [[line for line in text.splitlines() if line.startswith("#")] for text in (polish, english)]
    assert len(comments[0]) == len(comments[1]) == 9 and not set(comments[0]) & set(comments[1])
    assert not POLISH.search(english)
