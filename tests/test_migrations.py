"""Upgrades: what happens to a database with people's data in it, and to a run that did not finish."""
from __future__ import annotations

import hashlib
import shutil
from dataclasses import replace
from pathlib import Path

import pymysql
import pytest
from bridge_harness import MIGRATIONS, database_config
from pymysql.cursors import Cursor, DictCursor

from media_server import database
from media_server.config import DatabaseConfig
from media_server.database import MigrationError, apply_migrations, check_database

RELEASED = Path(__file__).with_name("migrations.sha256")


class _Scratch:
    """A database of the test's own beside the session's, gone when the test ends."""

    def __init__(self, config: DatabaseConfig) -> None:
        self.config = replace(config, name=config.name.removesuffix("_test") + "_mig_test")
        self.server = pymysql.connect(
            host=config.host, port=config.port, user=config.user, password=config.password,
            charset="utf8mb4", autocommit=True, cursorclass=DictCursor,
        )

    def create(self) -> None:
        self.run(f"DROP DATABASE IF EXISTS `{self.config.name}`")
        self.run(f"CREATE DATABASE `{self.config.name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        self.server.select_db(self.config.name)

    def drop(self) -> None:
        self.run(f"DROP DATABASE IF EXISTS `{self.config.name}`")
        self.server.close()

    def run(self, sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
        with self.server.cursor() as cursor:
            cursor.execute(sql, params)
            return list(cursor.fetchall())

    def insert(self, table: str, **columns: object) -> int:
        names, marks = ", ".join(columns), ", ".join(["%s"] * len(columns))
        with self.server.cursor() as cursor:
            cursor.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", tuple(columns.values()))
            return int(cursor.lastrowid)

    def columns(self, table: str) -> list[str]:
        return [str(row["Field"]) for row in self.run(f"SHOW COLUMNS FROM {table}")]

    def versions(self) -> list[int]:
        return [int(row["version"]) for row in self.run("SELECT version FROM schema_migrations ORDER BY version")]

    def open_steps(self) -> list[dict[str, object]]:
        return self.run("SELECT version, step, finished_at FROM schema_migration_steps ORDER BY version, step")


@pytest.fixture
def scratch():
    base = database_config()
    try:
        made = _Scratch(base)
        made.create()
    except pymysql.MySQLError as error:
        pytest.skip(f"nie można założyć bazy obok testowej ({error.args[0]})")
    yield made
    made.drop()


def _write(folder: Path, name: str, *statements: str) -> Path:
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_text("\n-- migrate:split\n".join(statements) + "\n", encoding="utf-8")
    return path


def _interrupt_after(monkeypatch: pytest.MonkeyPatch, mark: str, error: BaseException) -> None:
    """End the program right after the server has carried out the statement holding ``mark``, once."""
    execute = Cursor.execute

    def interrupted(self: Cursor, query: str, args: object = None) -> int:
        result = execute(self, query, args)
        if mark in query:
            monkeypatch.setattr(Cursor, "execute", execute)
            self.connection._force_close()
            raise error
        return result

    monkeypatch.setattr(Cursor, "execute", interrupted)


LOST = pymysql.err.OperationalError(2013, "Lost connection to MySQL server during query")


def test_an_upgrade_keeps_what_people_have(scratch: _Scratch, tmp_path: Path) -> None:
    older = tmp_path / "older"
    older.mkdir()
    for path in MIGRATIONS.glob("*.sql"):
        if int(path.name[:3]) <= 47:
            shutil.copy(path, older)
    apply_migrations(scratch.config, older)
    user = scratch.insert("users", username="ania", email="ania@example.test", password_hash="x")
    root = scratch.insert("media_roots", slug="music", media_kind="music", display_name="Music", filesystem_path="/m")
    item = scratch.insert(
        "media_items", root_id=root, relative_path="Ścieżka/01 - Żółć.mp3", path_hash=b"\x01" * 32,
        media_kind="audio", title="Żółć",
    )
    scratch.insert("user_ratings", user_id=user, media_item_id=item, rating="4.5", favorite=1)
    playlist = scratch.insert("user_collections", user_id=user, name="Na drogę", media_kind="music")

    applied = apply_migrations(scratch.config, MIGRATIONS)

    assert applied == sorted(path.name for path in MIGRATIONS.glob("*.sql") if int(path.name[:3]) > 47)
    assert apply_migrations(scratch.config, MIGRATIONS) == []
    assert scratch.open_steps() == []
    assert scratch.run("SELECT username, email FROM users") == [{"username": "ania", "email": "ania@example.test"}]
    assert scratch.run("SELECT title, relative_path FROM media_items WHERE id = %s", (item,)) == [
        {"title": "Żółć", "relative_path": "Ścieżka/01 - Żółć.mp3"}
    ]
    ratings = scratch.run("SELECT rating, favorite FROM user_ratings WHERE user_id = %s", (user,))
    assert [(float(row["rating"]), row["favorite"]) for row in ratings] == [(4.5, 1)]
    assert scratch.run("SELECT id, name FROM user_collections") == [{"id": playlist, "name": "Na drogę"}]


def test_titles_nobody_agreed_to_go_and_chosen_ones_stay(scratch: _Scratch, tmp_path: Path) -> None:
    older = tmp_path / "older"
    older.mkdir()
    for path in MIGRATIONS.glob("*.sql"):
        if int(path.name[:3]) <= 101:
            shutil.copy(path, older)
    apply_migrations(scratch.config, older)
    root = scratch.insert("media_roots", slug="movies", media_kind="movies", display_name="Movies", filesystem_path="/f")
    folder, alone = "2026-08-17 00:28:03.541014", "2026-08-17 00:28:03.541015"
    for number, (source, status, decided) in enumerate([
        ("manual", "matched", folder), ("manual", "matched", folder), ("manual", "matched", alone),
        ("filmweb", "matched", None), ("filmweb", "matched", None), ("filmweb", "review", None),
    ]):
        scratch.insert("media_title_lookups", root_id=root, subject_hash=bytes([number]) * 32, subject_key=str(number), query_title=str(number),
                       status=status, source=source, decided_at=decided, external_id="5", external_url="https://x", matched_title="Lampart", matched_year=1963)

    apply_migrations(scratch.config, MIGRATIONS)

    rows = scratch.run("SELECT external_id, external_url, matched_title, matched_year, status FROM media_title_lookups ORDER BY query_title")
    assert [set(list(row.values())[:4]) == {None} for row in rows] == [True, True, False, False, False, False]
    assert [row["matched_title"] for row in rows[2:]] == ["Lampart"] * 4 and [row["status"] for row in rows] == ["matched"] * 5 + ["review"]


def test_names_made_of_two_titles_are_asked_about_again(scratch: _Scratch, tmp_path: Path) -> None:
    older = tmp_path / "older"
    older.mkdir()
    for path in MIGRATIONS.glob("*.sql"):
        if int(path.name[:3]) <= 101:
            shutil.copy(path, older)
    apply_migrations(scratch.config, older)
    root = scratch.insert("media_roots", slug="movies", media_kind="movies", display_name="Movies", filesystem_path="/f")
    works = [
        ("Zorza - Aurora", "none", "filmweb", "pending"), ("Zorza – Aurora", "review", "filmweb", "pending"), ("Zorza-Aurora", "none", "filmweb", "none"),
        ("Zorza", "review", "filmweb", "review"), ("Zorza - Aurora 2", "matched", "filmweb", "matched"), ("Zorza - Aurora 3", "skipped", "manual", "skipped"),
    ]
    for number, (title, status, source, _after) in enumerate(works):
        scratch.insert("media_title_lookups", root_id=root, subject_hash=bytes([number]) * 32, subject_key=title, query_title=title, status=status,
                       source=source, decided_at="2026-08-17 00:28:03" if source == "manual" else None)

    apply_migrations(scratch.config, MIGRATIONS)

    assert [row["status"] for row in scratch.run("SELECT status FROM media_title_lookups ORDER BY id")] == [after for *_, after in works]


def test_no_expiry_date_moves_by_itself(scratch: _Scratch) -> None:
    """MariaDB before 10.10 dates a column whose default is not written out, again with every change of its row."""
    apply_migrations(scratch.config, MIGRATIONS)
    moving = scratch.run(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = %s"
        " AND column_name LIKE 'expires%%' AND extra LIKE '%%on update%%'", (scratch.config.name,)
    )
    assert moving == []


def test_a_released_migration_never_changes() -> None:
    released = dict(reversed(line.split("  ")) for line in RELEASED.read_text(encoding="utf-8").splitlines())
    present = {
        path.name: hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
        for path in MIGRATIONS.glob("*.sql")
    }
    assert {name: present.get(name) for name in released} == released
    newest = max(int(name[:3]) for name in released)
    assert [name for name in present if int(name[:3]) <= newest and name not in released] == []
    assert len({int(name[:3]) for name in present}) == len(present)


def test_a_changed_file_is_refused(scratch: _Scratch, tmp_path: Path) -> None:
    path = _write(tmp_path / "m", "001_a.sql", "CREATE TABLE a (id INT)")
    apply_migrations(scratch.config, path.parent)
    path.write_text("CREATE TABLE a (id BIGINT)\n", encoding="utf-8")
    with pytest.raises(MigrationError, match="Zmieniono zastosowaną migrację 001_a.sql"):
        apply_migrations(scratch.config, path.parent)


def test_a_mistake_is_named_and_the_corrected_file_finishes_the_rest(scratch: _Scratch, tmp_path: Path) -> None:
    first = "CREATE TABLE a (id INT)"
    path = _write(tmp_path / "m", "001_a.sql", first, "ALTER TABLE a ADD COLUMN id INT", "INSERT INTO a (id) VALUES (1)")
    with pytest.raises(MigrationError, match=r"001_a\.sql, polecenie 2 z 3: Duplicate column name 'id'"):
        apply_migrations(scratch.config, path.parent)
    assert scratch.versions() == []

    # Still a mistake the second time: only a statement that was cut off may be taken for done.
    with pytest.raises(MigrationError, match="polecenie 2 z 3"):
        apply_migrations(scratch.config, path.parent)

    _write(path.parent, "001_a.sql", first, "ALTER TABLE a ADD COLUMN extra INT", "INSERT INTO a (id) VALUES (1)")
    assert apply_migrations(scratch.config, path.parent) == ["001_a.sql"]
    assert scratch.columns("a") == ["id", "extra"]
    assert scratch.versions() == [1] and scratch.open_steps() == []


def test_a_statement_already_carried_out_cannot_be_rewritten(scratch: _Scratch, tmp_path: Path) -> None:
    path = _write(tmp_path / "m", "001_a.sql", "CREATE TABLE a (id INT)", "ALTER TABLE a ADD COLUMN id INT")
    with pytest.raises(MigrationError):
        apply_migrations(scratch.config, path.parent)
    _write(path.parent, "001_a.sql", "CREATE TABLE a (id BIGINT)", "ALTER TABLE a ADD COLUMN extra INT")
    with pytest.raises(MigrationError, match=r"Zmieniono polecenie 1 migracji 001_a\.sql"):
        apply_migrations(scratch.config, path.parent)


@pytest.mark.parametrize("error", [LOST, KeyboardInterrupt()], ids=["lost connection", "killed program"])
@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE a ADD COLUMN extra INT /* here */",
        "ALTER TABLE a ADD KEY ix_a_id (id) /* here */",
        "ALTER TABLE a DROP COLUMN old /* here */",
        "ALTER TABLE a RENAME COLUMN old TO newer /* here */",
        "ALTER TABLE a ADD CONSTRAINT fk_a_b FOREIGN KEY (id) REFERENCES b (id) /* here */",
        "ALTER TABLE a ADD CONSTRAINT chk_a CHECK (id > 0) /* here */",
        "ALTER TABLE a DROP CONSTRAINT chk_old /* here */",
        "CREATE TABLE c (id INT) /* here */",
        "DROP TABLE spare /* here */",
        "-- why\nCREATE INDEX ix_a_old ON a (old) /* here */",
    ],
)
def test_a_run_cut_off_after_its_statement_finishes_the_second_time(
    scratch: _Scratch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, statement: str, error: BaseException
) -> None:
    scratch.run("CREATE TABLE b (id INT PRIMARY KEY)")
    scratch.run("CREATE TABLE a (id INT, old INT, other INT, CONSTRAINT chk_old CHECK (other > 0))")
    scratch.run("CREATE TABLE spare (id INT)")
    path = _write(tmp_path / "m", "001_a.sql", statement)
    _interrupt_after(monkeypatch, "/* here */", error)

    with pytest.raises((MigrationError, KeyboardInterrupt)) as caught:
        apply_migrations(scratch.config, path.parent)
    if caught.type is MigrationError:
        assert "001_a.sql, polecenie 1 z 1: połączenie z bazą zostało przerwane" in str(caught.value)
    assert scratch.versions() == [] and [row["finished_at"] for row in scratch.open_steps()] == [None]

    assert apply_migrations(scratch.config, path.parent) == ["001_a.sql"]
    assert scratch.versions() == [1] and scratch.open_steps() == []


