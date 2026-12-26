"""The database of the Debian installer, the files it marks as its own and the record of an installation."""
from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest
from debian_harness import PROJECT_ROOT, _normalise

from installer.setup_helper import cli as helper_cli
from installer.setup_helper import debian, flat
from scripts import install

# -- the database -----------------------------------------------------------------------------


def test_the_database_gets_one_account_for_data_and_one_for_the_schema() -> None:
    sql = debian.database_sql(name="media_server", user="media_server", password="app-secret-value",
                              ddl_user="media_server_ddl", ddl_password="ddl-secret-value")
    statements = [line for line in sql.splitlines() if line]
    assert statements[0] == "CREATE DATABASE IF NOT EXISTS `media_server` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
    for origin in ("localhost", "127.0.0.1"):
        # A bare "_" would stand for any character and let both accounts into media-server too.
        assert rf"GRANT SELECT, INSERT, UPDATE, DELETE ON `media\_server`.* TO 'media_server'@'{origin}';" in statements
        assert rf"GRANT ALL PRIVILEGES ON `media\_server`.* TO 'media_server_ddl'@'{origin}';" in statements
        assert f"CREATE USER IF NOT EXISTS 'media_server'@'{origin}' IDENTIFIED BY 'app-secret-value';" in statements
    # The application's account can never change the schema, and nothing is granted beyond this one database.
    app_grants = [line for line in statements if line.startswith("GRANT") and "'media_server'@" in line]
    assert all("ALL PRIVILEGES" not in line and "*.*" not in line for line in app_grants) and len(app_grants) == 2
    assert "*.*" not in sql and "WITH GRANT OPTION" not in sql
    # A second run is harmless, and re-states the passwords the configuration holds.
    assert sql.count("IF NOT EXISTS") == 5 and sql.count("ALTER USER") == 4


def test_rights_move_to_the_exact_name_and_back() -> None:
    names = {"name": "media_server", "user": "media_server", "ddl_user": "media_server_ddl"}
    moved = debian.rights_sql(**names).splitlines()
    assert [line.split()[0] for line in moved] == ["GRANT"] * 4 + ["REVOKE"] * 4, "najpierw nowe prawo, potem odebranie starego"
    assert all(r"`media\_server`" in line for line in moved[:4]) and all("`media_server`" in line for line in moved[4:])
    back = debian.rights_sql(**names, back=True).splitlines()
    assert all("`media_server`" in line for line in back[:4]) and all(r"`media\_server`" in line for line in back[4:])
    # MySQL with partial_revokes reads the name letter by letter.
    literal = debian.database_sql(**names, password="p" * 20, ddl_password="q" * 20, literal=True)
    assert "ON `media_server`.*" in literal and "\\_" not in literal


def test_an_account_of_the_database_server_is_never_changed_or_dropped() -> None:
    created = debian.database_sql(name="m", user="root", password="p" * 20, ddl_user="root_ddl", ddl_password="q" * 20)
    assert "'root'@" not in created and "'root_ddl'@" in created
    dropped = debian.drop_sql(name="m", user="root", ddl_user="root_ddl")
    assert "'root'@" not in dropped and dropped.count("DROP USER") == 2
    assert "'u'@" not in debian.drop_sql(name="m", user="u", ddl_user="u_ddl", keep_user=True)
    base = {"access": {"mode": "local"}, "folders": [{"path": "/srv/media/muzyka", "kind": "music"}], "admin": {"username": "jan"}}
    for database, code in (({"user": "Root"}, "answers.db_account"), ({"name": "mysql"}, "answers.db_system"), ({"name": "phpmyadmin"}, "answers.db_system")):
        assert _normalise({**base, "database": database}, password_in_environment=True)[1] == [code]
        # What runs under such a name already can still be changed.
        assert _normalise({**base, "flow": "folders", "database": database}, password_in_environment=True)[1] == []


def test_names_and_passwords_cannot_break_out_of_the_statements() -> None:
    quoted = debian.database_sql(name="m", user="u", password="it's a \\ pass", ddl_user="u_ddl", ddl_password="x" * 20)
    assert "IDENTIFIED BY 'it''s a \\\\ pass';" in quoted
    for bad in ({"name": "media;drop"}, {"user": "me`"}, {"ddl_user": "a b"}):
        options = {"name": "m", "user": "u", "password": "p" * 20, "ddl_user": "u_ddl", "ddl_password": "q" * 20, **bad}
        with pytest.raises(ValueError, match="Nazwy"):
            debian.database_sql(**options)
    with pytest.raises(ValueError, match="bez hasła"):
        debian.database_sql(name="m", user="u", password="", ddl_user="u_ddl", ddl_password="x")
    dropped = debian.drop_sql(name="media_server", user="media_server", ddl_user="media_server_ddl")
    assert dropped.splitlines()[0] == "DROP DATABASE IF EXISTS `media_server`;" and dropped.count("DROP USER IF EXISTS") == 4


