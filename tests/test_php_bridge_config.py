from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest
from php_runner import PHP_INTEGRATION, php

PROJECT_ROOT = PHP_INTEGRATION.parents[1]


def _load(config: Path, **more: bool):
    return php("out(BridgeConfigLoader::load($data['config']));", config=str(config), **more)


def test_toml_is_mapped_to_php_bridge_config(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text(
        '[security]\ntransfer_key = "' + "A" * 43 + '"\n\n'
        '[database]\nhost = "127.0.0.1"\nport = 3306\n'
        'name = "media_server_stage"\nuser = "media"\npassword = "secret"\n',
        encoding="utf-8",
    )

    loaded = _load(config)
    assert loaded["database"] == {
        "dsn": "mysql:host=127.0.0.1;port=3306;dbname=media_server_stage;charset=utf8mb4",
        "user": "media",
        "password": "secret",
    }
    assert loaded["transfer"] == {
        "key": "A" * 43,
        "base_url": "/media-transfer",
        "internal_url": "http://127.0.0.1:8765",
    }
    # A cookie of our own: a session here cannot be handed to anything else on the host, such as a portal in the same DocumentRoot.
    assert Path(loaded["session"].pop("path")) == PROJECT_ROOT / "runtime" / "sessions"
    assert loaded["session"] == {"name": "TRYHACKXSESSID", "require_https": True}


def test_the_folder_of_the_sessions_is_named_from_the_program_or_outright(tmp_path: Path) -> None:
    root = PROJECT_ROOT.as_posix()
    outright = (tmp_path / "sesje").as_posix()
    for given, meant in (("runtime/other", f"{root}/runtime/other"), (outright, outright)):
        config = tmp_path / "config.toml"
        config.write_text(
            f'[security]\ntransfer_key = "{"A" * 43}"\n\n[session]\npath = "{given}"\n\n'
            '[database]\nhost = "127.0.0.1"\nport = 3306\nname = "x"\nuser = "media"\npassword = "secret"\n', encoding="utf-8")
        assert _load(config)["session"]["path"].replace("\\", "/") == meant


def test_a_file_saved_by_powershell_or_notepad_is_read_like_on_the_other_side(tmp_path: Path) -> None:
    text = ('[security]\ntransfer_key = "' + "A" * 43 + '"\n[database]\nhost = "127.0.0.1"\nport = 3306\nname = "x"\nuser = "media"\n'
            'password = "żółw"\n[mail]\nsecurity = "SSL"\n')
    config = tmp_path / "config.toml"
    config.write_text(text, encoding="utf-8-sig")
    loaded = _load(config)
    assert loaded["database"]["password"] == "żółw" and loaded["mail"]["security"] == "tls"
    config.write_bytes(text.encode("cp1250"))
    assert "UTF-8" in _load(config, fails=True)


def test_names_with_polish_letters_reach_the_bridge_whole(tmp_path: Path) -> None:
    config = tmp_path / "ustawienia żółte.toml"
    config.write_text('[security]\ntransfer_key = "' + "A" * 43 + '"\n[database]\nhost = "127.0.0.1"\nport = 3306\nname = "x"\nuser = "media"\npassword = "gęś"\n'
                      '[mail]\nfrom_name = "Zażółć gęślą"\n[session]\npath = "E:/Muzyka żółta/sesje"\n', encoding="utf-8")
    loaded = _load(config)
    assert (loaded["database"]["password"], loaded["mail"]["from_name"]) == ("gęś", "Zażółć gęślą")
    assert loaded["session"]["path"].replace("\\", "/").endswith("/Muzyka żółta/sesje")


def _parse(source: str, **more: bool):
    return php("out(BridgeConfigLoader::parseToml($data['source']));", source=source, **more)


def test_toml_comments_and_types_match_python_tomllib() -> None:
    source = (
        "# komentarz z nawiasami (parse_ini_file odrzucał cały plik)\n"
        "[server]\n"
        "port = 8765 # komentarz w linii\n"
        "allow_remote_bind = false\n"
        "\n"
        "[security]\n"
        'transfer_key = "abc\\"def#nie-komentarz" # prawdziwy komentarz\n'
        "\n"
        "[roots.movies]\n"
        'path = "E:\\\\Filmy Video"\n'
        "\n"
        "[roots.music]\n"
        "path = 'E:\\Muzyka'\n"
        "\n"
        "[mail]\n"
        "port = 2_525\n"
        'from_name = "Zażółć \\u00e9"\n'
        "ratio = 1.5\n"
        "hex = 0x1F\n"
        "negative = -7\n"
        "[deep]\n"
        "a.b = 1\n"
        'a."c d" = 2\n'
    )

    assert _parse(source) == tomllib.loads(source)


@pytest.mark.parametrize(
    "source",
    [
        "a = [1, 2]",
        "a = {b = 1}",
        'a = """multi"""',
        "[[arr]]\nx = 1",
        "[t]\nx = 1\n[t]\ny = 2",
        "x = 1\nx = 2",
        "a.b = 1\na = 2",
        "a = 2026-01-01",
        'a = "unterminated',
        "= 1",
        'a = "x" y',
        'a = "bad \\q escape"',
    ],
)
def test_toml_parser_rejects_unsupported_or_invalid_syntax(source: str) -> None:
    assert "RuntimeException" in _parse(source, fails=True)


def test_the_example_reads_the_same_on_both_sides_and_names_every_key_of_the_bridge(tmp_path: Path) -> None:
    example = (PROJECT_ROOT / "config" / "config.example.toml").read_text(encoding="utf-8")
    assert _parse(example) == tomllib.loads(example)
    config = tmp_path / "config.toml"
    config.write_text(re.sub(r'(?m)^transfer_key = .*$', f'transfer_key = "{"A" * 43}"', example), encoding="utf-8")
    written = tomllib.loads(re.sub(r"^# ?(?=\[|[a-z_]+ = )", "", example, flags=re.M))
    # The bridge puts "transfer" together by itself, and these three.
    own = {"dsn", "unreadable", "require_https"}
    for section, values in _load(config).items():
        assert section == "transfer" or set(values) - own <= set(written.get(section, {})), section


def test_optional_sections_share_defaults_across_toml_and_php(tmp_path: Path) -> None:
    toml_config = tmp_path / "config.toml"
    toml_config.write_text(
        '[security]\ntransfer_key = "' + "A" * 43 + '"\n\n'
        '[database]\nhost = "127.0.0.1"\nport = 3306\n'
        'name = "media_server_stage"\nuser = "media"\npassword = "secret"\n'
        '[mail]\nport = 2525\nfrom_name = "Stage"\n',
        encoding="utf-8",
    )
    php_config = tmp_path / "config.php"
    php_config.write_text(
        "<?php return ['database' => ['dsn' => 'mysql:host=127.0.0.1;port=3306;dbname=x;charset=utf8mb4',"
        " 'user' => 'media', 'password' => 'secret'], 'transfer' => ['key' => '"
        + "A" * 43
        + "', 'base_url' => '/media-transfer', 'internal_url' => 'http://127.0.0.1:8765'],"
        " 'session' => ['name' => 'TRYHACKXSESSID', 'require_https' => true]];",
        encoding="utf-8",
    )

    toml_loaded, php_loaded = _load(toml_config), _load(php_config)
    assert toml_loaded["mail"]["port"] == 2525
    assert toml_loaded["mail"]["from_name"] == "Stage"
    assert toml_loaded["mail"]["security"] == "starttls"
    assert php_loaded["mail"]["port"] == 587
    assert php_loaded["mail"]["from_address"] == "no-reply@localhost"
    # Both formats fall back to the same on-disk spool so activation works without SMTP.
    assert toml_loaded["mail"]["spool_path"] == php_loaded["mail"]["spool_path"]
    assert toml_loaded["mail"]["spool_path"].replace("\\", "/").endswith("/logs/mail")
    # The root: where the frontend is built to stand unless somebody asks for a
    # subdirectory. A default pointing anywhere else sends activation links to a
    # path the server does not serve.
    assert toml_loaded["app"] == php_loaded["app"] == {"base_url": "/"}


def _minimal_toml(tmp_path: Path, extra: str) -> Path:
    config = tmp_path / "config.toml"
    config.write_text(
        '[security]\ntransfer_key = "' + "A" * 43 + '"\n\n'
        '[database]\nhost = "127.0.0.1"\nport = 3306\n'
        'name = "media_server"\nuser = "media"\npassword = "secret"\n' + extra,
        encoding="utf-8",
    )
    return config


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        # Nothing to go on: the mailer keeps its old guess from the request.
        ("", None),
        ('[app]\nbase_url = "/"\n', None),
        # The public name the operator chose, also for the CLI digest, which has no request.
        ('[app]\nbase_url = "https://Media.Example.org:8443/app/"\n', "media.example.org"),
        ('[app]\nbase_url = "https://192.0.2.7/"\n', "[192.0.2.7]"),
        # An explicit name wins over the derived one.
        (
            '[mail]\nhelo_name = "relay.example.net"\n[app]\nbase_url = "https://media.example.org/"\n',
            "relay.example.net",
        ),
    ],
)
def test_helo_name_is_configured_or_taken_from_base_url(tmp_path: Path, extra: str, expected: str | None) -> None:
    assert _load(_minimal_toml(tmp_path, extra))["mail"]["helo_name"] == expected


@pytest.mark.parametrize("name", ["bad name", "host;rm", "-leading.example", "a..b"])
def test_invalid_helo_name_is_rejected(tmp_path: Path, name: str) -> None:
    assert "helo_name" in _load(_minimal_toml(tmp_path, f'[mail]\nhelo_name = "{name}"\n'), fails=True)


@pytest.mark.parametrize("host", ["127.0.0.1;charset=latin1", "localhost;unix_socket=x"])
def test_toml_rejects_dsn_injection(tmp_path: Path, host: str) -> None:
    config = tmp_path / "config.toml"
    config.write_text(
        '[security]\ntransfer_key = "' + "A" * 43 + '"\n\n'
        f'[database]\nhost = "{host}"\nport = 3306\n'
        'name = "media_server"\nuser = "media"\npassword = "secret"\n',
        encoding="utf-8",
    )

    failure = _load(config, fails=True)
    assert "RuntimeException" in failure
    assert "BridgeConfigLoader.php" in failure
