"""Changes in the private configuration that leave everything else as it was."""
from __future__ import annotations

import datetime
import json
import tomllib
from pathlib import Path

import pytest
from setup_harness import HAND_EDITED_TAIL, PROJECT_ROOT, _generated_config

from installer.setup_helper import cli as helper_cli
from installer.setup_helper import tomledit
from media_server.config import load_config

# -- the private configuration ---------------------------------------------------------------


def test_asking_filmweb_is_switched_off_and_on_again_in_the_configuration(tmp_path: Path) -> None:
    before = _generated_config(tmp_path)
    assert "[titles]" not in before and _generated_config(tmp_path, no_title_lookup=True).count("[titles]\nenabled = false\n") == 1
    path = tmp_path / "config.local.toml"
    path.write_text(before, encoding="utf-8")
    roots = [{"id": key, "path": str(value["path"])} for key, value in tomllib.loads(before)["roots"].items()]
    request = {"config": str(path), "roots": roots, "project_root": str(PROJECT_ROOT)}
    assert helper_cli.run("config-roots", {**request, "title_lookup": "0"})["changes"] == ["[titles] enabled = false"]
    assert load_config(path).titles_enabled is False
    assert helper_cli.run("config-roots", request)["changes"] == [], "bez pytania nic się nie zmienia"
    helper_cli.run("config-roots", {**request, "title_lookup": "1"})
    assert load_config(path).titles_enabled is True


def test_public_values_are_added_without_touching_anything_else(tmp_path: Path) -> None:
    before = _generated_config(tmp_path)
    after = tomledit.set_values(before, "app", {"base_url": "https://media.example.org/"})
    after = tomledit.set_values(after, "proxy", {"trusted": "203.0.113.10"})

    old, new = tomllib.loads(before), tomllib.loads(after)
    assert new["app"] == {"base_url": "https://media.example.org/"}
    assert new["proxy"] == {"trusted": "203.0.113.10"}
    assert {k: v for k, v in new.items() if k not in {"app", "proxy"}} == old
    # New tables go in front of the media roots, which close the file as the generator wrote them.
    assert after.index("[app]") < after.index("[roots.") and after.index("[proxy]") < after.index("[roots.")
    # Every line of the original is still there, in order.
    remaining = iter(after.splitlines())
    assert all(any(line == candidate for candidate in remaining) for line in before.splitlines() if line.strip())


def test_a_value_is_replaced_in_place_and_a_removed_table_takes_its_comment_along(tmp_path: Path) -> None:
    text = _generated_config(tmp_path, base_url="https://old.example.org/", proxy_trusted="203.0.113.10")
    assert "# Adresy proxy" in text

    changed = tomledit.set_values(text, "app", {"base_url": "https://new.example.org/"})
    assert changed.count("[app]") == 1 and 'base_url = "https://new.example.org/"' in changed
    assert "old.example.org" not in changed

    gone = tomledit.set_values(changed, "proxy", {"trusted": None})
    assert "[proxy]" not in gone and "# Adresy proxy" not in gone
    assert "proxy" not in tomllib.loads(gone)
    assert "\n\n\n" not in gone
    # Removing what is not there is not an error and changes nothing.
    assert tomledit.set_values(gone, "proxy", {"trusted": None}) == gone


def test_the_http_exception_is_one_key_and_keeps_the_owners_session_name(tmp_path: Path) -> None:
    text = _generated_config(tmp_path) + HAND_EDITED_TAIL
    relaxed = tomledit.set_values(text, "session", {"require_https": False})
    assert tomllib.loads(relaxed)["session"] == {"name": "MOJASESJA", "require_https": False}
    restored = tomledit.set_values(relaxed, "session", {"require_https": None})
    assert tomllib.loads(restored)["session"] == {"name": "MOJASESJA"}
    assert "# nie ruszać" in restored and "# Poczta — dopisane ręcznie" in restored


def test_media_folders_are_replaced_and_hand_written_sections_survive(tmp_path: Path) -> None:
    before = _generated_config(tmp_path) + HAND_EDITED_TAIL
    after = tomledit.replace_roots(before, [("muzyka", r"E:\Muzyka"), ("filmy_video", r"E:\Filmy Video")])

    old, new = tomllib.loads(before), tomllib.loads(after)
    assert new["roots"] == {"muzyka": {"path": r"E:\Muzyka"}, "filmy_video": {"path": r"E:\Filmy Video"}}
    assert {k: v for k, v in new.items() if k != "roots"} == {k: v for k, v in old.items() if k != "roots"}
    assert "# Poczta — dopisane ręcznie przez właściciela." in after
    assert "[roots.music]" not in after and "[roots.films]" not in after
    # The server's own loader agrees (its roots must exist, so use real folders).
    real = tomledit.replace_roots(before, [("muzyka", str(tmp_path / "music"))])
    target = tmp_path / "config.local.toml"
    target.write_text(real, encoding="utf-8")
    assert list(load_config(target).roots) == ["muzyka"]


