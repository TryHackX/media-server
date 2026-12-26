"""``scripts/*-windows.ps1`` run for real, on processes and a port of their own.

Task Scheduler is replaced by functions that only write down what was asked of it: a test
registers, starts and stops nothing on the machine it runs on.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import venv
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_installer_wizard import _run, _text

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PROJECT_ROOT / "scripts"

pytestmark = pytest.mark.skipif(os.name != "nt", reason="skrypty Windows")

SERVICE = """
import http.server, pathlib, sys, tomllib
path = pathlib.Path(sys.argv[sys.argv.index("--config") + 1])
config = tomllib.loads(path.read_text(encoding="utf-8"))
with open(path.with_name("commands.log"), "a") as log:
    log.write(sys.argv[-1] + "\\n")
if "maintenance" in sys.argv:
    sys.exit(0)
if "refused" in config:
    sys.exit("Błąd: " + config["refused"] if sys.argv[-1] == "check" else 1)


class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status": "ok"}')

    def log_message(self, *_arguments):
        pass


http.server.HTTPServer(("127.0.0.1", config["server"]["port"]), Health).serve_forever()
"""


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _listens(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _wait(condition, seconds: float = 30) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.2)
    return False


class Server:
    """A project folder (its name has a space) with an environment and a ``media_server`` that only listens."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.port = _free_port()
        shutil.copytree(SCRIPTS, root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        (root / "config").mkdir()
        self.config = root / "config" / "config.local.toml"
        self.config.write_text(f'[server]\nhost = "127.0.0.1"\nport = {self.port}\n', encoding="utf-8")
        self.supervisor_log = root / "logs" / "supervisor.log"
        self.run_log = root / "logs" / "maintenance.log"
        package = root / "media_server"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "__main__.py").write_text(SERVICE, encoding="utf-8")
        venv.EnvBuilder(with_pip=False).create(root / ".venv")
        self.children: list[subprocess.Popen[bytes]] = []

    def commands(self) -> list[str]:
        log = self.config.with_name("commands.log")
        return log.read_text(encoding="utf-8").split() if log.is_file() else []

    def marker(self, service: str) -> None:
        self.config.with_name("installer.update.json").write_text(json.dumps({"service": service}), encoding="utf-8")

    def supervise(self, *arguments: str) -> subprocess.Popen[bytes]:
        return self.start([
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(self.root / "scripts" / "run-stage-supervisor-windows.ps1"), "-ConfigPath", str(self.config), *arguments,
        ])

    def script(self, name: str, *arguments: str, tasks: str = "", start: str = "") -> subprocess.CompletedProcess[bytes]:
        quoted = " ".join(f"'{argument}'" if not argument.startswith("-") else argument for argument in arguments)
        log = self.root / "scheduler.log"
        stubs = (
            "function Get-ScheduledTask { [CmdletBinding()] param([string] $TaskName) " + (tasks or "return") + " }; "
            f"function Stop-ScheduledTask {{ [CmdletBinding()] param([string] $TaskName) Add-Content -LiteralPath '{log}' ('stop ' + $TaskName) }}; "
            f"function Start-ScheduledTask {{ [CmdletBinding()] param([string] $TaskName) Add-Content -LiteralPath '{log}' ('start ' + $TaskName); {start} }}; "
        )
        return _run(["-Command", stubs + f"& '{self.root / 'scripts' / name}' {quoted}; exit $LASTEXITCODE"], timeout=120)

    def scheduled(self) -> list[str]:
        log = self.root / "scheduler.log"
        return log.read_text(encoding="utf-8-sig").split("\n")[:-1] if log.is_file() else []

    def start(self, arguments: list[str]) -> subprocess.Popen[bytes]:
        child = subprocess.Popen(arguments, cwd=self.root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        self.children.append(child)
        return child

    def close(self) -> None:
        self.script("stop-stage-windows.ps1", "-TaskName", "Test service")
        for child in self.children:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(child.pid)], capture_output=True, check=False)


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    made = Server(tmp_path / "Media Server")
    yield made
    made.close()


def _task(root: Path) -> str:
    """A running task whose supervisor belongs to ``root``; asked again after a stop, it is not running."""
    return (
        "$script:asked++; $state = 'Running'; if ($script:asked -gt 1) { $state = 'Ready' }; "
        f"return @{{ State = $state; Actions = @(@{{ Arguments = '-File \"{root}\\scripts\\run-stage-supervisor-windows.ps1\"' }}) }}"
    )


def test_a_service_between_two_starts_is_stopped_with_its_task(server: Server) -> None:
    result = server.script("stop-stage-windows.ps1", "-TaskName", "Test service", tasks=_task(server.root))
    assert result.returncode == 0, _text(result)
    assert server.scheduled() == ["stop Test service"]


def test_the_files_people_click_start_and_stop_the_service(server: Server) -> None:
    """The .bat files start the scripts with -File, where a parameter's default cannot use $PSScriptRoot yet."""
    # A task of a name nobody has: the scheduler of this machine is only asked about it.
    for script, said, listens in (("start", "dziala na 127.0.0.1", True), ("stop", "jest zatrzymana", False)):
        file = server.root / "scripts" / f"{script}-stage-windows.bat"
        result = subprocess.run(f'"{file}" -TaskName "No such task of a test"', shell=True, capture_output=True, timeout=120, check=False)
        assert result.returncode == 0 and said in _text(result), _text(result)
        assert _listens(server.port) is listens


def test_the_scripts_answer_in_the_language_of_the_wizard(server: Server, monkeypatch) -> None:
    assert "jest zatrzymana" in _text(server.script("stop-stage-windows.ps1", "-TaskName", "Test service"))
    monkeypatch.setenv("MEDIA_SERVER_LANGUAGE", "en")
    assert "is stopped" in _text(server.script("stop-stage-windows.ps1", "-TaskName", "Test service"))
    for kind in ("start-stage", "stop-stage", "register-stage-task", "register-maintenance-task", "unregister-stage-task", "unregister-maintenance-task"):
        loose = re.findall(r"^\s*(?:throw|Write-Output) (?!\(Say \").*", (SCRIPTS / f"{kind}-windows.ps1").read_text(encoding="ascii"), re.M)
        assert loose == [], kind


def test_the_task_of_another_installation_is_left_running(server: Server, tmp_path: Path) -> None:
    result = server.script("stop-stage-windows.ps1", "-TaskName", "Test service", tasks=_task(tmp_path / "Somebody else"))
    assert result.returncode == 0, _text(result)
    assert server.scheduled() == [], _text(result)


def test_a_supervisor_left_behind_goes_with_its_service(server: Server) -> None:
    supervisor = server.supervise()
    assert _wait(lambda: _listens(server.port)), "usługa próbna nie ruszyła"
    result = server.script("stop-stage-windows.ps1", "-TaskName", "Test service")
    assert result.returncode == 0, _text(result)
    assert supervisor.wait(timeout=10) is not None
    time.sleep(4)  # the supervisor used to bring the service back after three seconds
    assert not _listens(server.port)


def test_somebody_elses_program_on_the_port_is_not_stopped(server: Server) -> None:
    stranger = server.start([sys.executable, "-m", "http.server", str(server.port), "--bind", "127.0.0.1"])
    assert _wait(lambda: _listens(server.port))
    result = server.script("stop-stage-windows.ps1", "-TaskName", "Test service")
    assert result.returncode != 0 and f"Port {server.port}" in _text(result)
    assert stranger.poll() is None and _listens(server.port)


