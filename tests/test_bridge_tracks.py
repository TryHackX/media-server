"""What an account chose to hear and to read in one episode waits for it in the next."""
from __future__ import annotations

import pytest

FILMS = [
    "Serial/Sezon 1/Serial.S01E01.mkv",
    "Serial/Sezon 1/Serial.S01E02.mkv",
    "Serial/Sezon 2/Serial.S02E01.mkv",
    "Serial/Dodatki/Wywiad.mkv",
    "Film Pierwszy (2001)/Film Pierwszy.mkv",
    "Film Drugi (2002)/Film Drugi.mkv",
]
LEKTOR = {"language": "pol", "title": "Lektor", "layout": "stereo", "forced": False, "image": False}
POLISH = {"language": "pol", "title": "", "layout": "", "forced": False, "image": False}
NOTHING = {"audio": None, "subtitles": None}


@pytest.fixture
def viewer(bridge_db, bridge_library, bridge_http):
    bridge_library.scan("movies", "movies", FILMS)
    bridge_library.scan("music", "music", ["Album/01 - Utwór.mp3"])
    bridge_db.user("widz")
    client = bridge_http.client()
    client.sign_in("widz")
    return client


@pytest.fixture
def choose(bridge_db, viewer):
    def chosen(name: str, **tracks) -> int:
        return viewer.post("track_choice", {"media_item_id": bridge_db.item_id(name), **tracks}).status
    return chosen


@pytest.fixture
def waiting(bridge_db, viewer):
    def tracks(name: str, client=None) -> dict:
        answer = (client or viewer).post("stereo", {"media_item_id": bridge_db.item_id(name)})
        assert answer.status == 200, answer.json
        return answer.json["tracks"]
    return tracks


def test_a_choice_waits_for_the_other_episodes_and_the_other_seasons(choose, waiting) -> None:
    assert waiting(FILMS[1]) == NOTHING
    assert choose(FILMS[0], audio=LEKTOR) == 200
    assert waiting(FILMS[1]) == {"audio": LEKTOR, "subtitles": None}
    # One half is chosen without forgetting the other, and "off" is a choice too.
    assert choose(FILMS[1], subtitles={"off": True}) == 200
    assert waiting(FILMS[0]) == waiting(FILMS[2]) == {"audio": LEKTOR, "subtitles": {"off": True}}
    # What the second season is watched with is its own from then on.
    assert choose(FILMS[2], subtitles=POLISH) == 200
    assert waiting(FILMS[2]) == {"audio": LEKTOR, "subtitles": POLISH}
    assert waiting(FILMS[0])["subtitles"] == {"off": True}
    # Films that only lie side by side have nothing to do with each other.
    assert waiting(FILMS[3]) == NOTHING
    assert choose(FILMS[4], subtitles=POLISH) == 200
    assert waiting(FILMS[5]) == NOTHING


def test_a_choice_belongs_to_one_account_and_goes_with_it(bridge_db, bridge_http, choose, waiting) -> None:
    assert choose(FILMS[0], audio=LEKTOR) == 200
    bridge_db.user("inny")
    other = bridge_http.client()
    other.sign_in("inny")
    assert waiting(FILMS[0], other) == NOTHING
    bridge_db.execute("DELETE FROM users WHERE username = 'widz'")
    assert bridge_db.value("SELECT COUNT(*) FROM user_track_choices") == 0


def test_a_shared_account_keeps_no_choices(bridge_db, bridge_http, waiting) -> None:
    bridge_db.user("goscie", guest=True, group=bridge_db.group("wspolne", can_access_movies=1, can_stream_compat=1))
    shared = bridge_http.client()
    shared.sign_in("goscie")
    assert shared.post("track_choice", {"media_item_id": bridge_db.item_id(FILMS[0]), "audio": LEKTOR}).status == 200
    assert waiting(FILMS[0], shared) == NOTHING


@pytest.mark.parametrize("tracks", [
    {}, {"audio": "pol"}, {"audio": {"language": "polski język"}}, {"audio": {"language": "pol", "title": "x" * 97}}, {"subtitles": {"title": "Napisy"}},
])
def test_what_is_no_track_is_refused(bridge_db, choose, tracks) -> None:
    assert choose(FILMS[0], **tracks) == 422
    assert bridge_db.value("SELECT COUNT(*) FROM user_track_choices") == 0


def test_only_a_film_has_tracks_to_choose(bridge_db, choose) -> None:
    assert choose("Album/01 - Utwór.mp3", audio=LEKTOR) == 404


def test_the_account_says_how_it_wants_its_films(bridge_php, bridge_db) -> None:
    bridge_db.user("widz")
    result = bridge_php.run(r"""
    $actions = new CatalogActions($db); $me = identity($db, 'widz');
    $films = static fn (): array => array_intersect_key($actions->preferences($me), ['tracks' => 0, 'still_watching' => 0]);
    $first = $films();
    $actions->savePreferences($me, ['preferences' => ['tracks' => ['audio' => 'pol', 'subtitles' => 'POLSKI'], 'still_watching' => false]]);
    $actions->savePreferences($me, ['preferences' => ['theme' => 'blue']]);
    out([$first, $films()]);
    """)
    assert result == [
        {"still_watching": True, "tracks": {"audio": "", "subtitles": ""}},
        {"still_watching": False, "tracks": {"audio": "pol", "subtitles": ""}},
    ]


def test_the_shift_of_the_subtitles_is_kept_for_the_film_the_track_and_the_account(bridge_db, bridge_http, viewer) -> None:
    bridge_db.user("inny")
    other = bridge_http.client()
    assert other.sign_in("inny").status == 200
    film, episode = bridge_db.item_id(FILMS[4]), bridge_db.item_id(FILMS[0])

    def shifts(client, item: int = film) -> list:
        return client.post("stereo", {"media_item_id": item}).json["shifts"]

    def shift(track: object, by: object) -> int:
        return viewer.post("subtitle_shift", {"media_item_id": film, "track": track, "shift_ms": by}).status

    assert shifts(viewer) == []
    assert (shift(POLISH, 1500), shift(POLISH, 2000), shift(LEKTOR, -500)) == (200, 200, 200)
    assert sorted(shifts(viewer), key=lambda one: one["shift_ms"]) == [LEKTOR | {"shift_ms": -500}, POLISH | {"shift_ms": 2000}]
    assert (shifts(other), shifts(viewer, episode)) == ([], [])
    assert shift(POLISH, 0) == 200 and shifts(viewer) == [LEKTOR | {"shift_ms": -500}]
    assert [shift(*wrong) for wrong in ((POLISH, 600001), (POLISH, "500"), ({"off": True}, 500), (None, 500))] == [422] * 4
    bridge_db.execute("DELETE FROM users WHERE username = 'widz'")
    assert bridge_db.value("SELECT COUNT(*) FROM user_subtitle_shifts") == 0