def _generated_config(tmp_path: Path, **overrides: object) -> str:
    """A configuration exactly as ``scripts/install.py`` writes it."""
    import argparse

    args = argparse.Namespace(port=8765, db_host="127.0.0.1", db_port=3306, db_name="media_server",
                              db_user="media_server", ffmpeg_path="ffmpeg", base_url=None, proxy_trusted=None, no_title_lookup=False)
    for key, value in overrides.items():
        setattr(args, key, value)
    return install._build_config(args, {"muzyka": tmp_path / "muzyka"}, "application-secret-value",
                                 tmp_path / "runtime" / "thumbnails", tmp_path / "runtime" / "subtitles")


def test_the_migration_configuration_is_the_services_own_with_one_account_swapped(tmp_path: Path) -> None:
    config = _generated_config(tmp_path, base_url="https://media.example.org/") + '\n[mail]\nhost = "smtp.example.org"\n'
    text, fresh = debian.migrate_config_text(config, previous_text=None, new_password=lambda: "schema-secret-value")
    assert fresh is True and text.startswith(debian.MARKER_LINE + "\n")
    before, after = tomllib.loads(config), tomllib.loads(text)
    assert after["database"] == {**before["database"], "user": "media_server_ddl", "password": "schema-secret-value"}
    assert {k: v for k, v in after.items() if k != "database"} == {k: v for k, v in before.items() if k != "database"}
    # A second run keeps the password: the database server is not touched for nothing.
    again, fresh_again = debian.migrate_config_text(config, previous_text=text, new_password=lambda: "another")
    assert fresh_again is False and again == text
    # A change of the service's configuration travels into the copy; the schema account stays.
    moved = tomledit_roots(config)
    updated, _ = debian.migrate_config_text(moved, previous_text=text, new_password=lambda: "another")
    assert tomllib.loads(updated)["roots"] == tomllib.loads(moved)["roots"]
    assert tomllib.loads(updated)["database"]["password"] == "schema-secret-value"
    # A copy made for another account is not trusted with its old password.
    renamed = config.replace('user = "media_server"', 'user = "other"')
    _text, fresh_renamed = debian.migrate_config_text(renamed, previous_text=text, new_password=lambda: "third-secret-value")
    assert fresh_renamed is True


def tomledit_roots(config: str) -> str:
    from installer.setup_helper import tomledit

    return tomledit.replace_roots(config, [("filmy", "/srv/media/filmy")])


def test_no_password_passes_through_the_shell_on_its_way_to_the_database(tmp_path: Path) -> None:
    config = tmp_path / "config.local.toml"
    config.write_text(_generated_config(tmp_path), encoding="utf-8")
    migrate = tmp_path / "config.migrate.toml"
    made = helper_cli.run("debian-migrate-config", {"config": str(config), "output": str(migrate)})
    assert made["ok"] and made["changed"] and made["fresh_password"] is True
    answer = helper_cli.run("debian-sql", {"config": str(config), "migrate_config": str(migrate),
                                           "output": str(tmp_path / "accounts.sql"), "action": "create"})
    # The answer the shell reads names the accounts and nothing else.
    assert answer == {"ok": True, "written": str(tmp_path / "accounts.sql"), "database": "media_server",
                      "user": "media_server", "ddl_user": "media_server_ddl"}
    sql = (tmp_path / "accounts.sql").read_text(encoding="utf-8")
    assert "application-secret-value" in sql and tomllib.loads(migrate.read_text(encoding="utf-8"))["database"]["password"] in sql
    encoded = "\n".join(flat.encode({**made, **answer}))
    assert "secret" not in encoded and "password=" not in encoded.replace("fresh_password=", "")
    # A migration file that belongs to another configuration is not used.
    migrate.write_text(migrate.read_text(encoding="utf-8").replace("media_server_ddl", "somebody"), encoding="utf-8")
    refused = helper_cli.run("debian-sql", {"config": str(config), "migrate_config": str(migrate),
                                            "output": str(tmp_path / "x.sql"), "action": "create"})
    assert refused["ok"] is False and "nie pasuje" in refused["error"]
    dropped = helper_cli.run("debian-sql", {"config": str(config), "output": str(tmp_path / "drop.sql"), "action": "drop"})
    assert dropped["ok"] and "DROP DATABASE IF EXISTS `media_server`;" in (tmp_path / "drop.sql").read_text(encoding="utf-8")


# -- system files and the record of them ----------------------------------------------------------