@pytest.mark.parametrize(
    ("roots", "message"),
    [
        ([], "co najmniej jedno"),
        ([("Music", "E:\\M")], "identyfikator"),
        ([("music", "E:\\M"), ("music", "E:\\N")], "dwa razy"),
        ([("music", "Muzyka")], "bezwzględna"),
    ],
)
def test_impossible_folder_lists_are_refused(tmp_path: Path, roots: list[tuple[str, str]], message: str) -> None:
    with pytest.raises(tomledit.TomlEditError, match=message):
        tomledit.replace_roots(_generated_config(tmp_path), roots)


def test_an_edit_that_would_change_something_else_is_refused(tmp_path: Path) -> None:
    # A root written as a dotted key outside any [roots.*] table cannot be removed line by line.
    odd = 'roots.old.path = "E:/Stare"\n' + _generated_config(tmp_path)
    with pytest.raises(tomledit.TomlEditError):
        tomledit.replace_roots(odd, [("music", "E:\\Muzyka")])
    with pytest.raises(tomledit.TomlEditError, match="wieloliniowe"):
        tomledit.set_values('[mail]\nnote = """a\nb"""\n', "app", {"base_url": "/"})
    with pytest.raises(tomledit.TomlEditError, match="nie jest poprawnym TOML"):
        tomledit.set_values("[app\n", "app", {"base_url": "/"})


def test_the_file_is_backed_up_privately_and_rewritten_in_place(tmp_path: Path) -> None:
    config = tmp_path / "config.local.toml"
    original = _generated_config(tmp_path).replace("\n", "\r\n")
    config.write_bytes(original.encode("utf-8"))
    private: list[Path] = []

    def write_private(path: Path, text: str) -> None:
        private.append(path)
        path.write_text(text, encoding="utf-8", newline="")

    preview = tomledit.apply_edit(
        config, lambda text: tomledit.set_values(text, "app", {"base_url": "https://media.example.org/"}),
        write_private=write_private, dry_run=True,
    )
    assert preview["changed"] is True and preview["backup"] is None
    assert preview["changes"] == ['[app] base_url = "https://media.example.org/"']
    assert config.read_bytes() == original.encode("utf-8") and private == []

    report = tomledit.apply_edit(
        config, lambda text: tomledit.set_values(text, "app", {"base_url": "https://media.example.org/"}),
        write_private=write_private, now=datetime.datetime(2026, 11, 12, 10, 30, 0),
    )
    backup = tmp_path / "config.backup-20261112-103000.local.toml"
    assert report["backup"] == str(backup) and private == [backup]
    assert backup.read_bytes() == original.encode("utf-8")
    written = config.read_bytes()
    # The file keeps its line endings, and nothing in the report is a secret.
    assert b"\r\n" in written and b"\n" not in written.replace(b"\r\n", b"")
    assert "database-secret-value" not in json.dumps(report)

    again = tomledit.apply_edit(
        config, lambda text: tomledit.set_values(text, "app", {"base_url": "https://media.example.org/"}),
        write_private=write_private,
    )
    assert again["changed"] is False and again["backup"] is None and private == [backup]

    # The same folders, their tables merely moved: no copy and no rewrite.
    before_noop = config.read_bytes()
    same = tomledit.apply_edit(config, lambda text: text + "\r\n# moved\r\n", write_private=write_private)
    assert same["changed"] is False and same["changes"] == [] and same["backup"] is None
    assert config.read_bytes() == before_noop and private == [backup]


def test_what_the_wizard_may_show_contains_no_secret(tmp_path: Path) -> None:
    shown = tomledit.summary(_generated_config(tmp_path, base_url="https://media.example.org/") + HAND_EDITED_TAIL)
    dumped = json.dumps(shown)
    assert "database-secret-value" not in dumped and "mail-secret-value" not in dumped
    assert "transfer_key" not in dumped and "password" not in dumped
    assert shown["database"] == {"host": "127.0.0.1", "port": 3306, "name": "media_server", "user": "media_server"}
    assert shown["base_url"] == "https://media.example.org/" and shown["mail_configured"] is True
    assert [root["id"] for root in shown["roots"]] == ["films", "music"]
