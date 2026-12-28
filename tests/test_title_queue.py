"""What Filmweb and people say about films, on a real database: who is asked about first, what an answer writes, and on which files."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from media_server import title_worker
from media_server.database import connect_rows
from media_server.filmweb import Candidate, Match

GENRES = {"sci-fi": 33, "horror": 12, "drama": 2}


@pytest.fixture
def films(bridge_db, bridge_library):
    def scan(*paths: str) -> int:
        bridge_library.scan("movies", "movies", list(paths))
        return bridge_db.value("SELECT id FROM media_roots WHERE slug = 'movies'")

    bridge_db.execute("DELETE FROM media_genres")
    for slug, number in GENRES.items():
        bridge_db.insert("media_genres", slug=slug, name_pl=slug, name_en=slug, filmweb_id=number)
    return scan


def _candidate(title: str, year: int, *genres: str) -> Candidate:
    return Candidate(filmweb_id=7, entity="film", title=title, original_title=title, year=year, duration_minutes=None, genre_ids=tuple(GENRES[slug] for slug in genres))


class _Filmweb:
    """Answers from a table, and remembers what it was asked about."""

    requests_made = 0

    def __init__(self, answers: dict[str, Candidate]) -> None:
        self.answers, self.asked = answers, []

    def lookup(self, subject: Any, *, duration_ms: int | None = None) -> Match:
        self.asked.append(subject.title)
        found = self.answers.get(subject.title)
        return Match(candidate=found, confidence=100 if found else 0)


def _night(bridge_db, monkeypatch, tmp_path: Path, answers: dict[str, Candidate] | None = None, **options: Any) -> tuple[dict[str, Any], list[str]]:
    filmweb = _Filmweb(answers or {})
    monkeypatch.setattr(title_worker, "FilmwebClient", lambda **_kwargs: filmweb)
    return title_worker.run_title_lookups(database=bridge_db.config, root_slug="movies", cache_path=tmp_path, **options), filmweb.asked


def _facts(bridge_db, path: str) -> tuple[int | None, str | None, set[str]]:
    item = bridge_db.item_id(path)
    row = bridge_db.rows("SELECT release_year, release_year_source FROM media_items WHERE id = %s", (item,))[0]
    genres = bridge_db.rows("SELECT mg.slug FROM media_item_genres mig JOIN media_genres mg ON mg.id = mig.genre_id WHERE mig.media_item_id = %s", (item,))
    return row["release_year"], row["release_year_source"], {genre["slug"] for genre in genres}


def _genre(bridge_db, path: str, slug: str, source: str = "manual") -> None:
    bridge_db.insert("media_item_genres", media_item_id=bridge_db.item_id(path), genre_id=bridge_db.value("SELECT id FROM media_genres WHERE slug = %s", (slug,)), source=source)


def test_an_episode_takes_the_genres_of_its_series_and_not_its_year(films, bridge_db, monkeypatch, tmp_path: Path) -> None:
    """Every episode of a series of nine seasons was from the year of the first one."""
    first, last, film = "Z Albumu (1993 - 2018)/S01/Z Albumu S01E01.mkv", "Z Albumu (1993 - 2018)/S11/Z Albumu S11E02 (2018).mkv", "Olcha.mkv"
    films(first, last, film)
    _night(bridge_db, monkeypatch, tmp_path, {"Z Albumu": _candidate("Z Albumu X", 1993, "sci-fi"), "Olcha": _candidate("Olcha", 1979, "horror")})
    assert [_facts(bridge_db, path) for path in (first, last, film)] == [(None, None, {"sci-fi"}), (2018, "filename", {"sci-fi"}), (1979, "filmweb", {"horror"})]


def test_years_given_to_episodes_before_are_taken_back(films, bridge_db) -> None:
    bare, dated, typed, film = "Serial/Serial S01E01.mkv", "Serial/Serial S02E01 (2003).mkv", "Serial/Serial S02E02.mkv", "Film (2001).mkv"
    films(bare, dated, typed, film)
    title_worker.enqueue_only(bridge_db.config, "movies")
    bridge_db.execute("UPDATE media_items SET release_year = 1999, release_year_source = IF(relative_path = %s, 'manual', 'filmweb')", (typed,))
    before = [_facts(bridge_db, path) for path in (bare, dated, typed, film)]
    report = {"applied": False, "episodes": 2, "with_a_year_of_their_own": 1}
    assert title_worker.clear_episode_years(bridge_db.config, apply=False) == report
    assert [_facts(bridge_db, path) for path in (bare, dated, typed, film)] == before
    assert title_worker.clear_episode_years(bridge_db.config, apply=True) == {**report, "applied": True}
    assert [_facts(bridge_db, path)[:2] for path in (bare, dated, typed, film)] == [(None, None), (2003, "filename"), (1999, "manual"), (1999, "filmweb")]


def test_new_files_of_a_settled_work_are_told_what_was_decided(films, bridge_db, monkeypatch, tmp_path: Path) -> None:
    """An episode added to a series somebody had settled never had a genre, and nothing in the panel asked about it."""
    first, second, film, copy = "Serial/Serial S01E01.mkv", "Serial/Serial S01E02.mkv", "Nowe/Lampart.mkv", "Archiwum/Lampart.mkv"
    films(first, film)
    title_worker.enqueue_only(bridge_db.config, "movies")
    bridge_db.execute("UPDATE media_title_lookups SET status = 'matched', source = 'manual', decided_at = NOW(6)")
    _genre(bridge_db, first, "drama")
    _genre(bridge_db, film, "horror")
    bridge_db.execute("UPDATE media_items SET release_year = 1999, release_year_source = 'manual'")
    films(first, film, second, copy)
    report, asked = _night(bridge_db, monkeypatch, tmp_path)
    assert (report["shared"], report["opened"], asked) == (2, 0, [])
    assert (_facts(bridge_db, second), _facts(bridge_db, copy)) == ((None, None, {"drama"}), (1999, "manual", {"horror"}))
    # What a person gave one file of its own is left alone.
    bridge_db.execute("DELETE FROM media_item_genres WHERE media_item_id = %s", (bridge_db.item_id(copy),))
    _genre(bridge_db, copy, "sci-fi")
    assert _night(bridge_db, monkeypatch, tmp_path)[0]["shared"] == 0 and _facts(bridge_db, copy)[2] == {"sci-fi"}


def test_a_film_settled_by_a_person_stays_settled_under_its_new_name(films, bridge_db, monkeypatch, tmp_path: Path) -> None:
    root = films("Lampart.mkv")
    _genre(bridge_db, "Lampart.mkv", "drama")
    title_worker.enqueue_only(bridge_db.config, "movies")
    row = bridge_db.rows("SELECT status, source FROM media_title_lookups WHERE root_id = %s", (root,))[0]
    assert (row["status"], row["source"]) == ("matched", "manual")
    assert _night(bridge_db, monkeypatch, tmp_path)[1] == [] and _facts(bridge_db, "Lampart.mkv")[2] == {"drama"}


def test_new_films_are_asked_about_before_old_answers_and_only_a_few_of_those_return(films, bridge_db, monkeypatch, tmp_path: Path) -> None:
    """Ninety days after a whole library was looked up, all of it was asked about again, and a new film waited forty nights."""
    films(*(f"Film numer {number} (2001).mkv" for number in range(60)), *(f"Zagadka {number} (2001).mkv" for number in range(10)))
    title_worker.enqueue_only(bridge_db.config, "movies")
    bridge_db.execute("UPDATE media_title_lookups SET status = IF(query_title LIKE 'Zagadka%%', 'none', 'matched'), checked_at = DATE_SUB(NOW(6), INTERVAL 91 DAY)")
    films(*(f"Film numer {number} (2001).mkv" for number in range(60)), *(f"Zagadka {number} (2001).mkv" for number in range(10)), "Całkiem nowy (2026).mkv")
    report, asked = _night(bridge_db, monkeypatch, tmp_path, limit=5)
    # A match is trusted for a year; what was not found is worth another try in a season.
    assert (report["opened"], report["reopened"], asked[0]) == (1, 10, "Całkiem nowy") and all(title.startswith("Zagadka") for title in asked[1:])
    bridge_db.execute("UPDATE media_title_lookups SET checked_at = DATE_SUB(NOW(6), INTERVAL 366 DAY) WHERE status = 'matched'")
    assert _night(bridge_db, monkeypatch, tmp_path, limit=1)[0]["reopened"] == title_worker.RECHECKED_A_RUN


def test_a_deadlock_costs_one_film_and_a_lost_connection_is_named(films, bridge_db, monkeypatch, tmp_path: Path) -> None:
    import pymysql

    films("Pierwszy (2001).mkv", "Drugi (2001).mkv", "Trzeci (2001).mkv")

    def failing_once(number: int):
        raised = []

        def look_up(connection, client, lookup):
            if not raised:
                raised.append(lookup["query_title"])
                raise pymysql.err.OperationalError(number, "said the server")
            return "none", 0
        return look_up

    monkeypatch.setattr(title_worker, "_look_up", failing_once(1213))
    report, _asked = _night(bridge_db, monkeypatch, tmp_path)
    assert (report["status"], report["failed"], report["none"]) == ("completed", 1, 2)

    monkeypatch.setattr(title_worker, "_look_up", failing_once(2013))
    with pytest.raises(title_worker.TitleWorkerError) as stopped:
        _night(bridge_db, monkeypatch, tmp_path)
    assert "2013" in stopped.value.note
    with connect_rows(bridge_db.config) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT IS_FREE_LOCK(%s) AS free", (title_worker.lock_name(bridge_db.config, "title-worker"),))
        assert cursor.fetchone()["free"] == 1


OPERATOR = """
$actions = new CatalogActions($db);
$boss = identity($db, 'boss');
$decide = static fn (string $title, array $decision): array => attempt(fn () => $actions->decideTitleLookup($boss,
    $decision + ['id' => (int) $db->query("SELECT id FROM media_title_lookups WHERE query_title = " . $db->quote($title))->fetchColumn()]));
