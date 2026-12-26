"""Episode order read out of file names (integrations/php/EpisodeOrder.php).

Nothing in the catalogue marks a folder as a series. These cases are taken from a real library: what must be recognised, and what
must not, since a wrong guess proposes a bonus feature as the next episode.
"""

from __future__ import annotations

from php_runner import php


def _parse(names: list[str]) -> list[dict[str, object] | None]:
    return php("out(array_map(EpisodeOrder::parse(...), $data['names']));", names=names)


def _scheme(names: list[str]) -> str | None:
    return php("out(EpisodeOrder::scheme($data['names']));", names=names)


def test_explicit_markers_are_read_in_every_spelling() -> None:
    parsed = _parse(
        [
            "Dr.Wolny.S01E02 1080p.AVC.DTS.Lektor PL.mkv",
            "1685 [S03E05] - Dar dla Tatarow.mkv",
            "Fernway - 1x02 - The Tram Stop.mkv",
            "Serial.E07.Tytul.mkv",
            "Show S2.E11 [1080p].mkv",
        ]
    )
    assert [(row["season"], row["episode"], row["scheme"]) for row in parsed] == [
        (1, 2, "explicit"),
        (3, 5, "explicit"),
        (1, 2, "explicit"),
        (0, 7, "explicit"),
        (2, 11, "explicit"),
    ]


def test_technical_tags_are_never_mistaken_for_an_episode() -> None:
    """Resolutions, years, codecs, bit depths and bitrates all look like numbers."""
    parsed = _parse(
        [
            "Blue Amber (2006) [1080p] [AVC] [AC-3] [BluRay] [Lektor PL].mkv",
            "1923 (2019) [1080p 8 bits] [AVC 12.0 Mbs] [AC-3 192 kbs] [Bluray] [LP].mkv",
            "Back to the Farm Part II (1989).mkv",
            "Ni9ht (1995) 1920x1080 x264.mkv",
            "Felek Wraca (2005) [1080p60 8 bits] [HEVC 6 200 kbs] [DTS XLL 4 300 kbs].mkv",
        ]
    )
    assert parsed == [None, None, None, None, None]


def test_bare_numbering_is_read_but_only_as_a_bare_number() -> None:
    parsed = _parse(["03 - Jurodiwyj.mkv", "12. Ostatni odcinek.mkv"])
    assert [(row["episode"], row["scheme"]) for row in parsed] == [(3, "bare"), (12, "bare")]


def test_a_season_folder_is_recognised_as_a_series() -> None:
    assert (
        _scheme(
            [
                "Dr.Wolny.S01E01 1080p.AVC.DTS.Lektor PL.mkv",
                "Dr.Wolny.S01E02 1080p.AVC.DTS.Lektor PL.mkv",
                "Dr.Wolny.S01E03 1080p.AVC.DTS.Lektor PL.mkv",
            ]
        )
        == "explicit"
    )
    assert _scheme(["01 - Pilot.mkv", "02 - Drugi.mkv", "03 - Trzeci.mkv", "04 - Czwarty.mkv"]) == "bare"


def test_a_film_collection_is_not_a_series() -> None:
    """Sequels share a folder too; without this they would be offered as episodes."""
    assert (
        _scheme(
            [
                "Back to the Farm (1985).mkv",
                "Back to the Farm Part II (1989).mkv",
                "Back to the Farm Part III (1990).mkv",
            ]
        )
        is None
    )
    assert (
        _scheme(
            [
                "I Step on Your Gravel (2010) [1080p] [AVC] [MLP FBA] [BluRay] [Lektor PL].mkv",
                "I Step on Your Gravel 2 (2013) [1080p] [AVC] [DTS] [Bluray] [Lektor PL].mkv",
                "I Step on Your Gravel 3 (2015) [1080p] [AVC] [DTS XLL] [Bluray] [Lektor PL].mkv",
            ]
        )
        is None
    )
    assert _scheme(["Blue Amber (2006) [1080p] [AVC] [AC-3] [BluRay] [Lektor PL].mkv"]) is None


def test_rank_orders_seasons_before_episodes() -> None:
    ranks = php("out(array_map(static fn (string $name) => EpisodeOrder::rank(EpisodeOrder::parse($name)), $data['names']));",
                names=["S01E09.mkv", "S01E10.mkv", "S02E01.mkv"])
    assert ranks == sorted(ranks)
