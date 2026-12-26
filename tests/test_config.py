from __future__ import annotations

import base64
from pathlib import Path

import pytest

from media_server import cli
from media_server import config as config_module
from media_server.config import ConfigError, load_config

KEY = base64.urlsafe_b64encode(bytes(range(32))).rstrip(b"=").decode("ascii")


def _write(tmp_path: Path, body: str, media_root: Path) -> Path:
    path = tmp_path / "config.local.toml"
    path.write_text(
        "[security]\n"
        f'transfer_key = "{KEY}"\n'
        "[database]\n"
        'name = "media_server"\n'
        'user = "media"\n'
        'password = "secret"\n'
        f"{body}\n"
        "[roots.music]\n"
        f"path = {str(media_root)!r}\n".replace("'", '"'),
        encoding="utf-8",
    )
    return path


def test_relative_project_paths_resolve_against_project_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project_root = tmp_path / "project"
    (project_root / "runtime").mkdir(parents=True)
    monkeypatch.setattr(config_module, "PROJECT_ROOT", project_root)
    media = tmp_path / "media"
    media.mkdir()

    loaded = load_config(
        _write(
            tmp_path,
            "[thumbnails]\n"
            'cache_path = "runtime/thumbnails"\n'
            "[stereo]\n"
            'ffmpeg_path = "runtime/ffmpeg/bin/ffmpeg.exe"\n'
            'subtitle_cache_path = "runtime/subtitles"\n',
            media,
        )
    )

    assert loaded.thumbnails.cache_path == (project_root / "runtime" / "thumbnails").resolve()
    assert loaded.stereo.subtitle_cache_path == (project_root / "runtime" / "subtitles").resolve()
    assert loaded.stereo.ffmpeg_path == str((project_root / "runtime" / "ffmpeg" / "bin" / "ffmpeg.exe").resolve())
    assert loaded.roots["music"] == media


def test_absolute_paths_and_bare_ffmpeg_name_are_kept(tmp_path: Path) -> None:
    media = tmp_path / "media"
    media.mkdir()
    cache = tmp_path / "cache"

    loaded = load_config(
        _write(
            tmp_path,
            "[thumbnails]\n"
            f'cache_path = "{cache.as_posix()}"\n'
            "[stereo]\n"
            'ffmpeg_path = "ffmpeg"\n',
            media,
        )
    )

    assert loaded.thumbnails.cache_path == cache
    assert loaded.stereo.ffmpeg_path == "ffmpeg"
    assert loaded.stereo.subtitle_cache_path is None


def test_media_roots_must_stay_absolute(tmp_path: Path) -> None:
    path = tmp_path / "config.local.toml"
    path.write_text(
        f'[security]\ntransfer_key = "{KEY}"\n[database]\nuser = "m"\n[roots.music]\npath = "media/music"\n',
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="roots.music.path"):
        load_config(path)


def test_environment_overrides_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    media = tmp_path / "media"
    media.mkdir()
    other_key = base64.urlsafe_b64encode(bytes(range(32, 64))).rstrip(b"=").decode("ascii")
    monkeypatch.setenv("MEDIA_SERVER_DB_PASSWORD", "from-env")
    monkeypatch.setenv("MEDIA_SERVER_TRANSFER_KEY", other_key)

    loaded = load_config(_write(tmp_path, "", media))

    assert loaded.database.password == "from-env"
    assert loaded.security.transfer_key == bytes(range(32, 64))


def test_settings_nothing_reads_any_more_are_named_and_change_nothing(tmp_path: Path) -> None:
    """Every file written before 1.2.0 has them, with numbers that would refuse a film's ticket today."""
    media = tmp_path / "media"
    media.mkdir()
    path = _write(tmp_path, "[transfer]\nmax_archive_entries = 5\nchunk_size_kib = 256", media)
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("[security]\n", "[security]\nmax_token_ttl_seconds = 60\nmax_token_bytes = 1\n"), encoding="utf-8")
    loaded = load_config(path)
    assert loaded.retired == ("[security] max_token_ttl_seconds", "[security] max_token_bytes", "[transfer] max_archive_entries")
    assert loaded.transfer.chunk_size == 256 * 1024
    plain = tmp_path / "plain"
    plain.mkdir()
    assert load_config(_write(plain, "", media)).retired == ()


def test_the_example_names_no_retired_setting() -> None:
    example = (Path(__file__).resolve().parents[1] / "config" / "config.example.toml").read_text(encoding="utf-8")
    assert not any(name in example for name in ("max_token_ttl_seconds", "max_token_bytes", "max_archive_entries"))