def test_the_defaults_of_the_questions_are_the_ones_of_an_answers_file(tmp_path: Path) -> None:
    empty = tmp_path / "empty.toml"
    empty.write_text("", encoding="utf-8")
    file = helper_cli.run("debian-answers", {"path": str(empty)})["answers"]
    asked = helper_cli.run("debian-defaults", {})["answers"]
    # What counts only with a domain waits for the choice of one.
    assert (asked["access"].pop("certificate"), asked["options"].pop("fail2ban")) == ("letsencrypt", True)
    assert (file["access"].pop("certificate"), file["options"].pop("fail2ban")) == ("none", False)
    assert asked == file and asked["access"]["mode"] == "local"


def test_every_system_file_is_marked_and_a_script_keeps_its_first_line() -> None:
    unit = debian.marked("[Unit]\r\nDescription=x\r\n")
    assert unit == f"{debian.MARKER_LINE}\n[Unit]\nDescription=x\n" and debian.MARKER_TEXT in unit
    assert debian.marked(unit) == unit, "znacznik nie dokłada się drugi raz"
    assert debian.RENEW_HOOK_TEXT.splitlines()[:2] == ["#!/bin/sh", debian.MARKER_LINE]
    assert debian.marked("#!/bin/sh\necho x").splitlines() == ["#!/bin/sh", debian.MARKER_LINE, "echo x"]


@pytest.mark.parametrize("name", [*debian.UNITS, "filter", "jail"])
def test_the_projects_own_files_are_installed_as_they_are_plus_the_marker(tmp_path: Path, name: str) -> None:
    source = {
        "filter": PROJECT_ROOT / "deploy/fail2ban/filter.d/tryhackx-media-auth.conf.example",
        "jail": PROJECT_ROOT / "deploy/fail2ban/jail.d/tryhackx-media.conf.example",
    }.get(name, PROJECT_ROOT / "deploy" / "systemd" / name)
    answer = helper_cli.run("debian-mark", {"source": str(source), "output": str(tmp_path / "out" / name)})
    assert answer["ok"]
    written = (tmp_path / "out" / name).read_bytes()
    assert b"\r" not in written, "jednostka z CR LF: systemd wziąłby CR za część wartości"
    lines = written.decode("utf-8").splitlines()
    assert lines[0] == debian.MARKER_LINE
    assert lines[1:] == source.read_text(encoding="utf-8").splitlines()


def test_the_record_of_an_installation_grows_and_never_holds_a_secret(tmp_path: Path) -> None:
    state_file = tmp_path / "installer.json"
    first = helper_cli.run("debian-state", {"state_file": str(state_file), "now": "2026-11-12T23:00:00", "update": {
        "install_completed": "0", "service_port": "8765", "files": ["/etc/a.conf"], "modules_enabled": ["ssl"],
        "access": {"mode": "vps", "allow_lan": "0", "vps_addresses": ["203.0.113.10"]},
        "firewall": {"managed": "1", "enabled_by_installer": "1", "rules": ["allow 80/tcp comment tryhackx-media"]},
    }})
    assert first["ok"]
    second = helper_cli.run("debian-state", {"state_file": str(state_file), "now": "2026-11-13T08:00:00", "update": {
        "install_completed": "1", "files": ["/etc/a.conf", "/etc/b.conf"], "modules_enabled": [],
        "access": {"mode": "direct"}, "firewall": {"rules": []},
    }})
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state == second["state"]
    assert state["managed_by"] == debian.MARKER_TEXT and state["platform"] == "debian" and state["version"] == 1
    assert state["installed_at"] == "2026-11-12T23:00:00" and state["updated_at"] == "2026-11-13T08:00:00"
    # Yes/no and numbers are kept as what they are, although the shell sends text.
    assert state["install_completed"] is True and state["service_port"] == 8765
    assert state["firewall"] == {"managed": True, "enabled_by_installer": True, "rules": []}
    assert state["access"] == {"mode": "direct", "allow_lan": False, "vps_addresses": ["203.0.113.10"]}
    # What an earlier run wrote or switched on is still ours after a later one.
    assert state["files"] == ["/etc/a.conf", "/etc/b.conf"] and state["modules_enabled"] == ["ssl"]
    refused = helper_cli.run("debian-state", {"state_file": str(state_file), "update": {"database": {"password": "x"}}})
    assert refused["ok"] is False and "password" in refused["error"]
    read = helper_cli.run("debian-state-read", {"state_file": str(state_file)})
    assert read["found"] is True and read["state"]["access"]["mode"] == "direct"
    # A file that is not ours is not a state.
    state_file.write_text('{"version": 1}', encoding="utf-8")
    assert helper_cli.run("debian-state-read", {"state_file": str(state_file)})["found"] is False