"""


def test_a_year_alone_leaves_the_genres_and_the_question(films, bridge_db, bridge_php) -> None:
    """A year typed in the panel took the film's genres away and closed the matter for good."""
    films("Lampart.mkv", "Serial/Serial S01E01.mkv")
    bridge_db.user("boss", role="super_admin")
    title_worker.enqueue_only(bridge_db.config, "movies")
    offered = '[{"filmweb_id": 5, "title": "Lampart", "year": 1963, "genre_ids": [%d], "url": "https://x"}, {"filmweb_id": 6, "title": "Bez gatunku", "year": 1970, "genre_ids": []}]' % GENRES["drama"]
    bridge_db.execute("UPDATE media_title_lookups SET status = 'review', candidates_json = %s", (offered,))
    _genre(bridge_db, "Lampart.mkv", "horror")

    def decide(title: str, decision: str) -> dict[str, Any]:
        return bridge_php.run(OPERATOR + f"out($decide('{title}', {decision}));")

    horror = str(bridge_db.value("SELECT id FROM media_genres WHERE slug = 'horror'"))
    assert decide("Lampart", "['decision' => 'manual', 'year' => 2001]")["value"] == {"success": True, "status": "review", "closed": False}
    assert _facts(bridge_db, "Lampart.mkv") == (2001, "manual", {"horror"})
    assert decide("Lampart", "['decision' => 'manual']")["error"] == "BridgeRequestException"
    # A film whose genre Filmweb does not say either: its title and year are settled, the genres it has stay.
    assert decide("Lampart", "['decision' => 'confirm', 'filmweb_id' => 6]")["value"]["closed"] is True
    assert _facts(bridge_db, "Lampart.mkv") == (1970, "manual", {"horror"})
    assert decide("Lampart", "['decision' => 'confirm', 'filmweb_id' => 5]")["ok"] and _facts(bridge_db, "Lampart.mkv") == (1963, "manual", {"drama"})
    assert decide("Lampart", "['decision' => 'skip']")["value"]["status"] == "skipped" and _facts(bridge_db, "Lampart.mkv")[2] == set()
    # A series is confirmed with the genres and without the year.
    assert decide("Serial", "['decision' => 'confirm', 'filmweb_id' => 5]")["ok"] and _facts(bridge_db, "Serial/Serial S01E01.mkv") == (None, None, {"drama"})
    assert decide("Serial", f"['decision' => 'manual', 'genres' => [{horror}]]")["value"]["closed"] is True


