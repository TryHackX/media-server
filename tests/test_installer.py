from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import install


def test_by_hand_the_installer_speaks_the_language_of_the_system(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEDIA_SERVER_LANGUAGE", "en")
    assert install._say("Zastosuj migracje po instalacji") == "Apply the migrations after the installation"
    monkeypatch.delenv("MEDIA_SERVER_LANGUAGE")
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(name, raising=False)
    if os.name == "nt":
        import ctypes

        for windows, language in ((0x0415, "pl"), (0x0409, "en"), (0x0407, "en")):
            monkeypatch.setattr(ctypes.windll.kernel32, "GetUserDefaultUILanguage", lambda answer=windows: answer)
            assert install._language() == language
        return
    for name, value, language in (("LANG", "C.UTF-8", "en"), ("LANG", "pl_PL.UTF-8", "pl"), ("LC_ALL", "en_GB.UTF-8", "en")):
        monkeypatch.setenv(name, value)
        assert install._language() == language


def test_frontend_build_uses_lockfile_and_npm_ci(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "package-lock.json").write_text("{}", encoding="utf-8")
    calls: list[tuple[list[str], Path]] = []

    monkeypatch.setattr(install, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(install.shutil, "which", lambda name: "C:/node/npm.cmd" if name == "npm.cmd" else None)

    environments = []

    def record(
        command: list[str], *, cwd: Path, check: bool, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        assert check is True
        calls.append((command, cwd))
        environments.append(env or {})
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(install.subprocess, "run", record)
    monkeypatch.delenv("MEDIA_BUILD_STRICT", raising=False)
    install._build_frontend()

    assert calls == [
        (["C:/node/npm.cmd", "ci", "--no-audit", "--no-fund"], frontend),
        (["C:/node/npm.cmd", "run", "build"], frontend),
    ]
    assert environments[1]["MEDIA_BUILD_STRICT"] == "1" and set(os.environ) <= set(environments[1])


def test_frontend_build_requires_lockfile(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "frontend").mkdir()
    monkeypatch.setattr(install, "PROJECT_ROOT", tmp_path)

    with pytest.raises(RuntimeError, match="package-lock"):
        install._build_frontend()


def _install_args(**overrides: object) -> argparse.Namespace:
    defaults: dict[str, object] = {
        "port": 8765,
        "db_host": "127.0.0.1",
        "db_port": 3306,
        "db_name": "media_server",
        "db_user": "media_server",
        "ffmpeg_path": "ffmpeg",
        "base_url": None,
        "proxy_trusted": None,
        "no_title_lookup": False,
    }
    return argparse.Namespace(**{**defaults, **overrides})


def test_generated_config_contains_private_thumbnail_cache(tmp_path: Path) -> None:
    args = _install_args()
    config = install._build_config(
        args,
        {"music": tmp_path / "music"},
        "database-secret",
        tmp_path / "runtime" / "thumbnails",
        tmp_path / "runtime" / "subtitles",
    )

    assert "[thumbnails]" in config
    assert 'cache_path = ' in config
    assert "runtime" in config
    assert "seek_seconds = 120" in config
    assert "[stereo]" in config
    assert 'ffmpeg_path = "ffmpeg"' in config
    assert "bitrate_kbps = 192" in config
    assert 'video_encoder = "libx264"' in config
    assert "max_concurrent_jobs = 2" in config
    assert "subtitle_cache_path = " in config


def test_a_local_install_gets_a_config_with_nothing_to_explain(tmp_path: Path) -> None:
    """The application stands at the root and nothing sits in front of it."""
    config = install._build_config(
        _install_args(), {"music": tmp_path / "music"}, "secret",
        tmp_path / "thumbnails", tmp_path / "subtitles",
    )

    assert "[app]" not in config
    assert "[proxy]" not in config


def test_a_public_install_can_be_configured_without_editing_the_file(tmp_path: Path) -> None:
    config = install._build_config(
        _install_args(base_url="https://example.test/", proxy_trusted="203.0.113.10, 2001:db8::10"),
        {"music": tmp_path / "music"}, "secret",
        tmp_path / "thumbnails", tmp_path / "subtitles",
    )

    assert '[app]\nbase_url = "https://example.test/"' in config
    assert '[proxy]\ntrusted = "203.0.113.10, 2001:db8::10"' in config


@pytest.mark.parametrize("value", ["twoj.host", "ftp://twoj.host/", "media-next/"])
def test_a_base_url_that_cannot_be_clicked_in_mail_is_refused(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        install._base_url_argument(value)


@pytest.mark.parametrize("value", ["/", "/media-next/", "https://twoj.host/", "http://127.0.0.1/"])
def test_both_shapes_of_base_url_are_accepted(value: str) -> None:
    assert install._base_url_argument(value) == value


def test_a_mistyped_proxy_address_is_caught_at_install_time() -> None:
    """An address nobody can match would mean that every visitor arrives with the proxy's."""
    with pytest.raises(argparse.ArgumentTypeError, match="nie jest adresem IP"):
        install._proxy_trusted_argument("proxy.example.test")
    with pytest.raises(argparse.ArgumentTypeError, match="nie jest adresem IP"):
        install._proxy_trusted_argument("203.0.113.300")


def test_proxy_addresses_are_normalised_to_one_comma_separated_list() -> None:
    assert install._proxy_trusted_argument(" 203.0.113.10 ,2001:db8::10 ") == "203.0.113.10, 2001:db8::10"


def test_installer_rejects_config_only_with_frontend_build() -> None:
    assert install.main(["--config-only", "--build-frontend"]) == 1


def test_the_installer_runs_on_a_console_that_cannot_encode_polish(tmp_path: Path) -> None:
    """Windows hands a fresh process the system code page, and stdout is strict."""
    music = tmp_path / "music"
    music.mkdir()
    result = subprocess.run(
        [
            sys.executable, str(Path(install.__file__)),
            "--dev", "--non-interactive", "--dry-run",
            "--config", str(tmp_path / "config.local.toml"),
            "--music-root", str(music),
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONIOENCODING": "cp1252", "MEDIA_SERVER_DB_PASSWORD": "test-only"},
    )

    assert "UnicodeEncodeError" not in result.stderr, result.stderr
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_placeholder_config_stops_the_install_before_the_environment_is_built(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A copied example is refused before pip and the build, not after."""
    config = tmp_path / "config.local.toml"
    config.write_text(
        '[security]\ntransfer_key = "GENERATE_WITH_INSTALLER"\n'
        '[database]\nname = "m"\nuser = "m"\npassword = "CHANGE_ME"\n'
        f'[roots.music]\npath = "{tmp_path.as_posix()}"\n',
        encoding="utf-8",
    )

    assert install.main(["--config", str(config), "--dry-run"]) == 1
    assert "Klucz transferowy" in capsys.readouterr().err


def test_the_settings_can_be_checked_before_anything_is_stopped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "films").mkdir()
    config = tmp_path / "config.local.toml"
    assert install.main(["--check-config", "--config", str(config)]) == 1 and "nie ma tego pliku" in capsys.readouterr().err
    good = install._build_config(_install_args(), {"films": tmp_path / "films"}, "a-long-enough-password", tmp_path / "t", tmp_path / "s")
    for text, expected in ((good, ""), (good.replace("port = 8765", 'port = "x"', 1), "port"),
                           (good + '\n[session]\nname = "a b"\n', "session.name")):
        config.write_text(text, encoding="utf-8")
        code = install.main(["--check-config", "--config", str(config)])
        said = capsys.readouterr()
        assert code == (1 if expected else 0) and expected in said.err and said.out == "", said.err
        assert config.read_text(encoding="utf-8") == text and sorted(path.name for path in tmp_path.iterdir()) == ["config.local.toml", "films"]


def test_a_usable_config_is_accepted_without_being_rewritten(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key = base64.urlsafe_b64encode(bytes(range(32))).rstrip(b"=").decode("ascii")
    config = tmp_path / "config.local.toml"
    config.write_text(
        f'[security]\ntransfer_key = "{key}"\n'
        '[database]\nname = "m"\nuser = "m"\npassword = "s"\n'
        f'[roots.music]\npath = "{tmp_path.as_posix()}"\n',
        encoding="utf-8",
    )
    before = config.read_text(encoding="utf-8")

    assert install.main(["--config", str(config), "--config-only", "--dry-run"]) == 0
    assert config.read_text(encoding="utf-8") == before
    assert "zostaje bez zmian" in capsys.readouterr().out


def test_generated_config_stores_in_tree_paths_relative_to_project(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    project_root.mkdir()
    monkeypatch.setattr(install, "PROJECT_ROOT", project_root)
    args = _install_args(ffmpeg_path=str(project_root / "runtime" / "ffmpeg" / "bin" / "ffmpeg.exe"))

    config = install._build_config(
        args,
        {"music": tmp_path / "music"},
        "database-secret",
        project_root / "runtime" / "thumbnails",
        tmp_path / "elsewhere" / "subtitles",
    )

    assert 'cache_path = "runtime/thumbnails"' in config
    assert 'ffmpeg_path = "runtime/ffmpeg/bin/ffmpeg.exe"' in config
    # Paths outside the tree stay absolute; media roots always do.
    assert f"subtitle_cache_path = {json.dumps(str(tmp_path / 'elsewhere' / 'subtitles'))}" in config
    assert f"path = {json.dumps(str(tmp_path / 'music'))}" in config
    assert install._ffmpeg_config_value("ffmpeg") == "ffmpeg"


def test_python_dependencies_install_from_hashed_lock(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "requirements.lock").write_text("aiofiles==25.1.0 --hash=sha256:00\n", encoding="utf-8")
    (tmp_path / "requirements-dev.lock").write_text("pytest==9.1.1 --hash=sha256:00\n", encoding="utf-8")
    monkeypatch.setattr(install, "PROJECT_ROOT", tmp_path)
    python = tmp_path / ".venv" / "bin" / "python"
    pip = [str(python), "-m", "pip", "install", "--disable-pip-version-check"]

    assert install._python_dependency_commands(python, dev=False, no_lock=False) == [
        pip + ["--require-hashes", "-r", str(tmp_path / "requirements.lock")],
        pip + ["--no-deps", "--no-build-isolation", "-e", "."],
    ]
    assert install._python_dependency_commands(python, dev=True, no_lock=False) == [
        pip + ["--require-hashes", "-r", str(tmp_path / "requirements-dev.lock")],
        pip + ["--no-deps", "--no-build-isolation", "-e", "."],
    ]


def test_packages_downloaded_beforehand_are_installed_without_a_connection(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(install, "PROJECT_ROOT", tmp_path)
    (tmp_path / "requirements.lock").write_text("fastapi==1.0 --hash=sha256:00\n", encoding="utf-8")
    locked, project = install._python_dependency_commands(
        tmp_path / "python", dev=False, no_lock=False, packages=tmp_path / "wheels"
    )
    assert "--no-index" in locked and locked[locked.index("--find-links") + 1] == str(tmp_path / "wheels")
    assert "--require-hashes" in locked, "a downloaded package is checked like any other"
    assert "--find-links" not in project


@pytest.mark.parametrize("left", ["interpreter without pip", "empty folder"])
def test_an_environment_whose_creation_was_interrupted_is_made_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, left: str
) -> None:
    environment = tmp_path / ".venv"
    if left == "empty folder":
        environment.mkdir()
    else:
        install.venv.EnvBuilder(with_pip=False).create(environment)
    config = tmp_path / "config.local.toml"
    config.write_text("[server]\n", encoding="utf-8")
    monkeypatch.setattr(install, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(install, "_validate_existing_config", lambda _path: None)
    monkeypatch.setattr(install, "_python_dependency_commands", lambda *_args, **_kwargs: [])
    real_run = subprocess.run
    monkeypatch.setattr(install.subprocess, "run", lambda command, **kwargs: (
        subprocess.CompletedProcess(command, 0) if command[-1] == "check" else real_run(command, **kwargs)))

    assert install.main(["--config", str(config), "--non-interactive"]) == 0
    assert install._venv_is_usable(install._python_in_venv(environment))


def test_python_dependencies_refuse_missing_lock_unless_explicit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(install, "PROJECT_ROOT", tmp_path)
    python = tmp_path / ".venv" / "bin" / "python"

    with pytest.raises(RuntimeError, match="requirements-dev.lock"):
        install._python_dependency_commands(python, dev=True, no_lock=False)

    assert install._python_dependency_commands(python, dev=True, no_lock=True) == [
        [str(python), "-m", "pip", "install", "--disable-pip-version-check", "-e", ".[dev]"],
    ]


def test_lock_files_pin_runtime_dependencies_with_hashes() -> None:
    project_root = Path(install.PROJECT_ROOT)
    runtime = (project_root / "requirements.lock").read_text(encoding="utf-8")
    dev = (project_root / "requirements-dev.lock").read_text(encoding="utf-8")

    for name in ("cryptography==", "fastapi==", "uvicorn==", "setuptools=="):
        assert name in runtime
        assert name in dev
    assert "pytest==" in dev and "pytest==" not in runtime
    assert "--hash=sha256:" in runtime and "--hash=sha256:" in dev
    # Universal resolution keeps platform-specific pins behind environment markers.
    assert "sys_platform" in runtime


def _lock_deps():
    spec = importlib.util.spec_from_file_location("lock_deps", install.PROJECT_ROOT / "scripts" / "lock-deps.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_locks_made_on_windows_have_the_line_ends_of_the_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock_deps = _lock_deps()
    for name in ("pyproject.toml", "requirements.lock", "requirements-dev.lock"):
        shutil.copy(install.PROJECT_ROOT / name, tmp_path / name)
    for name, path in (("PROJECT_ROOT", tmp_path), ("PYPROJECT", tmp_path / "pyproject.toml"), ("BUILD_REQUIREMENTS", tmp_path / "requirements-build.txt")):
        monkeypatch.setattr(lock_deps, name, path)
    monkeypatch.setattr(lock_deps.shutil, "which", lambda name: name)
    monkeypatch.setattr(lock_deps.subprocess, "run", lambda *arguments, **options: None)
    assert lock_deps.main([]) == 0
    for name in ("requirements-build.txt", "requirements.txt", "requirements-dev.txt"):
        assert b"\r" not in (tmp_path / name).read_bytes(), name


def test_the_files_github_reads_name_the_versions_of_the_locks(tmp_path: Path) -> None:
    lock_deps = _lock_deps()
    for name in ("requirements.lock", "requirements-dev.lock"):
        shutil.copy(install.PROJECT_ROOT / name, tmp_path / name)
    lock_deps.write_pins(tmp_path)
    for name in ("requirements.txt", "requirements-dev.txt"):
        assert (tmp_path / name).read_text(encoding="utf-8") == (install.PROJECT_ROOT / name).read_text(encoding="utf-8"), name
    pinned = [
        re.findall(r"^([a-z0-9-]+==[^ ;\\\n]+)", (tmp_path / name).read_text(encoding="utf-8"), re.MULTILINE)
        for name in ("requirements.txt", "requirements.lock")
    ]
    assert pinned[0] == pinned[1] and len(pinned[0]) > 20


def test_the_private_config_is_restricted_before_anything_is_written_into_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "config.local.toml"
    seen: list[tuple[bool, str]] = []

    def restrict(path: Path) -> None:
        seen.append((path.exists(), path.read_text(encoding="utf-8")))

    if os.name == "nt":
        monkeypatch.setattr(install, "_restrict_config_permissions", restrict)
        install._write_private_config(target, "password = \"secret\"\n")
        # Restricted while it existed and held nothing.
        assert seen == [(True, "")]
    else:
        install._write_private_config(target, "password = \"secret\"\n")
        assert target.stat().st_mode & 0o777 == 0o600
    assert target.read_bytes() == b"password = \"secret\"\n"

    # Never over an existing file, and nothing half-made is left when restricting fails.
    with pytest.raises(FileExistsError):
        install._write_private_config(target, "other")
    assert target.read_bytes() == b"password = \"secret\"\n"
    if os.name == "nt":
        def refuse(_path: Path) -> None:
            raise RuntimeError("icacls is not here")

        monkeypatch.setattr(install, "_restrict_config_permissions", refuse)
        fresh = tmp_path / "fresh.toml"
        with pytest.raises(RuntimeError):
            install._write_private_config(fresh, "password = \"secret\"\n")
        assert not fresh.exists()


@pytest.mark.skipif(os.name != "nt", reason="konta Windows")
@pytest.mark.parametrize("utf8", ["0", "1"])
def test_the_account_name_may_have_any_letters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, utf8: str) -> None:
    """``whoami`` answers in the console's code page: "ł" is a byte that is neither UTF-8 nor cp1250."""
    monkeypatch.setenv("PYTHONUTF8", utf8)
    asked: list[list[str]] = []

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        asked.append(command)
        assert not kwargs.get("text"), "the answer is in no known encoding"
        return subprocess.CompletedProcess(command, 0, stdout=b'"KOMP\\Pawe\x88","S-1-5-21-1-2-3-1001"\r\n', stderr=b"")

    monkeypatch.setattr(install.subprocess, "run", run)
    target = tmp_path / "config.local.toml"
    install._write_private_config(target, "key = 1\n")
    assert target.read_bytes() == b"key = 1\n"
    assert [command[0] for command in asked] == ["whoami", "icacls"] and "*S-1-5-21-1-2-3-1001:(F)" in asked[1]


@pytest.mark.parametrize("value", ["Książki=C:/Media", "1filmy=C:/Media", "filmy i seriale=C:/Media", "=C:/Media", f"{'a' * 33}=C:/Media"])
def test_a_library_name_the_server_could_not_read_is_refused_at_once(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        install._root_argument(value)


def test_a_library_name_the_server_reads_is_accepted(tmp_path: Path) -> None:
    assert install._root_argument(f"Ksiazki={tmp_path}") == ("ksiazki", tmp_path)


@pytest.mark.parametrize(
    ("answers", "roots"),
    [
        (["", "{films}"], {"movies"}),
        (["Muzyka", "{music}", "{films}"], {"music", "movies"}),
        (["", ""], set()),
    ],
)
def test_the_questions_take_one_library_and_forgive_a_slip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], answers: list[str], roots: set[str]
) -> None:
    folders = {name: tmp_path / name for name in ("music", "films")}
    for folder in folders.values():
        folder.mkdir()
    typed = iter([answer.format(**folders) for answer in answers])
    monkeypatch.setattr("builtins.input", lambda _question: next(typed))
    monkeypatch.setenv("MEDIA_SERVER_DB_PASSWORD", "test-password")
    config = tmp_path / "config" / "config.local.toml"

    code = install.main(["--config", str(config), "--config-only"])

    assert "Traceback" not in capsys.readouterr().err
    if not roots:
        assert code == 1 and not config.exists()
        return
    assert code == 0
    text = config.read_text(encoding="utf-8")
    assert {line[7:-1] for line in text.splitlines() if line.startswith("[roots.")} == roots


def test_a_relative_folder_is_a_sentence_not_a_trace(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert install.main(["--config", str(tmp_path / "config.local.toml"), "--non-interactive", "--music-root", "Muzyka"]) == 1
    assert capsys.readouterr().err.strip() == "Music musi być ścieżką bezwzględną"


def test_no_connection_ends_with_one_sentence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(install, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(install, "_validate_existing_config", lambda _path: None)
    monkeypatch.setattr(install, "_venv_is_usable", lambda _python: True)
    (tmp_path / "requirements.lock").write_text("", encoding="utf-8")
    config = tmp_path / "config.local.toml"
    config.write_text("", encoding="utf-8")
    monkeypatch.setattr(install.subprocess, "run", lambda command, **_kwargs: subprocess.CompletedProcess(command, 1))
    assert install.main(["--config", str(config), "--non-interactive"]) == 1
    error = capsys.readouterr().err.strip()
    assert "\n" not in error and "połączenie z internetem" in error


def test_the_private_config_is_created_with_its_mode_where_modes_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked of the operating system at creation, not arranged afterwards."""
    opened: list[tuple[int, int]] = []
    real_open = os.open

    def recording(path, flags, mode=0o777, **kwargs):
        opened.append((flags, mode))
        return real_open(path, flags, mode, **kwargs)

    monkeypatch.setattr(install.os, "name", "posix")
    monkeypatch.setattr(install.os, "open", recording)
    target = tmp_path / "config.local.toml"
    install._write_private_config(target, "key = 1\n")
    monkeypatch.undo()
    assert target.read_bytes() == b"key = 1\n"
    assert len(opened) == 1 and opened[0][1] == 0o600
    assert opened[0][0] & os.O_EXCL and opened[0][0] & os.O_CREAT