def test_rows_are_changed_once_however_often_the_run_is_cut_off(
    scratch: _Scratch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scratch.run("CREATE TABLE a (n INT)")
    scratch.run("INSERT INTO a (n) VALUES (1)")
    path = _write(
        tmp_path / "m", "001_a.sql",
        "-- first\nUPDATE a SET n = n + 1", "/* second */ UPDATE a SET n = n * 10", "INSERT INTO a (n) VALUES (7)",
    )
    # Cut off between the record and the change it records, and then after each change.
    for mark in ("REPLACE INTO schema_migration_steps", "-- first", "/* second */", "VALUES (7)"):
        _interrupt_after(monkeypatch, mark, LOST)
        with pytest.raises(MigrationError):
            apply_migrations(scratch.config, path.parent)
    assert apply_migrations(scratch.config, path.parent) == ["001_a.sql"]
    assert [row["n"] for row in scratch.run("SELECT n FROM a ORDER BY n")] == [7, 20]


def test_a_long_statement_outlives_the_limit_other_questions_have(
    scratch: _Scratch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "_ANSWER_SECONDS", 1)
    with database._connect(scratch.config, timeout=database._ANSWER_SECONDS) as short, short.cursor() as cursor:
        with pytest.raises(pymysql.err.OperationalError):
            cursor.execute("SELECT SLEEP(3)")
    path = _write(tmp_path / "m", "001_a.sql", "DO SLEEP(3)", "CREATE TABLE a (id INT)")
    assert apply_migrations(scratch.config, path.parent) == ["001_a.sql"]


def test_a_table_in_use_stops_the_run_before_anything_changes(
    scratch: _Scratch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "_BUSY_TABLE_SECONDS", 1)
    scratch.run("CREATE TABLE a (id INT)")
    path = _write(tmp_path / "m", "001_a.sql", "ALTER TABLE a ADD COLUMN extra INT")
    scratch.server.begin()
    scratch.run("SELECT * FROM a")
    with pytest.raises(MigrationError, match="tabela jest zajęta przez inny program"):
        apply_migrations(scratch.config, path.parent)
    scratch.server.commit()
    assert scratch.columns("a") == ["id"] and scratch.open_steps() == []

    assert apply_migrations(scratch.config, path.parent) == ["001_a.sql"]
    assert scratch.columns("a") == ["id", "extra"]


def test_two_upgrades_at_once_are_refused(
    scratch: _Scratch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "_OTHER_RUN_SECONDS", 0)
    path = _write(tmp_path / "m", "001_a.sql", "CREATE TABLE a (id INT)")
    scratch.run("SELECT GET_LOCK(%s, 0)", (database.lock_name(scratch.config, "schema"),))
    with pytest.raises(MigrationError, match="Inna aktualizacja bazy jeszcze trwa"):
        apply_migrations(scratch.config, path.parent)
    assert scratch.run("SHOW TABLES") == []


def test_an_older_package_is_refused_with_both_numbers(scratch: _Scratch, tmp_path: Path) -> None:
    path = _write(tmp_path / "m", "001_a.sql", "CREATE TABLE a (id INT)")
    apply_migrations(scratch.config, path.parent)
    scratch.run("INSERT INTO schema_migrations (version, filename, checksum) VALUES (999, '999_later.sql', 'x')")
    _write(path.parent, "002_b.sql", "CREATE TABLE b (id INT)")
    with pytest.raises(MigrationError, match=r"w wersji 999.*do 2\b"):
        apply_migrations(scratch.config, path.parent)
    assert scratch.versions() == [1, 999]


def test_a_password_with_polish_letters_signs_in(scratch: _Scratch) -> None:
    host = scratch.run("SELECT SUBSTRING_INDEX(USER(), '@', -1) AS host")[0]["host"]
    user = f"'{database.lock_name(scratch.config, 'account')[-20:]}'@'{host}'"
    password = "zażółć-Hasło1"
    scratch.run(f"DROP USER IF EXISTS {user}")
    scratch.run(f"CREATE USER {user} IDENTIFIED BY '{password}'")
    try:
        scratch.run(f"GRANT SELECT ON `{scratch.config.name}`.* TO {user}")
        check_database(replace(scratch.config, user=user.split("'")[1], password=password))
    finally:
        scratch.run(f"DROP USER {user}")
