"""A stand-in Debian machine for the installer's tests, on Windows (Git Bash) and Linux alike.

The installer writes under a directory that stands for ``/`` (``TRYHACKX_SYSROOT``), and the system's commands are stand-ins
(``tests/debian_stubs/system-command.sh``) that answer as a fresh Debian 13 would and write down how they were called. A test reads
the transcript, the commands and the files. Whether Debian itself agrees, only an installation on it shows.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from installer.setup_helper import answers, debian, vpsbundle
from installer.setup_helper import cli as helper_cli

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STUBS = PROJECT_ROOT / "tests" / "debian_stubs"
ENTRY = PROJECT_ROOT / "install-debian.sh"

# Every system command the installer or vps-setup.sh runs, or the real program of this machine would be run.
COMMANDS = (
    "apt-get", "dpkg-query", "systemctl", "a2query", "a2enmod", "a2ensite", "a2dissite", "apache2ctl", "ufw",
    "mariadb", "certbot", "runuser", "curl", "ss", "ip", "df", "getent", "sshd", "who", "php", "ssh-keyscan",
    "ssh-keygen", "ssh", "scp", "chown", "fail2ban-client", "sleep", "hostname", "mariadb-dump", "php8.4",
    "a2enconf", "a2disconf", "nft", "flock",
)
# Calls that change a machine. A dry run must make none of them.
MUTATING = (
    "apt-get", "a2enmod", "a2ensite", "a2dissite", "a2enconf", "a2disconf", "certbot", "runuser -u www-data -- /opt", "chown", "ssh ", "scp ",
    "ufw allow", "ufw delete", "ufw --force", "ufw disable", "systemctl enable", "systemctl restart",
    "systemctl start", "systemctl reload", "systemctl daemon-reload", "systemctl disable", "release-debian.sh",
)

DEBIAN_13 = (
    'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nNAME="Debian GNU/Linux"\nVERSION_ID="13"\n'
    "VERSION_CODENAME=trixie\nID=debian\n"
)


def find_bash() -> str:
    """Git Bash on Windows, bash elsewhere — never the WSL launcher in System32."""
    candidates = []
    found = shutil.which("bash")
    if found:
        candidates.append(Path(found))
    if os.name == "nt":
        git = shutil.which("git")
        if git:
            for parent in Path(git).resolve().parents:
                candidates.append(parent / "bin" / "bash.exe")
        candidates.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe")
    for candidate in candidates:
        if candidate.is_file() and "system32" not in str(candidate).lower():
            return str(candidate)
    pytest.skip("bash nie jest dostępne (na Windows potrzebny jest Git Bash)")


def shell_path(bash: str, path: Path) -> str:
    """A path as bash's own PATH wants it (``/c/Users/…`` under Git Bash)."""
    if os.name != "nt":
        return str(path)
    result = subprocess.run([bash, "-c", 'cygpath -u "$1"', "_", str(path)], capture_output=True, text=True, check=True)
    return result.stdout.strip()