def test_remote_bind_requires_explicit_opt_in(tmp_path: Path) -> None:
    media = tmp_path / "media"
    media.mkdir()

    with pytest.raises(ConfigError, match="allow_remote_bind"):
        load_config(_write(tmp_path, '[server]\nhost = "0.0.0.0"\n', media))


def test_placeholder_transfer_key_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.local.toml"
    path.write_text(
        '[security]\ntransfer_key = "GENERATE_WITH_INSTALLER"\n[database]\nuser = "m"\n'
        f'[roots.music]\npath = "{tmp_path.as_posix()}"\n',
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="transfer"):
        load_config(path)


# -- slips in the file ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ('[transfer]\nqueue_timeout_seconds = "10 s"', "transfer.queue_timeout_seconds musi być liczbą, bez jednostki i cudzysłowu (linia 8)"),
        ('[server]\nhost = "0.0.0.0"\nallow_remote_bind = "false"', "server.allow_remote_bind musi być słowem true albo false, bez cudzysłowu (linia 9)"),
        ('[thumbnails]\ncache_path = ["a", "b"]', "thumbnails.cache_path musi być ścieżką w cudzysłowie (linia 8)"),
        ("[server]\nport = true", "server.port musi być liczbą całkowitą, bez jednostki i cudzysłowu (linia 8)"),
        ("[server]\nport = 80.5", "server.port musi być liczbą całkowitą, bez jednostki i cudzysłowu (linia 8)"),
        ("[stereo]\nbitrate_kbps = 9000", "stereo.bitrate_kbps musi mieścić się w zakresie 64..512 (linia 8)"),
        ('[server]\nhost = ["127.0.0.1"]', "server.host musi być tekstem w cudzysłowie (linia 8)"),
        ('server = "x"', "Sekcja [server] musi być tabelą TOML"),
    ],
)
def test_a_slip_is_named_with_its_line(tmp_path: Path, body: str, said: str) -> None:
    """They were an error of a codec, a traceback, or, for "false" in quotes, a service open to the whole network."""
    path = _write(tmp_path, body, tmp_path)
    if body.startswith("server ="):
        path.write_text(body + "\n" + path.read_text(encoding="utf-8").replace(body, ""), encoding="utf-8")
    with pytest.raises(ConfigError) as refused:
        load_config(path)
    assert str(refused.value) == said


def test_a_file_saved_by_notepad_or_powershell_is_read_or_refused_in_plain_words(tmp_path: Path) -> None:
    path = _write(tmp_path, "", tmp_path)
    text = path.read_text(encoding="utf-8")
    path.write_text(text, encoding="utf-8-sig")
    assert load_config(path).database.name == "media_server"
    path.write_bytes(text.replace('name = "media_server"', 'name = "media_server" # główna').encode("cp1250"))
    with pytest.raises(ConfigError, match=r"nie jest zapisany jako UTF-8 \(linia 4\)"):
        load_config(path)


def test_what_only_the_bridge_reads_is_checked_too(tmp_path: Path) -> None:
    fine = '[mail]\nsecurity = "SSL"\nport = 465\n[proxy]\ntrusted = "203.0.113.10/32, 2001:db8::1 [::1]"\n[app]\nbase_url = "https://media.example.org/"'
    loaded = load_config(_write(tmp_path, fine, tmp_path))
    assert (loaded.bridge_errors, loaded.bridge_warnings) == ((), ())

    wrong = ('[mail]\nsecurity = "szyfrowane"\nport = "587 "\n[proxy]\ntrusted = "203.0.113.l0, 10.0.0.0/8"\n[session]\nname = "moja sesja"\nrequire_https = "false"\n'
             '[app]\nbase_url = "media.example.org"')
    loaded = load_config(_write(tmp_path, wrong, tmp_path))
    assert loaded.bridge_errors == ("session.name może mieć tylko litery i cyfry i zaczyna się od litery (linia 13)",)
    assert [warning.split(" ", 1)[0] for warning in loaded.bridge_warnings] == ["session.require_https", "mail.security", "app.base_url", "proxy.trusted"]
    assert "203.0.113.l0, 10.0.0.0/8" in loaded.bridge_warnings[-1]


def test_check_says_it_and_refuses_only_what_would_stop_the_site(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_long_paths_allowed", lambda: False)
    path = _write(tmp_path, '[mail]\nsecurity = "szyfrowane"', tmp_path)
    assert cli.main(["--config", str(path), "check"]) == 0
    said = capsys.readouterr().err
    assert "Uwaga: mail.security ma nieznaną wartość" in said and "LongPathsEnabled 1" in said
    path = _write(tmp_path, '[session]\nname = "moja sesja"', tmp_path)
    assert cli.main(["--config", str(path), "check"]) == 2
    assert "Błąd: session.name" in capsys.readouterr().err
