"""What happened on a train without a network and is told later: it counts, and undoes nothing newer."""
from __future__ import annotations

import pytest

HOUR = 3_600_000


@pytest.fixture
def report(bridge_db, bridge_library, bridge_http):
    bridge_library.scan("movies", "movies", ["Film.mkv"])
    bridge_db.user("widz")
    client = bridge_http.client()
    client.sign_in("widz")
    item = bridge_db.item_id("Film.mkv")

    def told(action: str, status: int = 200, **body):
        answer = client.post(action, {"media_item_id": item, **body})
        assert answer.status == status, answer.json
        return answer.json
    return told


def _stats(bridge_db) -> dict:
    return bridge_db.row("SELECT play_count, last_position_ms, TIMESTAMPDIFF(HOUR, last_played_at, CURRENT_TIMESTAMP(6)) AS hours, continue_hidden_at IS NOT NULL AS hidden FROM playback_stats")


def test_a_place_told_late_gives_way_to_a_newer_one(bridge_db, report) -> None:
    report("playback", event="progress", position_ms=600_000, age_ms=5 * HOUR)
    assert _stats(bridge_db) == {"play_count": 0, "last_position_ms": 600_000, "hours": 5, "hidden": 0}
    # Two hours later in the same train, told after the first.
    report("playback", event="progress", position_ms=900_000, age_ms=3 * HOUR)
    assert (_stats(bridge_db)["last_position_ms"], _stats(bridge_db)["hours"]) == (900_000, 3)
    # Meanwhile the film went on at home; the phone finds a network only now.
    report("playback", event="progress", position_ms=1_500_000)
    report("playback", event="complete", age_ms=2 * HOUR)
    report("playback", event="start", age_ms=2 * HOUR)
    assert _stats(bridge_db) == {"play_count": 1, "last_position_ms": 1_500_000, "hours": 0, "hidden": 0}


def test_a_film_put_away_since_stays_put_away(bridge_db, report) -> None:
    report("playback", event="progress", position_ms=600_000)
    report("continue_dismiss")
    assert _stats(bridge_db)["hidden"] == 1
    report("playback", event="start", age_ms=HOUR)
    assert _stats(bridge_db)["hidden"] == 1
    report("playback", event="start")
    assert _stats(bridge_db)["hidden"] == 0


def test_a_rating_told_late_gives_way_to_a_newer_one(report) -> None:
    def rated(**body) -> tuple:
        rating = report("rating", **body)["rating"]
        return rating["user_rating"], rating["user_favorite"]

    assert rated(rating=4, favorite=True, age_ms=3 * HOUR) == (4, True)
    assert rated(rating=3, age_ms=2 * HOUR) == (3, True)
    assert rated(rating=5) == (5, True)
    assert rated(rating=1, favorite=False, age_ms=HOUR) == (5, True)


@pytest.mark.parametrize("age", [-1, "3", 1.5])
def test_a_time_that_is_no_time_is_refused(bridge_db, report, age) -> None:
    report("playback", 422, event="progress", position_ms=1000, age_ms=age)
    report("rating", 422, rating=3, age_ms=age)
    assert bridge_db.value("SELECT COUNT(*) FROM playback_stats") == 0
