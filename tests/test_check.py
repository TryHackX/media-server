"""The local gate (``scripts/check.py``): what the secret scan reads."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("check_gate", PROJECT_ROOT / "scripts" / "check.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_gate"] = module
    spec.loader.exec_module(module)
    return module


check = _load()


@pytest.mark.parametrize("name", ["vps-setup.sh.tmpl", "pl.psd1", "Install.cmd", "backup.timer", "start.ps1", "ci.yml", "bridge.php"])
@pytest.mark.parametrize("mark", ["", "\ufeff"])
def test_a_token_is_found_in_every_kind_of_text_the_project_has(
    name: str, mark: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / name
    file.write_text(mark + "token = ghp" + "_" + "a1B2" * 9 + "\n", encoding="utf-8")
    monkeypatch.setattr(check, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(check, "LOCAL_CONFIG", tmp_path / "none.toml")
    monkeypatch.setattr(check, "PRIVATE_FILES", ())
    monkeypatch.setattr(check, "_git_visible_files", lambda: [file])
    with pytest.raises(RuntimeError, match="GitHub token"):
        check.step_secrets()


def test_the_fast_gate_leaves_out_only_the_slow_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []
    monkeypatch.setattr(check, "_run", lambda command, **_kwargs: ran.append(command))
    for fast in (False, True):
        next(step for step in check.build_steps(Path("python"), fast) if step.name == "pytest").run()
    assert ran == [["python", "-m", "pytest", "-q"], ["python", "-m", "pytest", "-q", "-m", "not slow"]]