def test_a_decision_for_a_folder_reaches_the_copy_in_another_one(films, bridge_db, bridge_php) -> None:
    films("Nowe/Lampart.mkv", "Archiwum/Lampart.mkv", "Archiwum/Inny.mkv")
    bridge_db.user("boss", role="super_admin")
    title_worker.enqueue_only(bridge_db.config, "movies")
    bridge_db.execute("UPDATE media_title_lookups SET status = 'review'")
    horror = bridge_db.value("SELECT id FROM media_genres WHERE slug = 'horror'")
    answer = bridge_php.run(OPERATOR + f"out($actions->decideTitleLookupFolder($boss, ['folder' => 'Nowe', 'status' => 'review', 'genres' => [{horror}]]));")
    assert (answer["works"], answer["files"]) == (1, 2)
    assert [_facts(bridge_db, path)[2] for path in ("Nowe/Lampart.mkv", "Archiwum/Lampart.mkv", "Archiwum/Inny.mkv")] == [{"horror"}, {"horror"}, set()]


def test_the_genre_of_a_folder_agrees_to_no_title(films, bridge_db, bridge_php) -> None:
    """The guess each film was waiting with became its title on the start page."""
    films("Nowe/Lampart.mkv", "Nowe/Inny.mkv")
    bridge_db.user("boss", role="super_admin")
    title_worker.enqueue_only(bridge_db.config, "movies")
    bridge_db.execute("UPDATE media_title_lookups SET status = 'review', confidence = 2, external_id = '5', external_url = 'https://x', matched_title = 'Coś innego', matched_year = 1999")
    horror = bridge_db.value("SELECT id FROM media_genres WHERE slug = 'horror'")
    bridge_php.run(OPERATOR + f"out($actions->decideTitleLookupFolder($boss, ['folder' => 'Nowe', 'status' => 'review', 'genres' => [{horror}]]));")
    settled = bridge_db.rows("SELECT DISTINCT status, source, external_id, external_url, matched_title, matched_year FROM media_title_lookups")
    assert settled == [{"status": "matched", "source": "manual", "external_id": None, "external_url": None, "matched_title": None, "matched_year": None}]
