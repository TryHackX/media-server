"""The one way the tests run PHP: what it complains of is on stderr, where it fails the test, and never in the log of the machine's own PHP."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, NoReturn

import pytest

PHP_INTEGRATION = Path(__file__).resolve().parents[1] / "integrations" / "php"

# The classes are loaded by name, `$data` is what the test handed over, and `out()` is the answer.
_HEAD = r"""<?php
declare(strict_types=1);
use TryHackX\Media\Integration\{CLASSES};
require $_SERVER['argv'][1] . '/autoload.php';
$data = json_decode((string) file_get_contents(__DIR__ . '/data.json'), true, 512, JSON_THROW_ON_ERROR);
function out(mixed $value): void {
    echo json_encode($value, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRESERVE_ZERO_FRACTION);
}
"""
_CLASSES = ", ".join(sorted(name for path in PHP_INTEGRATION.glob("*.php")
                            for name in re.findall(r"^(?:final |abstract )?class (\w+)", path.read_text(encoding="utf-8"), re.M)))


def unavailable(reason: str) -> NoReturn:
    """Skip what this machine cannot run, or fail it where everything is promised to be there."""
    if os.environ.get("MEDIA_SERVER_TEST_DB_REQUIRED") == "1":
        pytest.fail(reason, pytrace=False)
    pytest.skip(reason)


def php_binary() -> str:
    php = shutil.which("php")
    if php is None:
        unavailable("PHP nie jest dostępne w PATH")
    return php


def run_php(*arguments: str, error_log: Path | None = None, **options: Any) -> subprocess.CompletedProcess[str]:
    """PHP by itself, for what is not a snippet. ``error_log`` keeps apart what the code reports on purpose; without it that is on stderr too."""
    logged = ["-d", "log_errors=1", "-d", f"error_log={error_log}"] if error_log else ["-d", "log_errors=0", "-d", "error_log="]
    return subprocess.run([php_binary(), "-d", "display_errors=stderr", "-d", "error_reporting=-1", *logged, *arguments],
                          **{"capture_output": True, "text": True, "encoding": "utf-8", "timeout": 60, **options})


def php(code: str, *, fails: bool = False, needs: str = "", **data: Any) -> Any:
    """What ``code`` hands to ``out()``; ``data`` is in ``$data``. With ``fails`` it has to break, and the answer is what PHP said of it.

    ``needs`` names an extension this PHP may lack; the test is left out then.
    """
    with tempfile.TemporaryDirectory(prefix="php-żółty-") as folder:
        script = Path(folder, "case.php")
        missing = f"if (!extension_loaded('{needs}')) {{ exit('no extension'); }}\n" if needs else ""
        script.write_text(_HEAD.replace("CLASSES", _CLASSES) + missing + code, encoding="utf-8")
        script.with_name("data.json").write_text(json.dumps(data), encoding="utf-8")
        ran = run_php(str(script), str(PHP_INTEGRATION))
    if ran.stdout == "no extension":
        unavailable(f"ten PHP nie ma rozszerzenia {needs}")
    if fails:
        assert ran.returncode != 0, f"PHP was to refuse, and said:\n{ran.stdout[-2000:]}"
        return ran.stdout + ran.stderr
    assert ran.returncode == 0 and ran.stderr == "", f"PHP failed ({ran.returncode}):\n{ran.stdout[-2000:]}\n{ran.stderr[-4000:]}"
    return json.loads(ran.stdout)