class Machine:
    """One stand-in machine: a root directory, stand-in commands and a record of what was run."""

    def __init__(self, base: Path, *, with_whiptail: bool = False, os_release: str = DEBIAN_13) -> None:
        self.bash = find_bash()
        self.base = base
        self.root = base / "root"
        self.bin = base / "bin"
        self.tmp = base / "tmp"
        self.log = base / "commands.log"
        for folder in (
            self.bin, self.tmp, self.root / "etc/apache2/sites-enabled", self.root / "etc/apache2/sites-available",
            self.root / "run/systemd/system", self.root / "var/log", self.root / "srv/media/music",
            self.root / "srv/media/films", self.root / "srv/media/seriale", self.root / "home/jan/music",
        ):
            folder.mkdir(parents=True, exist_ok=True)
        (self.root / "etc/os-release").write_text(os_release, encoding="utf-8", newline="\n")
        for state in ("sites-enabled", "sites-available"):
            (self.root / "etc/apache2" / state / "000-default.conf").write_text("# Debian default site\n", encoding="utf-8")
        # A media file that must still be there, byte for byte, whatever the installer does.
        (self.root / "srv/media/music/utwor.flac").write_bytes(b"fLaC not really")
        names = [*COMMANDS, *(["whiptail"] if with_whiptail else [])]
        stub = (STUBS / "system-command.sh").read_bytes().replace(b"\r\n", b"\n")
        for name in names:
            target = self.bin / name
            target.write_bytes(stub)
            target.chmod(0o755)
        self.log.write_text("", encoding="utf-8")

    def environment(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = dict(os.environ)
        for name in [key for key in env if key.startswith(("THX_STUB_", "TRYHACKX_"))]:
            del env[name]
        env.update(
            {
                "THX_BIN": shell_path(self.bash, self.bin),
                "TRYHACKX_SYSROOT": self.root.as_posix(),
                "TRYHACKX_VPS_ROOT": self.root.as_posix(),
                "TRYHACKX_ASSUME_ROOT": "1",
                "TRYHACKX_PYTHON": Path(sys.executable).as_posix(),
                "TRYHACKX_INSTALL_PY": (STUBS / "install_stub.py").as_posix(),
                "TRYHACKX_RELEASE_SCRIPT": (STUBS / "release-stub.sh").as_posix(),
                # It stands for a release package unless a test says "clone" or "built-clone".
                "TRYHACKX_SOURCE_LAYOUT": "package",
                "THX_STUB_LOG": self.log.as_posix(),
                "TMPDIR": self.tmp.as_posix(),
                # The tests read Polish sentences.
                "LANG": "pl_PL.UTF-8",
                "PYTHONIOENCODING": "utf-8",
            }
        )
        for name in ("LC_ALL", "LC_MESSAGES", "SSH_CONNECTION", "MSYS_NO_PATHCONV", "MSYS2_ARG_CONV_EXCL"):
            env.pop(name, None)
        env.update(extra or {})
        return env

    def script(
        self, script: Path, *arguments: str, env: dict[str, str] | None = None, stdin: str = "", timeout: int = 300
    ) -> subprocess.CompletedProcess[str]:
        """Run a shell script with the stand-ins in front of everything else on PATH."""
        # PATH is set inside bash: Git Bash puts its own directories in front of whatever it inherits.
        launcher = 'export PATH="$THX_BIN:$PATH"; exec bash "$@"'
        command = [self.bash, "-c", launcher, "_", script.as_posix(), *arguments]
        # In text mode Python on Windows would end every typed line with CR LF.
        result = subprocess.run(
            command, input=stdin.encode("utf-8"), capture_output=True,
            env=self.environment(env), timeout=timeout, check=False, cwd=self.base,
        )
        return subprocess.CompletedProcess(
            command, result.returncode,
            result.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n"),
            result.stderr.decode("utf-8", errors="replace").replace("\r\n", "\n"),
        )

    def install(self, *arguments: str, env: dict[str, str] | None = None, stdin: str = "") -> subprocess.CompletedProcess[str]:
        """Run ``install-debian.sh``."""
        # Git Bash rewrites arguments that look like paths when it starts Python; the installer sees to that itself, vps-setup.sh does not.
        literal = {"MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"}
        return self.script(ENTRY, *arguments, env={**literal, **(env or {})}, stdin=stdin)

    @property
    def commands(self) -> list[str]:
        return [line for line in self.log.read_text(encoding="utf-8").splitlines() if line]

    @property
    def sql(self) -> list[str]:
        """The statements the database client was given on standard input."""
        written = Path(f"{self.log}.sql")
        return written.read_text(encoding="utf-8").splitlines() if written.exists() else []

    def forget_commands(self) -> None:
        self.log.write_text("", encoding="utf-8")
        Path(f"{self.log}.sql").unlink(missing_ok=True)

    def mutations(self) -> list[str]:
        """The recorded calls that would have changed a real machine."""
        return [line for line in self.commands if line.startswith(MUTATING) or " -e " not in line and line.startswith("mariadb")]

    def path(self, absolute: str) -> Path:
        """Where ``/etc/…`` of the stand-in machine really is."""
        return self.root / absolute.lstrip("/")

    def read(self, absolute: str) -> str:
        return self.path(absolute).read_text(encoding="utf-8")

    def digest(self) -> dict[str, str]:
        """Every file under the root with its SHA-256: equal digests mean nothing was written."""
        result = {}
        for file in sorted(self.root.rglob("*")):
            if file.is_file():
                result[file.relative_to(self.root).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
        return result

    def position(self, fragment: str) -> int:
        """Index of the first recorded command containing ``fragment`` (the test fails when there is none)."""
        for index, line in enumerate(self.commands):
            if fragment in line:
                return index
        raise AssertionError(f"polecenie zawierające {fragment!r} nie zostało wykonane:\n" + "\n".join(self.commands))


# -- shared by the test files of the installer --------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
INSTALLER = PROJECT_ROOT / "installer"
EXAMPLES = INSTALLER / "debian" / "examples"
VPS_TEMPLATES = INSTALLER / "templates" / "vps"


def _normalise(raw: dict, **options: object) -> tuple[dict, list[str]]:
    result, problems = answers.normalise(raw, forbidden_folders=debian.FORBIDDEN_FOLDERS, **options)  # type: ignore[arg-type]
    return result, [entry["code"] for entry in problems]


def _openssl(machine: Machine, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [machine.bash, "-c", 'exec openssl "$@"', "_", *arguments], capture_output=True, text=True, check=False,
        env={**machine.environment()}, cwd=machine.base,
    )


def _make_certificate(machine: Machine, name: str, config: str) -> Path:
    folder = machine.base / "certificates"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.cnf").write_text(config, encoding="ascii", newline="\n")
    made = _openssl(
        machine, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-sha256",
        "-days", "3650", "-config", (folder / f"{name}.cnf").as_posix(), "-keyout", (folder / f"{name}.key").as_posix(),
        "-out", (folder / f"{name}.crt").as_posix(),
    )
    if made.returncode != 0:
        pytest.skip(f"openssl nie jest dostępny albo odmówił: {made.stderr.strip()[:200]}")
    return folder / f"{name}.crt"


MACHINE = {"lan_cidrs": ["192.168.1.20/24"], "lan_address": "192.168.1.20", "ssh_ports": ["22"], "ssh_client": "192.168.1.5",
           "ufw_active": "0", "has_build": "1", "https_sites": [], "listeners": ["445/tcp"]}


def _plan(access: dict, environment: dict | None = None, **sections: dict) -> tuple[dict, list[str], list[str]]:
    raw = {"flow": "install", "access": access, "folders": [{"path": "/srv/media/films", "kind": "movies"}],
           "admin": {"username": "jan", "password_file": "/root/haslo"}, **sections}
    answer = helper_cli.run("debian-plan", {"answers": raw, "env": {**MACHINE, **(environment or {})}})
    assert answer["ok"], answer
    return answer["plan"], [entry["code"] for entry in answer["problems"]], [entry["code"] for entry in answer["warnings"]]


VPS_ACCESS = {"mode": "vps", "host_name": "media.example.org", "vps_addresses": ["203.0.113.10"], "home_address": "198.51.100.7"}
NFT_DOCKER = """table ip nat {
	chain DOCKER {
		iifname "docker0" counter packets 0 bytes 0 return
		iifname != "docker0" tcp dport 8080 counter packets 0 bytes 0 dnat to 172.17.0.2:80
	}

	chain PREROUTING {
		type nat hook prerouting priority dstnat; policy accept;
		fib daddr type local counter packets 9 bytes 540 jump DOCKER
	}
}
table ip raw {
	chain PREROUTING {
		type filter hook prerouting priority raw; policy accept;
		iifname != "docker0" ip daddr 172.17.0.2 counter packets 0 bytes 0 drop
	}
}
table ip filter {
	chain DOCKER-USER {
		counter packets 0 bytes 0 return
	}

	chain FORWARD {
		type filter hook forward priority filter; policy drop;
		counter packets 0 bytes 0 jump DOCKER-USER
	}
}"""


def _bundle(certificate: str, platform: str = "debian", **overrides: object) -> dict[str, str]:
    options: dict[str, object] = {
        "host_name": "media.example.org", "home_address": "198.51.100.7", "vps_addresses": ["203.0.113.10"],
        "lan_address": "192.168.1.20", "bundle_dir": debian.BUNDLE_DIR, "certificate_pem": certificate,
        "certificate_not_after": "2036-11-10", "generated": "2026-11-12", "platform": platform,
        "acme_email": "admin@example.org", "acme_agree": True,
    }
    options.update(overrides)
    return vpsbundle.render_bundle(VPS_TEMPLATES, vpsbundle.build_values(**options), certificate)  # type: ignore[arg-type]


def _setup_script(machine: Machine, certificate_pem: str, **overrides: object) -> Path:
    files = _bundle(certificate_pem, **overrides)
    vpsbundle.write_bundle(machine.base / "bundle", files)
    return machine.base / "bundle" / "vps-setup.sh"


def _real_certificate(machine: Machine, name: str = "origin") -> str:
    return _make_certificate(machine, name, debian.certificate_config("origin")).read_text(encoding="ascii")


PASSWORD = "stand-in-administrator-password"
ANSWERS = {
    "S": EXAMPLES / "answers-standalone.toml",
    "P": EXAMPLES / "answers-private-vps.toml",
    "D": EXAMPLES / "answers-lan.toml",
    "C": EXAMPLES / "answers-localhost.toml",
}


def _answers(machine: Machine, name: str, text: str) -> str:
    path = machine.base / name
    path.write_text(text, encoding="utf-8", newline="\n")
    return path.as_posix()


NFT_OWN_RULES = ("table inet thx_fw {\n\tchain input {\n\t\ttype filter hook input priority filter; policy drop;\n"
                 "\t\tct state established,related accept\n\t\tudp dport 6969 accept\n\t}\n}")
NFT_STOCK = ("table inet filter {\n\tchain input {\n\t\ttype filter hook input priority filter;\n\t}\n"
             "\tchain forward {\n\t\ttype filter hook forward priority filter;\n\t}\n"
             "\tchain output {\n\t\ttype filter hook output priority filter;\n\t}\n}")
NFT_FAIL2BAN = ("table inet f2b-table {\n\tset addr-set-sshd {\n\t\ttype ipv4_addr\n\t\telements = { 198.51.100.9 }\n\t}\n"
                "\tchain f2b-chain {\n\t\ttype filter hook input priority filter - 1; policy accept;\n"
                "\t\ttcp dport 22 ip saddr @addr-set-sshd reject\n\t}\n}")


def _said(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr
