"""What the bridge says while the wizard replaces the program under it (config/installer.update.json)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from php_runner import PHP_INTEGRATION, run_php

BRIDGE = PHP_INTEGRATION / "stage" / "bridge.php"


@pytest.fixture
def ask(tmp_path: Path):
    # Only the entry point: an update in progress may have replaced no other file yet.
    stage = tmp_path / "integrations" / "php" / "stage"
    stage.mkdir(parents=True)
    shutil.copyfile(BRIDGE, stage / "bridge.php")
    marker = tmp_path / "config" / "installer.update.json"
    marker.parent.mkdir()

    def answer(content: str | None) -> tuple[int | None, str]:
        if content is not None:
            marker.write_text(content, encoding="utf-8")
        code = (
            "register_shutdown_function(static function (): void { fwrite(STDERR, 'status=' . http_response_code()); });"
            "require $argv[1];"
        )
        result = run_php("-r", code, str(stage / "bridge.php"))
        status = result.stderr.rpartition("status=")[2]
        return int(status) if status.isdigit() else None, result.stdout

    return answer


@pytest.mark.parametrize("content", ['{"from": "1.0.0", "copied": true, "site_open": false}', "{}", "half a fi"])
def test_an_update_in_progress_is_said_in_words(ask, content: str) -> None:
    status, body = ask(content)
    assert status == 503
    assert json.loads(body) == {"error": "updating", "message": "Trwa aktualizacja serwera. Spróbuj za kilka minut."}


@pytest.mark.parametrize("content", [None, '{"copied": true, "site_open": true}'])
def test_the_notice_is_only_for_the_time_of_the_change(ask, content: str | None) -> None:
    _status, body = ask(content)
    assert "aktualizacja serwera" not in body