def test_an_installed_server_is_stopped_by_the_script_of_a_newer_package(server: Server) -> None:
    server.start([str(server.root / ".venv" / "Scripts" / "python.exe"), "-m", "media_server",
                  "--config", str(server.config), "serve"])
    assert _wait(lambda: _listens(server.port))
    newer = _run(["-Command", "function Get-ScheduledTask { }; "
                  f"& '{SCRIPTS / 'stop-stage-windows.ps1'}' -TaskName 'Test service' -ProjectRoot '{server.root}'; exit $LASTEXITCODE"], timeout=120)
    assert newer.returncode == 0, _text(newer)
    assert not _listens(server.port)


def test_without_the_right_to_stop_the_task_its_processes_are_stopped(server: Server) -> None:
    server.supervise()
    assert _wait(lambda: _listens(server.port))
    refuse = "function Stop-ScheduledTask { throw 'Access is denied.' }; "
    result = _run(["-Command", "function Get-ScheduledTask { " + _task(server.root) + " }; " + refuse
                   + f"& '{server.root / 'scripts' / 'stop-stage-windows.ps1'}' -TaskName 'Test service'; exit $LASTEXITCODE"], timeout=120)
    assert result.returncode == 0 and "praw administratora" in _text(result)
    assert not _listens(server.port)


@pytest.mark.parametrize("tasks", ["no task", "the task of another folder", "no right to start it"])
def test_the_service_starts_without_a_usable_task(server: Server, tmp_path: Path, tasks: str) -> None:
    owner = {"no task": None, "the task of another folder": tmp_path / "Somebody else", "no right to start it": server.root}[tasks]
    task = "" if owner is None else _task(owner).replace("$state = 'Running'", "$state = 'Ready'")
    result = server.script("start-stage-windows.ps1", "-TaskName", "Test service", tasks=task, start="throw 'Access is denied.'")
    assert result.returncode == 0, _text(result)
    assert _listens(server.port)
    assert server.scheduled() == (["start Test service"] if owner == server.root else [])
    assert "Usluga uruchomiona" in server.supervisor_log.read_text(encoding="utf-8")

    assert server.script("stop-stage-windows.ps1", "-TaskName", "Test service").returncode == 0
    assert not _listens(server.port)


def test_a_service_that_does_not_come_up_leaves_the_reason(server: Server) -> None:
    server.config.write_text('refused = "security.transfer_key"\n' + server.config.read_text(encoding="utf-8"), encoding="utf-8")
    supervisor = server.supervise("-RestartDelaySeconds", "1", "-MaximumRapidFailures", "2")
    assert supervisor.wait(timeout=60) == 1
    log = server.supervisor_log.read_text(encoding="utf-8")
    assert log.count("Usluga zakonczona, kod 1") == 2 and log.count("Błąd: security.transfer_key") == 1, log

    result = server.script("start-stage-windows.ps1", "-TaskName", "Test service", "-WaitSeconds", "5")
    assert result.returncode != 0 and b"security.transfer_key" in result.stdout, _text(result)


def test_the_service_waits_for_an_update_to_end(server: Server) -> None:
    server.marker("stopped")
    server.supervise()
    assert _wait(lambda: server.supervisor_log.is_file() and "Trwa aktualizacja" in server.supervisor_log.read_text(encoding="utf-8"))
    time.sleep(3)
    assert server.commands() == []
    server.marker("running")
    assert _wait(lambda: _listens(server.port))


# -- the periodic run --------------------------------------------------------------------------


def _periodic(server: Server, *arguments: str, database: int | None = None) -> subprocess.CompletedProcess[bytes]:
    if database is not None:
        with server.config.open("a", encoding="utf-8") as config:
            config.write(f'\n[database]\nhost = "127.0.0.1"\nport = {database}\n')
    return _run(["-File", str(server.root / "scripts" / "run-maintenance-windows.ps1"), *arguments], timeout=120)


@pytest.fixture
def database() -> Iterator[int]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        yield int(listener.getsockname()[1])


