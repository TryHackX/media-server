"""The Debian deployment: one directory per version behind a ``current`` symlink, plus the units and timers beside it.

The static checks run everywhere; the ones that deploy need symlinks and POSIX tools, so on Windows they are skipped.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
from debian_harness import find_bash

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RELEASE_SCRIPT = PROJECT_ROOT / "scripts" / "release-debian.sh"
SYSTEMD = PROJECT_ROOT / "deploy" / "systemd"
UNIT_FILE = SYSTEMD / "tryhackx-media-transfer.service"
INSTALL_DOC = PROJECT_ROOT / "docs" / "INSTALL-DEBIAN.md"

POLISH = re.compile("[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]")
SHELL_SCRIPTS = sorted((PROJECT_ROOT / "scripts").glob("*.sh"))
POWERSHELL_SCRIPTS = sorted((PROJECT_ROOT / "scripts").glob("*.ps1"))
UNITS = sorted(SYSTEMD.glob("*.service"))
TIMERS = sorted(SYSTEMD.glob("*.timer"))


def _powershell() -> str:
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if shell is None:
        pytest.skip("ani pwsh, ani powershell nie są dostępne")
    return shell


def _script_defaults() -> dict[str, str]:
    """The defaults the script assigns at the top, e.g. PREFIX=/opt/…"""
    source = RELEASE_SCRIPT.read_text(encoding="utf-8")
    return {
        name: value
        for name, value in re.findall(r'^([A-Z_]+)="([^"]*)"$', source, flags=re.MULTILINE)
    }


def _unit_directives(path: Path = UNIT_FILE) -> dict[str, list[str]]:
    """systemd allows a key to repeat (Environment=), so values are lists."""
    directives: dict[str, list[str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ";", "[")):
            continue
        key, separator, value = line.partition("=")
        if separator:
            directives.setdefault(key.strip(), []).append(value.strip())
    return directives


# --------------------------------------------------------------------- static


@pytest.mark.parametrize("script", SHELL_SCRIPTS, ids=lambda path: path.name)
def test_shell_scripts_parse_and_fail_loudly(script: Path) -> None:
    subprocess.run([find_bash(), "-n", str(script)], check=True, capture_output=True)
    header = script.read_text(encoding="utf-8").splitlines()
    assert header[0] == "#!/usr/bin/env bash"
    assert "set -euo pipefail" in header


@pytest.mark.parametrize("script", POWERSHELL_SCRIPTS, ids=lambda path: path.name)
def test_powershell_scripts_parse(script: Path) -> None:
    # A syntax error here is a scheduled task that silently never works.
    probe = (
        "$e = $null; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile('{script}', [ref]$null, [ref]$e); "
        "if ($e -and $e.Count) { $e | ForEach-Object { $_.ToString() }; exit 1 }"
    )
    subprocess.run(
        [_powershell(), "-NoProfile", "-NonInteractive", "-Command", probe],
        check=True,
        capture_output=True,
    )


def test_release_script_and_unit_agree_on_the_layout() -> None:
    defaults = _script_defaults()
    unit = _unit_directives()
    prefix = defaults["PREFIX"]

    # The unit runs the interpreter of whichever release `current` points at.
    assert unit["ExecStart"] == [f"{prefix}/current/.venv/bin/python -m media_server serve"]
    assert unit["WorkingDirectory"] == [f"{prefix}/current"]

    environment = dict(entry.split("=", 1) for entry in unit["Environment"])
    assert environment["MEDIA_SERVER_CONFIG"] == defaults["CONFIG"]
    assert environment["MEDIA_SERVER_LOG_DIR"] == defaults["LOG_DIR"]
    assert unit["User"] == [defaults["SERVICE_USER"]]
    assert unit["Group"] == [defaults["SERVICE_GROUP"]]
    assert UNIT_FILE.name == f"{defaults['SERVICE']}.service"


def test_unit_grants_write_access_exactly_where_the_release_links_state() -> None:
    defaults = _script_defaults()
    unit = _unit_directives()

    # systemd adds both directories to ReadWritePaths, which is why writing works under ProtectSystem=strict.
    assert defaults["STATE_DIR"] == f"/var/lib/{unit['StateDirectory'][0]}"
    assert defaults["LOG_DIR"] == f"/var/log/{unit['LogsDirectory'][0]}"
    assert unit["ProtectSystem"] == ["strict"]
    for hardening in ("NoNewPrivileges", "ProtectHome", "PrivateTmp", "RestrictSUIDSGID"):
        assert unit[hardening] == ["true"], hardening


def test_install_document_describes_the_shipped_commands() -> None:
    defaults = _script_defaults()
    document = INSTALL_DOC.read_text(encoding="utf-8")

    assert "scripts/release-debian.sh" in document
    assert "--rollback" in document
    for path in (defaults["PREFIX"], defaults["CONFIG"], defaults["STATE_DIR"], defaults["LOG_DIR"]):
        assert path in document, path


@pytest.mark.parametrize("unit", UNITS, ids=lambda path: path.name)
def test_every_unit_runs_out_of_the_active_release(unit: Path) -> None:
    prefix = _script_defaults()["PREFIX"]
    directives = _unit_directives(unit)

    # A unit pinned to a version directory would keep running the release somebody just left.
    assert directives["WorkingDirectory"] == [f"{prefix}/current"]
    for command in directives["ExecStart"]:
        assert f"{prefix}/current/" in command, command
    assert directives["User"] == ["www-data"]
    assert directives["ProtectSystem"] == ["strict"]


@pytest.mark.parametrize("timer", TIMERS, ids=lambda path: path.name)
def test_every_timer_survives_a_machine_that_was_switched_off(timer: Path) -> None:
    directives = _unit_directives(timer)

    # A home server is off at night, so a missed run has to be caught up.
    assert directives["Persistent"] == ["true"]
    unit = directives["Unit"][0]
    assert (SYSTEMD / unit).is_file(), unit
    assert directives["WantedBy"] == ["timers.target"]


def test_the_scheduled_run_is_not_killed_by_the_oneshot_default() -> None:
    # Type=oneshot gives up after 90 s by default, and a scan takes minutes.
    directives = _unit_directives(SYSTEMD / "tryhackx-media-maintenance.service")
    assert directives["Type"] == ["oneshot"]
    assert directives["TimeoutStartSec"] == ["6h"]
    assert "maintenance" in directives["ExecStart"][0]


def test_the_digest_has_its_own_unit_so_one_failure_cannot_hide_the_other() -> None:
    maintenance = _unit_directives(SYSTEMD / "tryhackx-media-maintenance.service")
    digest = _unit_directives(SYSTEMD / "tryhackx-media-digest.service")

    assert len(maintenance["ExecStart"]) == 1
    assert "digest.php" in digest["ExecStart"][0]
    assert "digest.php" not in maintenance["ExecStart"][0]
    # The digest writes the mail spool through the release's logs/ symlink.
    assert digest["LogsDirectory"] == ["tryhackx-media-server"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [("08", 0), ("010", 0), ("2", 0), ("1", 1), ("0", 1), ("abc", 1)],
    ids=["octal-looking-8", "octal-looking-10", "two", "one", "zero", "not-a-number"],
)
def test_keep_is_read_as_a_decimal_number(value: str, expected: int) -> None:
    # In `[[ ]]` a leading zero means base 8: 08 is an error and 060 is 48.
    result = subprocess.run(
        [find_bash(), str(RELEASE_SCRIPT), "--keep", value, "--list"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == expected, result.stderr
    if expected:
        # Only ASCII is compared: on Windows the script's UTF-8 comes back through the console code page.
        assert "--keep" in result.stderr


def test_every_sentence_of_the_release_script_has_its_english() -> None:
    source = re.sub(r"<<'USAGE'.*?^USAGE$", "", RELEASE_SCRIPT.read_text(encoding="utf-8"), flags=re.DOTALL | re.MULTILINE)
    said, alone = 0, set()
    for line in source.replace("\\\n", " ").splitlines():
        if line.lstrip().startswith("#") or re.match(r"(?:say|die|note|step)\(\)", line):
            continue
        if not re.search(r"\b(?:say|die|note|step) ", line):
            assert not POLISH.search(line), line
            continue
        words = shlex.shlex(line, posix=True, punctuation_chars=";|&()")
        words.whitespace_split, words.commenters = True, ""
        tokens, rest = list(words), []
        while tokens:
            token = tokens.pop(0)
            if token not in {"say", "die", "note", "step"}:
                rest.append(token)
                continue
            sentences = []
            while tokens and not re.fullmatch(r"[;|&()]+", tokens[0]):
                sentences.append(tokens.pop(0))
            said += 1
            if len(sentences) == 1:
                alone.update(sentences)
                continue
            polish, english = sentences
            assert polish != english and not POLISH.search(english), line
            assert sorted(re.findall(r"\$\(.*?\)|\$\w+", polish)) == sorted(re.findall(r"\$\(.*?\)|\$\w+", english)), line
        assert not POLISH.search(" ".join(rest)), line
    assert said > 55
    assert alone == {"  health: $HEALTH_URL", "  $release/runtime -> $STATE_DIR", "  $release/logs    -> $LOG_DIR",
                     "  current  -> $(link_target $CURRENT_LINK)", "  previous -> $(link_target $PREVIOUS_LINK)"}


def test_a_dry_run_and_the_help_are_wholly_in_one_language(tmp_path: Path) -> None:
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "python3").write_text("#!/bin/sh\nexit 0\n", encoding="ascii", newline="\n")
    (tmp_path / "bin" / "python3").chmod(0o755)
    (tmp_path / "config.toml").write_text("[server]\n", encoding="ascii")
    options = ["--config", "config.toml", "--prefix", "opt", "--state-dir", "lib", "--log-dir", "log"]
    said: dict[str, list[str]] = {}
    for language in ("pl", "en"):
        said[language] = [subprocess.run(
            [find_bash(), RELEASE_SCRIPT.as_posix(), *arguments], capture_output=True, cwd=tmp_path, check=code == 0,
            env={**os.environ, "MEDIA_SERVER_LANGUAGE": language, "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"},
        ).stdout.decode("utf-8") for code, arguments in (
            (0, ["--help"]), (0, ["--dry-run", "--migrate", "--build-frontend", *options]), (0, ["--dry-run", "--no-venv", "--no-service", *options]), (0, ["--list", *options]))]
    for polish, english in zip(said["pl"], said["en"], strict=True):
        assert not POLISH.search(english), english
        same = set(polish.splitlines()) & set(english.splitlines())
        assert [line for line in same if line and not re.match(r"  \(dry-run\) |  (?:health:|current|previous|\S+/runtime|\S+/logs) ", line)] == []
    options = [re.findall(r"^ +(--?[a-z-]+)", said[language][0], re.MULTILINE) for language in ("pl", "en")]
    assert options[0] == options[1] and len(options[0]) > 20


def test_release_script_refuses_to_prune_below_a_rollback() -> None:
    source = RELEASE_SCRIPT.read_text(encoding="utf-8")
    # --keep 1 would delete the release --rollback returns to.
    assert '"$KEEP" -ge 2' in source
    # Only names this script generates may ever be removed.
    assert "RELEASE_NAME_RE='^[0-9]{8}-[0-9]{6}(-[0-9]{2,})?$'" in source


# ----------------------------------------------------------------- functional

posix_only = pytest.mark.skipif(
    os.name == "nt",
    reason="wydanie stoi na dowiązaniach i narzędziach POSIX; Windows bez uprawnień administratora ich nie tworzy",
)


@pytest.fixture
def fake_source(tmp_path: Path) -> Path:
    """A tree shaped like the project, small enough to copy in milliseconds."""
    source = tmp_path / "checkout"
    (source / "src" / "media_server").mkdir(parents=True)
    (source / "scripts").mkdir()
    (source / "config").mkdir()
    (source / "frontend" / "node_modules").mkdir(parents=True)
    (source / "frontend" / "vendor" / "avs-presets").mkdir(parents=True)
    (source / "public" / "assets" / "build").mkdir(parents=True)
    (source / ".git").mkdir()
    (source / ".venv").mkdir()
    (source / "runtime" / "thumbnails").mkdir(parents=True)
    (source / "logs").mkdir()
    (source / "src" / "media_server" / "__pycache__").mkdir()

    (source / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    (source / "src" / "media_server" / "app.py").write_text("# app\n", encoding="utf-8")
    (source / "config" / "config.example.toml").write_text("[server]\n", encoding="utf-8")
    (source / "config" / "config.local.toml").write_text("secret = 1\n", encoding="utf-8")
    (source / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (source / ".venv" / "pyvenv.cfg").write_text("home = /usr\n", encoding="utf-8")
    (source / "frontend" / "node_modules" / "left-pad.js").write_text("//\n", encoding="utf-8")
    (source / "frontend" / "package-lock.json").write_text("{}\n", encoding="utf-8")
    (source / "frontend" / "vendor" / "avs-presets" / "a.avs").write_bytes(b"Nullsoft AVS Preset 0.2\x1a")
    (source / "public" / "assets" / "build" / "index.html").write_text("<html>\n", encoding="utf-8")
    (source / "runtime" / "thumbnails" / "a.jpg").write_bytes(b"\xff")
    (source / "logs" / "old.jsonl").write_text("{}\n", encoding="utf-8")
    (source / "src" / "media_server" / "__pycache__" / "app.pyc").write_bytes(b"\x00")
    return source


@pytest.fixture
def deploy(tmp_path: Path, fake_source: Path):
    prefix = tmp_path / "opt"
    config = tmp_path / "etc" / "config.local.toml"
    config.parent.mkdir(parents=True)
    config.write_text('[server]\nport = 8765\n', encoding="utf-8")

    def run(*extra: str, venv: bool = False) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                find_bash(), str(RELEASE_SCRIPT),
                "--source", str(fake_source),
                "--prefix", str(prefix),
                "--config", str(config),
                "--state-dir", str(tmp_path / "var" / "lib"),
                "--log-dir", str(tmp_path / "var" / "log"),
                "--no-service", *([] if venv else ["--no-venv"]),
                *extra,
            ],
            capture_output=True,
            text=True,
        )

    run.prefix = prefix  # type: ignore[attr-defined]
    run.state_dir = tmp_path / "var" / "lib"  # type: ignore[attr-defined]
    run.log_dir = tmp_path / "var" / "log"  # type: ignore[attr-defined]
    return run


@posix_only
def test_release_copies_the_code_and_leaves_the_private_files_behind(deploy) -> None:
    result = deploy("--no-health")
    assert result.returncode == 0, result.stderr

    current = deploy.prefix / "current"
    assert current.is_symlink()
    release = Path(os.readlink(current))
    assert release.parent == deploy.prefix / "releases"

    assert (release / "pyproject.toml").is_file()
    assert (release / "src" / "media_server" / "app.py").is_file()
    assert (release / "config" / "config.example.toml").is_file()
    assert (release / "public" / "assets" / "build" / "index.html").is_file()
    # Without --build-frontend the interface comes built, and its sources stay out of every kept release.
    for excluded in (
        ".git", ".venv", "config/config.local.toml",
        "frontend", "src/media_server/__pycache__",
    ):
        assert not (release / excluded).exists(), excluded


@posix_only
def test_an_installer_under_its_former_name_stays_behind(deploy, fake_source: Path) -> None:
    for name in ("former-debian.sh", "install-debian.sh"):
        (fake_source / name).write_text("#!/usr/bin/env bash\nsource installer/debian/lib/common.sh\n", encoding="utf-8")
    (fake_source / "mine.sh").write_text("#!/usr/bin/env bash\necho mine\n", encoding="utf-8")
    result = deploy("--no-health")
    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in (deploy.prefix / "current").resolve().glob("*.sh")) == ["install-debian.sh", "mine.sh"]


@posix_only
def test_state_and_logs_live_outside_the_release(deploy) -> None:
    assert deploy("--no-health").returncode == 0
    release = Path(os.readlink(deploy.prefix / "current"))

    assert (release / "runtime").is_symlink()
    assert (release / "logs").is_symlink()
    # A cache written through the release must land in the shared directory.
    (release / "runtime" / "thumbnails" / "written.bin").write_bytes(b"1")
    assert (deploy.state_dir / "thumbnails" / "written.bin").is_file()
    assert (release / "runtime").resolve() == deploy.state_dir.resolve()
    assert (release / "logs").resolve() == deploy.log_dir.resolve()


@posix_only
def test_a_release_without_an_interpreter_says_so_instead_of_going_quiet(deploy) -> None:
    # --no-venv leaves a tree the unit cannot run; caught here it is one clear sentence.
    result = deploy("--no-health")

    assert result.returncode == 0, result.stderr
    assert ".venv/bin/python" in result.stdout
    assert "systemd" in result.stdout


@posix_only
@pytest.mark.parametrize(
    ("options", "failing", "expected"),
    [
        ([], "", ["database", "migrate"]),
        ([], "database", ["database"]),
        (["--no-backup"], "", ["migrate"]),
    ],
)
def test_the_database_is_copied_before_it_is_migrated(
    deploy, fake_source: Path, tmp_path: Path, options: list[str], failing: str, expected: list[str]
) -> None:
    calls = tmp_path / "calls.txt"
    interpreter = (
        "#!/bin/sh\n"
        f'echo "$*" >> "{calls}"\n'
        f'case " $* " in *" {failing or "nothing-fails"} "*) exit 1 ;; esac\n'
    )
    (fake_source / "scripts" / "install.py").write_text(
        "import pathlib\n"
        "python = pathlib.Path(__file__).resolve().parents[1] / '.venv' / 'bin' / 'python'\n"
        "python.parent.mkdir(parents=True)\n"
        f"python.write_text({interpreter!r}, encoding='utf-8')\n"
        "python.chmod(0o755)\n",
        encoding="utf-8",
    )
    result = deploy("--no-health", "--migrate", "--backup-dir", str(tmp_path / "copies"), *options, venv=True)

    lines = calls.read_text(encoding="utf-8").splitlines()
    assert [word for line in lines for word in ("database", "migrate") if f" {word}" in f" {line}"] == expected
    if "database" in expected:
        assert f"--output-dir {tmp_path / 'copies'}" in lines[0]
    assert (result.returncode == 0) is (failing == "")
    assert (deploy.prefix / "current").is_symlink() is (failing == "")


@posix_only
def test_second_release_records_the_first_as_previous(deploy) -> None:
    assert deploy("--no-health").returncode == 0
    first = Path(os.readlink(deploy.prefix / "current"))
    assert deploy("--no-health").returncode == 0
    second = Path(os.readlink(deploy.prefix / "current"))

    assert second != first
    assert Path(os.readlink(deploy.prefix / "previous")) == first


@posix_only
def test_rollback_returns_to_the_previous_release(deploy) -> None:
    assert deploy("--no-health").returncode == 0
    first = Path(os.readlink(deploy.prefix / "current"))
    assert deploy("--no-health").returncode == 0
    second = Path(os.readlink(deploy.prefix / "current"))

    result = deploy("--no-health", "--rollback")
    assert result.returncode == 0, result.stderr
    assert Path(os.readlink(deploy.prefix / "current")) == first
    # Rolling back again returns forward: `previous` follows the switch.
    assert Path(os.readlink(deploy.prefix / "previous")) == second


@posix_only
def test_pruning_keeps_exactly_the_requested_number_of_releases(deploy) -> None:
    for _ in range(4):
        assert deploy("--no-health", "--keep", "3").returncode == 0
    releases = sorted(p.name for p in (deploy.prefix / "releases").iterdir())

    # --keep counts every release left on disk; current and previous are two of
    # them, so the default of 3 leaves those two and one spare.
    assert len(releases) == 3, releases
    assert Path(os.readlink(deploy.prefix / "current")).name == releases[-1]
    assert Path(os.readlink(deploy.prefix / "previous")).name == releases[-2]

    # The minimum still cannot prune away what --rollback returns to.
    assert deploy("--no-health", "--keep", "2").returncode == 0
    kept = sorted(p.name for p in (deploy.prefix / "releases").iterdir())
    assert kept == [
        Path(os.readlink(deploy.prefix / "previous")).name,
        Path(os.readlink(deploy.prefix / "current")).name,
    ]


@posix_only
def test_without_a_restart_nothing_claims_the_release_was_verified(deploy) -> None:
    """With `--no-service` the previous release still holds the port and would answer for the new one."""
    result = deploy()

    assert result.returncode == 0, result.stderr
    assert "smoke test pominięty" in result.stdout
    assert "odpowiada po" not in result.stdout
    # And the summary has to say the traffic is still on the old release.
    assert "nie była restartowana" in result.stdout
    assert "systemctl restart" in result.stdout


@posix_only
def test_switching_by_path_still_writes_a_canonical_symlink(deploy) -> None:
    """Whatever is typed, the link has to come out as `<releases>/<name>`, or the comparison that protects it from pruning fails."""
    assert deploy("--no-health").returncode == 0
    first = Path(os.readlink(deploy.prefix / "current"))
    assert deploy("--no-health").returncode == 0

    assert deploy("--no-health", "--switch", f"./releases/{first.name}").returncode == 0
    assert Path(os.readlink(deploy.prefix / "current")) == deploy.prefix / "releases" / first.name
    assert Path(os.readlink(deploy.prefix / "previous")).parent == deploy.prefix / "releases"

    # And what --rollback points at must survive the next prune.
    assert deploy("--no-health", "--keep", "2").returncode == 0
    previous = Path(os.readlink(deploy.prefix / "previous"))
    assert previous.is_dir(), f"cel rollbacku skasowany: {previous}"
    assert len(list((deploy.prefix / "releases").iterdir())) == 2


@posix_only
def test_a_directory_where_the_symlink_belongs_is_named_not_guessed(deploy) -> None:
    assert deploy("--no-health").returncode == 0
    (deploy.prefix / "current").unlink()
    (deploy.prefix / "current").mkdir()

    result = deploy("--no-health")

    assert result.returncode != 0
    assert "jest katalogiem" in result.stderr
    # No half-written temporary link left behind.
    assert not list(deploy.prefix.glob(".current.*"))


@posix_only
def test_a_pruned_name_is_never_handed_to_a_later_release(deploy) -> None:
    """Releases inside one second get a numeric suffix, and the newest must always sort last: pruning and `previous` read that order."""
    for _ in range(5):
        assert deploy("--no-health", "--keep", "2").returncode == 0
        names = sorted(p.name for p in (deploy.prefix / "releases").iterdir())
        current = Path(os.readlink(deploy.prefix / "current")).name
        assert names[-1] == current, names


@pytest.fixture
def answering(tmp_path: Path):
    """A service that says which of its folders it cannot read."""
    import http.server
    import threading

    class Ready(http.server.BaseHTTPRequestHandler):
        body = b""

        def do_GET(self) -> None:
            self.send_response(503)
            self.end_headers()
            self.wfile.write(Ready.body)

        def log_message(self, *_arguments: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ready)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield lambda *roots: (
        setattr(Ready, "body", json.dumps({"status": "not_ready", "unavailable_roots": list(roots)}, separators=(",", ":")).encode()),
        f"http://127.0.0.1:{server.server_port}/health/ready")[1]
    server.shutdown()


@posix_only
@pytest.mark.parametrize(("unavailable", "accepted"), [(["usb"], True), (["filmy"], False), (["usb", "filmy"], False)])
def test_a_disk_that_is_not_plugged_in_does_not_undo_a_release(
    deploy, answering, tmp_path: Path, unavailable: list[str], accepted: bool
) -> None:
    if shutil.which("curl") is None:
        pytest.skip("smoke test wymaga curl")
    (tmp_path / "filmy").mkdir()
    (tmp_path / "etc" / "config.local.toml").write_text(
        f'[server]\nport = 8765\n[roots.usb]\npath = "{tmp_path / "usb"}"\n[roots.filmy]\npath = "{tmp_path / "filmy"}"\n', encoding="utf-8")
    result = deploy("--health-url", answering(*unavailable), "--timeout", "0")
    assert (result.returncode == 0) is accepted, result.stdout + result.stderr
    assert ("bez folderów, których teraz nie ma: usb" in result.stdout) is accepted


@posix_only
def test_a_release_that_never_worked_is_no_spare(deploy) -> None:
    if shutil.which("curl") is None:
        pytest.skip("odrzucenie wydania wymaga curl")
    for _ in range(3):
        assert deploy("--no-health").returncode == 0
    good = sorted(path.name for path in (deploy.prefix / "releases").iterdir())
    assert deploy("--health-url", "http://127.0.0.1:9/health/ready", "--timeout", "0").returncode != 0
    assert len(list((deploy.prefix / "releases").iterdir())) == 4, "zostaje do wglądu"
    assert deploy("--no-health", "--keep", "3").returncode == 0
    left = sorted(path.name for path in (deploy.prefix / "releases").iterdir())
    assert left[:2] == good[1:] and len(left) == 3
    assert not list((deploy.prefix / "releases").glob("*/.unproven"))


@posix_only
def test_a_wrong_migration_configuration_is_named_before_anything_is_built(deploy, tmp_path: Path) -> None:
    result = deploy("--no-health", "--migrate", "--migrate-config", str(tmp_path / "nie-ma.toml"), venv=True)
    assert result.returncode != 0 and "nie-ma.toml" in result.stderr
    assert not (deploy.prefix / "releases").exists()


@posix_only
def test_a_release_that_never_answers_is_rolled_back_automatically(deploy) -> None:
    if shutil.which("curl") is None:
        pytest.skip("smoke test wymaga curl")
    assert deploy("--no-health").returncode == 0
    healthy = Path(os.readlink(deploy.prefix / "current"))

    # Port 9 (discard) is closed here, so the new release cannot answer.
    result = deploy("--health-url", "http://127.0.0.1:9/health/ready", "--timeout", "0")

    assert result.returncode != 0
    assert "odrzucone" in result.stdout + result.stderr
    assert Path(os.readlink(deploy.prefix / "current")) == healthy
    # The rejected tree is kept for inspection, but it never became `previous`.
    assert not (deploy.prefix / "previous").exists()
    assert len(list((deploy.prefix / "releases").iterdir())) == 2


@posix_only
def test_list_marks_the_active_release(deploy) -> None:
    assert deploy("--no-health").returncode == 0
    assert deploy("--no-health").returncode == 0
    listing = deploy("--list").stdout.splitlines()

    assert len(listing) == 2
    assert listing[0].endswith("<- previous")
    assert listing[1].endswith("<- current")