def test_a_run_waits_for_the_database_and_says_when_it_never_came(server: Server) -> None:
    port = _free_port()
    result = _periodic(server, "-DatabaseWaitSeconds", "2", database=port)
    log = server.run_log.read_text(encoding="utf-8")
    assert result.returncode == 1 and server.commands() == [], _text(result)
    assert log.count(f"baza nie odpowiada na 127.0.0.1:{port}") == 1


def test_a_run_leaves_a_server_being_updated_alone(server: Server, database: int) -> None:
    server.marker("stopped")
    result = _periodic(server, database=database)
    assert result.returncode == 0 and server.commands() == [], _text(result)
    assert "trwa aktualizacja serwera" in server.run_log.read_text(encoding="utf-8")


def test_a_php_that_is_gone_is_an_error_and_the_newest_one_takes_over(server: Server, database: int, tmp_path: Path) -> None:
    versions = tmp_path / "php"
    for name in ("php8.9.1", "php8.10.2"):
        (versions / name).mkdir(parents=True)
        shutil.copyfile(Path(os.environ["SYSTEMROOT"]) / "System32" / "hostname.exe", versions / name / "php.exe")
    result = _periodic(server, "-PhpPath", str(versions / "php8.3.0" / "php.exe"), database=database)
    log = server.run_log.read_text(encoding="utf-8")
    assert result.returncode > 0, _text(result)
    assert "php8.3.0" in log and f"uzyto {versions / 'php8.10.2' / 'php.exe'}" in log
    assert "przeglad nowosci - kod" in log


@pytest.mark.parametrize("name", ["register-stage-task-windows.ps1", "register-maintenance-task-windows.ps1"])
def test_a_task_registered_again_is_stopped_before_it_is_removed(server: Server, name: str) -> None:
    calls = server.root / "calls.log"
    write = f"Add-Content -LiteralPath '{calls}'"
    stubs = "; ".join([
        "function Get-ScheduledTask { @{ State = 'Running' } }",
        f"function Stop-ScheduledTask {{ {write} 'stop' }}",
        f"function Unregister-ScheduledTask {{ [CmdletBinding(SupportsShouldProcess)] param([string] $TaskName) {write} 'remove' }}",
        f"function Register-ScheduledTask {{ {write} 'register' }}",
        *(f"function {cmdlet} {{ }}" for cmdlet in ("New-ScheduledTaskAction", "New-ScheduledTaskTrigger", "New-ScheduledTaskPrincipal", "New-ScheduledTaskSettingsSet")),
    ])
    result = _run(["-Command", f"{stubs}; & '{server.root / 'scripts' / name}' -TaskName 'Test service' -Replace"], timeout=120)
    assert calls.is_file(), _text(result)
    assert calls.read_text(encoding="utf-8-sig").split() == ["stop", "remove", "register"]


def test_the_periodic_task_is_told_where_php_is(server: Server, tmp_path: Path) -> None:
    php = tmp_path / "php.exe"
    php.write_bytes(b"")
    calls = server.root / "calls.log"
    stubs = "; ".join([
        "function Get-ScheduledTask { }",
        f"function New-ScheduledTaskAction {{ [CmdletBinding()] param($Execute, $Argument, $WorkingDirectory) Add-Content -LiteralPath '{calls}' $Argument }}",
        *(f"function {cmdlet} {{ }}" for cmdlet in ("New-ScheduledTaskTrigger", "New-ScheduledTaskPrincipal", "New-ScheduledTaskSettingsSet", "Register-ScheduledTask")),
    ])
    script = server.root / "scripts" / "register-maintenance-task-windows.ps1"
    result = _run(["-Command", f"{stubs}; & '{script}' -TaskName 'Test run' -PhpPath '{php}' -MetadataLimit 5000"], timeout=120)
    assert calls.is_file(), _text(result)
    arguments = calls.read_text(encoding="utf-8-sig")
    assert f'-PhpPath "{php}"' in arguments and "-MetadataLimit 5000" in arguments and f'-ConfigPath "{server.config}"' in arguments
