"""Names that fight back, grouped by the trap they carry."""

from __future__ import annotations

import pytest

from media_server.naming import (
    bare_episode_folders,
    episode_marker,
    release_year_from_path,
    search_subject_from_path,
    strip_technical_tokens,
)


@pytest.mark.parametrize(
    "path, expected",
    [
        # The ordinary shape of a film: title, year, then tags.
        ("Lampart (2024)/Lampart (2024)/Lampart (2024) [1080p] [AVC] [AC-3] [BluRay] [Lektor PL].mkv", 2024),
        ("Paper Harbour (2015).mp4", 2015),
        (
            "House By The Sandbank (2021)/House By The Sandbank (2021)/"
            "House By The Sandbank (2021) [1080p] [AVC] [AAC LC] [Bluray] [Napisy PL].mkv",
            2021,
        ),
        # A dotted release name, where the year has no brackets to stand in.
        ("Max.Kettle.Lost.Postman.1994.1080p.BluRay.x264-GRUP4.mkv", 1994),
        ("A.Rainstorm.on.Pine.Avenue.2010.MULTi.1080p.BluRay.x264.DTS.AC3-GRUPA.mkv.ts", 2010),
        # A number in the title that is not a year, next to one that is.
        ("Silver Compass (2000 - 2011)/Silver Compass 3 (2006) [1080p] [AVC] [BluRay].mkv", 2006),
        (
            "3 Jan i Ola ratują latarnię - Jan and Ola Save the Lighthouse 2020 "
            "[10Bit] [1080p.BluRay.H265.AC3.5.1-GrUpA-DrugaGrupa].mkv",
            2020,
        ),
        ("47 Żeglarzy - 47 Sailors 2013 [1080p.BluRay.H265.AC3.5.1] [ENG-Lektor PL].mkv", 2013),
        # The year is only on the folder; the file names an extra, not the film.
        ("Late Ferry (2014)/Late Ferry (2014)/The Making of Late Ferry.mkv", 2014),
        (
            "Merry Tea Time (2017 - 2019)/Merry Tea Time 2U (2019)/[4K] [10 Bit] [HDR]/00001.m2ts",
            2019,
        ),
        ("Alabaster - 2009 - Lektor PL.mkv", 2009),
        ("Alabaster.2009-GRP.mkv", 2009),
        ("Kettle Runner 2049 (2017).mkv", 2017),
    ],
)
def test_reads_the_year_a_name_states(path: str, expected: int) -> None:
    assert release_year_from_path(path) == expected


@pytest.mark.parametrize(
    "path",
    [
        # A span is how a series folder writes down its run.
        "Robokéty (1997 – 2023)/Robokéty (1997 – 2023)/Robokety S01 - Green League/"
        "Robokety S01E06 - Bolt and the Moon Lamp.mkv",
        "The Z-Notes [S01-S11] (1993 – 2018)/The Z-Notes [S01-S11] (1993 – 2018)/S11/"
        "The Z-Notes (1993 - 2018) [S11e05] [1080p 8 bits] [HEVC ~4000 kbs] [AAC LC] [BRRip].mkv",
        "Pip n Paul Garden Rangers (1989–1990)/Pip n Paul Garden Rangers.E30.Hear No Weevil..PL.1080p.WEB-DL.H.264.mkv",
        "Midnight Baker Badgers (2003 - 2009)/Midnight Baker Badgers. 2003-2009.S02E25.PL.720p.WEB-DL.H264.mkv",
        "Rook (2002 - 2009) [S01 - S08]/S03/Rook (2002 - 2009) [S03E04] [1080p 8 bits] [AVC] [AC-3] [WEB-DL].mkv",
        # A series still running, and a title from the future.
        "Robokéty (2023 -)/Robokéty S01E02.mkv",
        "Kettle Runner 2049 [1080p].mkv",
        # Nothing anywhere in the path claims a year.
        "Kolejarze/S06/Kolejarze [S06E07] - Ten, w którym Basia śpiewa.mkv",
        "Życie Według Kowalskich/S11/Życie.Według.Kowalskich.S11E01.Wichura.480p.Lektor.PL.DVDRip.x264-BS.mkv",
        "Krasnale/305 - Zaspane Krasnale.avi",
        "Bartek i Tosia/S03/Bartek i Tosia - 3x09 - Doktor Bartek.avi",
        "22392.mp4",
    ],
)
def test_says_nothing_rather_than_guessing(path: str) -> None:
    assert release_year_from_path(path) is None


def test_a_title_that_is_a_year_is_not_the_year() -> None:
    # "1685" is the name of the show; the parenthesised year is the release.
    assert release_year_from_path("1685 (2023 - 2026)/S01 (2023)/1685 [S01E03] (2023) [1080p] [AVC].mkv") == 2023
    # And with no bracketed year anywhere, the leading digits stay a title.
    assert release_year_from_path("1685 (2023 - 2026)/1685 [S01E03] [1080p] [AVC].mkv") is None
    assert release_year_from_path("1923 (2019)/1923 (2019) 4K HDR.mkv") == 2019


def test_the_file_outranks_its_folders() -> None:
    path = "Captains of the Baltic Pentalogy (2003 - 2017)/Captains of the Baltic Old Maps Tell No Tales (2017) [1080P] [BLURAY].mkv"
    assert release_year_from_path(path) == 2017


@pytest.mark.parametrize(
    "name",
    [
        "Film [1080p] [AVC].mkv",
        "Film [2160p] [HEVC ~4000 kbs].mkv",
        "Film 1920x1080 x264 5.1.mkv",
        "Film [8 bits] [10Bit] [AC-3 640 kbs] [DDP5.1].mkv",
        "Film S04E02 1x02 H.264 480i.mkv",
        "Arkadia.S01E05.Order.2472.mkv",
    ],
)
def test_technical_tags_are_never_read_as_a_year(name: str) -> None:
    assert release_year_from_path(name) is None


def test_the_latest_year_is_the_next_one(monkeypatch: pytest.MonkeyPatch) -> None:
    from media_server import naming

    monkeypatch.setattr(naming, "_latest_year", lambda: 2027)
    assert [release_year_from_path(f"Zapowiedź ({year}).mkv") for year in (2026, 2027, 2028)] == [2026, 2027, None]


def test_a_year_survives_the_technical_strip() -> None:
    # Struck-out tags must not take the year with them.
    assert "2006" in strip_technical_tokens("Blue Amber (2006) [1080p] [AVC] [AC-3 640 kbs]")
    assert "1080p" not in strip_technical_tokens("Blue Amber (2006) [1080p]")


def test_out_of_range_numbers_are_not_years() -> None:
    assert release_year_from_path("Something (1600).mkv") is None
    assert release_year_from_path("Something (2472).mkv") is None
    assert release_year_from_path("Roundhay Garden Scene (1888).mkv") == 1888


def test_an_empty_or_bare_path_is_handled() -> None:
    assert release_year_from_path("") is None
    assert release_year_from_path("/") is None


@pytest.mark.parametrize(
    "path, title",
    [
        ("Lampart (2024)/Lampart (2024)/Lampart (2024) [1080p] [AVC] [BluRay] [Lektor PL].mkv", "Lampart"),
        ("Max.Kettle.Lost.Postman.1994.1080p.BluRay.x264-GRUP4.mkv", "Max Kettle Lost Postman"),
        ("Little Stone Cottage 2023 720p AMZN WEBRip 800MB x264-GrupaRX TR.mp4", "Little Stone Cottage"),
        ("Kitsura (2021) PLSUB..1080p.NF.WEB-DL.H264.DDP5.1-KoMPAS   Napisy PL.mkv.mts", "Kitsura"),
        ("Felek i Robert 1080p Brrip x264 Lektor.pl -p2p.mkv", "Felek i Robert"),
        # A hyphenated title is not a scene tag, however much it looks like one.
        ("Otter-Man No Way Back (2021) [1080p] [AVC].mkv", "Otter-Man No Way Back"),
        ("BOLT-E (2008).mkv", "BOLT-E"),
        # A file that is only a disc stream number borrows the folder's name.
        ("Merry Tea Time 2U (2019)/[4K] [10 Bit] [HDR]/00001.m2ts", "Merry Tea Time 2U"),
        ("Grumbo (2001)/VIDEO_TS/VTS_01_1.VOB", "Grumbo"),
        ("Meteor 1999 BluRay/BDMV/STREAM/00800.m2ts", "Meteor"),
        ("Lamplighter (2000)/film.mkv", "Lamplighter"),
        ("Alabaster [2009]/CD1/film.avi", "Alabaster"),
        # What looks like packaging inside a title is the title's.
        ("T-47.mkv", "T-47"),
        ("K-LOG.avi", "K-LOG"),
        ("K-LOG 2001 1080p.mkv", "K-LOG"),
        ("U-632 [720p].mkv", "U-632"),
        ("Batch-22.mkv", "Batch-22"),
        ("BATBOY - BEGINS.mkv", "BATBOY - BEGINS"),
        ("A Complete Umbrella (2024).mkv", "A Complete Umbrella"),
        ("A.Complete.Umbrella.2024.WEBRip.x264-GRP.mkv", "A Complete Umbrella"),
        ("The Collection.mkv", "The Collection"),
        ("Ocean's 8 (2018).mkv", "Ocean's 8"),
        ("Ocean's 11.mkv", "Ocean's 11"),
        ("Lektor (2008).mkv", "Lektor"),
        ("Lektor (2008) [Lektor PL].mkv", "Lektor"),
        ("Movie 58 (2013).mkv", "Movie 58"),
        ("Dr.Wolny.mkv", "Dr Wolny"),
        # What stands after it is not.
        ("Alabaster - 2009 - Lektor PL.mkv", "Alabaster"),
        ("Alabaster.2009-GRP.mkv", "Alabaster"),
        ("Jakis.Film-GRP4.mkv", "Jakis Film"),
        ("Jakis Film Napisy PL.mkv", "Jakis Film"),
        ("[GRP] Jakis Film [1080p].mkv", "Jakis Film"),
        ("Grumbo Collection.mkv", "Grumbo"),
        # A number is a title when a year stands beside it, and the future is one too.
        ("Kino/640 (2006).mkv", "640"),
        ("Kino/47 (2008) [1080p].mkv", "47"),
        ("Kino/1408 (2007).mkv", "1408"),
        ("2012 (2009).mkv", "2012"),
        ("Kettle Runner 2049 [1080p].mkv", "Kettle Runner 2049"),
        ("Kettle Runner 2049 (2017).mkv", "Kettle Runner 2049"),
        ("Trylogia (1977) - Powrót Jeża (1983) [1080p].mkv", "Trylogia - Powrót Jeża"),
        ("Tin Stars Episode 4 - A New Kettle (1977).mkv", "Tin Stars Episode 4 - A New Kettle"),
    ],
)
def test_reads_a_searchable_title_for_a_film(path: str, title: str) -> None:
    subject = search_subject_from_path(path)
    assert subject is not None
    assert subject.title == title
    assert subject.is_episode is False


@pytest.mark.parametrize(
    "path, title",
    [
        (
            "The Z-Notes [S01-S11] (1993 – 2018)/S02/The Z-Notes (1993 - 2018) [S02e20] [1080p 8 bits].mkv",
            "The Z-Notes",
        ),
        ("Kolejarze/S06/Kolejarze [S06E07] - Ten, w którym Basia śpiewa.mkv", "Kolejarze"),
        (
            "Robokéty (1997 – 2023)/Robokéty (1997 – 2023)/Robokety S01 - Green League/Robokety S01E06 - Bolt.mkv",
            "Robokéty",
        ),
        ("Bartek i Tosia/S03/Bartek i Tosia - 3x09 - Doktor Bartek.avi", "Bartek i Tosia"),
    ],
)
def test_an_episode_is_looked_up_as_its_series(path: str, title: str) -> None:
    subject = search_subject_from_path(path)
    assert subject is not None
    assert subject.is_episode is True
    assert subject.title == title
    # Every episode of one show has to land on one lookup.
    assert subject.group_key == path.split("/")[0]


def test_films_from_discs_and_without_a_name_are_each_a_work_of_its_own() -> None:
    """One decision about "VTS 01 1" gave its year and genres to every film kept as a disc."""
    paths = ["Grumbo (2001)/VIDEO_TS/VTS_01_1.VOB", "Lamplighter (2000)/VIDEO_TS/VTS_01_1.VOB", "A/Remake/film.mkv", "B/Remake/film.mkv",
             "Kino/640 (2006).mkv", "Kino/47 (2008).mkv", "Tin Stars Episode 4 - A New Kettle (1977).mkv", "Tin Stars Episode 5 - Enamel (1980).mkv"]
    subjects = [search_subject_from_path(path) for path in paths]
    assert not any(subject.is_episode for subject in subjects) and len({subject.group_key for subject in subjects}) == len(paths)
    # A film kept twice is still one, and so is a disc of many files.
    assert len({search_subject_from_path(f"{folder}/Lampart (2024).mkv").group_key for folder in ("Nowe", "Archiwum")}) == 1
    assert len({search_subject_from_path(f"Grumbo (2001)/VIDEO_TS/VTS_0{number}_1.VOB").group_key for number in (1, 2)}) == 1
    assert search_subject_from_path("Serial/Serial Episode 4.mkv").is_episode is True


def test_a_span_is_a_hint_for_the_search_but_never_a_release_year() -> None:
    path = "Robokéty (1997 – 2023)/Robokéty (1997 – 2023)/Robokety S01 - Green League/Robokety S01E06 - Bolt.mkv"
    subject = search_subject_from_path(path)
    assert subject is not None
    assert subject.year == 1997
    assert release_year_from_path(path) is None


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Dr.Wolny.S01E02 1080p.mkv", (1, 2)),
        ("The Z-Notes [S03E03].mkv", (3, 3)),
        ("Bartek i Tosia - 3x09 - Doktor Bartek.avi", (3, 9)),
        # A show ripped in one run numbers episodes without a season.
        ("E01 - Mr Pear [DD 2.0] 10Bit.mkv", (0, 1)),
        ("Pip n Paul Garden Rangers.E30.Hear No Weevil..PL.1080p.mkv", (0, 30)),
        ("Blue Amber (2006) [1080p] [AVC].mkv", None),
        ("Film 1920x1080.mkv", None),
        # A capital E next to digits is common in titles.
        ("BOLT-E (2008).mkv", None),
        ("Ni9ht 1995 1080p.mkv", None),
        ("Escape Route 2 Harbor (2018).mkv", None),
        ("Ice Edge (2002).mkv", None),
    ],
)
def test_episode_marker_reads_only_an_unambiguous_claim(name: str, expected: tuple[int, int] | None) -> None:
    assert episode_marker(name) == expected


@pytest.mark.parametrize(
    "path, series",
    [
        # A season folder says series even when the file is named after its plot.
        (
            "Paulina Znaczy Męstwo (2010 - 2013)/Paulina Znaczy Męstwo (2010 - 2013)/S03/"
            "Kacper sprzedaje Rower 20.mkv",
            "Paulina Znaczy Męstwo (2010 - 2013)",
        ),
        (
            "Nie z tej łąki (2005 - 2020)/Nie z tej łąki - Meadowland [S01 - S15] (2005 - 2020)/"
            "S04 720p/Meadowland S04E11 [720p WEB-DL] [Lektor PL].avi",
            "Nie z tej łąki (2005 - 2020)",
        ),
        ("Mr. Pear/E01 - Mr Pear [DD 2.0] 10Bit.mkv", "Mr. Pear"),
    ],
)
def test_a_season_folder_or_a_bare_episode_number_groups_under_the_show(path: str, series: str) -> None:
    subject = search_subject_from_path(path)
    assert subject is not None
    assert subject.is_episode is True
    assert subject.group_key == series


@pytest.mark.parametrize(
    "path, series",
    [
        # A shelf holding several shows is not itself a show.
        (
            "Morskie Opowieści Kolekcja/Sea Tales Rise of the Harbour/Sea.Tales.Rise.of.the.Harbour.S01E02.MULTi.mkv",
            "Sea Tales Rise of the Harbour",
        ),
        # A folder named after a season of a show is not the show either.
        (
            "Robokéty (1997 – 2023)/Robokéty (1997 – 2023)/Robokety S01 - Green League/Robokety S01E06 - Bolt.mkv",
            "Robokéty (1997 – 2023)",
        ),
        # When every level carries a season marker there is nothing else to pick.
        (
            "The Z-Notes [S01-S11] (1993 – 2018)/The Z-Notes [S01-S11] (1993 – 2018)/S02/The Z-Notes [S02e20].mkv",
            "The Z-Notes [S01-S11] (1993 – 2018)",
        ),
    ],
)
def test_the_show_is_the_deepest_folder_that_is_not_a_season(path: str, series: str) -> None:
    subject = search_subject_from_path(path)
    assert subject is not None
    assert subject.group_key == series


def test_a_numbered_short_with_its_own_year_stays_its_own_work() -> None:
    # Filmweb catalogues Merry Doodles shorts individually.
    subject = search_subject_from_path(
        "Merry Doodles - Complete Animated Anthology (1933 - 2023)/1 - Nasza wspólna wycieczka (1949).mkv"
    )
    assert subject is not None
    assert subject.is_episode is False
    assert subject.year == 1949


def test_a_path_that_names_nothing_yields_no_subject() -> None:
    assert search_subject_from_path("") is None
    assert search_subject_from_path("[1080p] [AVC].mkv") is None


_KRASNALE = [
    "Krasnale/1 - Astrokrasnal.avi",
    "Krasnale/15 - Niekrasnali Raj.avi",
    "Krasnale/98 - Magiczna Latarka.avi",
    "Krasnale/236 - Krasnalociuchcia.avi",
    "Krasnale/305 - Zaspane Krasnale.avi",
]
_WARTOWNIK = [
    "Morskie Opowieści Kolekcja/Wartownik/" + name
    for name in ("Dzień 04.mkv", "Przeznaczenie 03.mkv", "Zaginiona-Znaleziona 01.mkv", "Zemsta-Sprawiedliwość 02.mkv")
]
_SHELVES = [
    "Tin Story (1995 - 2019)/Tin Story (1995 - 2019)/" + name
    for name in (
        "Tin Story (1995) [720p] [AVC] [AC-3] [DPL].mkv",
        "Tin Story 2 (1999) [720p] [XviD] [AC3] [DPL].mkv",
        "Tin Story 3 (2010) [720p] [XviD] [AC3] [DPL].mkv",
        "Tin Story 4 (2019) [720p] [AVC] [AC-3] [DPL].mkv",
    )
] + [
    "Gentle Thunder Tetralogy (1987 - 1998)/Gentle Thunder Tetralogy (1987 - 1998)/"
    f"Gentle Thunder {number} ({year}) [720p] [MPEG-4] [AC-3] [BDRip] [LP].avi"
    for number, year in ((1, 1987), (2, 1989), (3, 1992), (4, 1998))
] + [
    "Gruff Trilogy (2001 - 2010)/Gruff Trilogy (2001 - 2010)/" + name
    for name in (
        "Gruff.1.2001.PLDUB.1080p.BluRay.x264.mkv",
        "Gruff.2.2004.PLDUB.1080p.BluRay.x264.mkv",
        "Gruff.3.The.Third.2007.PLDUB.1080p.BluRay.x264.mkv",
        "Gruff.4.Forever.After.2010.PLDUB.1080p.BluRay.AC3.x264.mkv",
    )
] + [
    "Silver Compass (2000 - 2011)/Silver Compass (2000 - 2011)/" + name
    for name in (
        "Silver Compass (2000) [1080p] [VC-1] [MLP FBA] [BluRay] [Lektor PL].mkv",
        "Silver Compass 2 (2003) [1080p] [AVC] [MLP FBA] [AC-3] [BluRay] [Lektor PL].mkv",
        "Silver Compass 3 (2006) [1080p] [AVC] [MLP FBA] [AC-3] [BluRay] [Lektor PL].mkv",
        "Silver Compass 4 (2009) [1080p] [VC-1] [DTS XLL] [AC-3] [BluRay] [Lektor PL].mkv",
        "Silver Compass 5 (2011) [1080p] [AVC] [DTS XLL] [AC-3] [BluRay] [Lektor PL].mkv",
    )
]
_SPECIALS = "Merry Doodles - Complete Animated Anthology (1933 - 2023)/Specjale/"


def test_a_folder_numbered_like_episodes_is_one_series() -> None:
    """`Krasnale/305 - …` is an episode, and only its folder can say so (EpisodeOrder's majority)."""
    folders = bare_episode_folders(_KRASNALE + _WARTOWNIK)

    assert folders == {"Krasnale", "Morskie Opowieści Kolekcja/Wartownik"}
    krasnal = search_subject_from_path("Krasnale/305 - Zaspane Krasnale.avi", numbered_folders=folders)
    assert (krasnal.is_episode, krasnal.group_key, krasnal.title) == (True, "Krasnale", "Krasnale")
    # Numbered at the end, inside a shelf of shows: the show is the folder, not the shelf.
    guard = search_subject_from_path(_WARTOWNIK[0], numbered_folders=folders)
    assert (guard.is_episode, guard.group_key, guard.title) == (True, "Wartownik", "Wartownik")
    # The name alone still says nothing — that is the question the folder answers.
    assert search_subject_from_path("Krasnale/305 - Zaspane Krasnale.avi").is_episode is False


def test_numbered_files_that_state_their_own_year_stay_works_of_their_own() -> None:
    """Sequels on a shelf are numbered like episodes, but every one of them states its own release."""
    assert bare_episode_folders(_SHELVES) == frozenset()
    sequel = search_subject_from_path(_SHELVES[1], numbered_folders=bare_episode_folders(_SHELVES))
    assert (sequel.is_episode, sequel.year) == (False, 1999)


def test_a_mixed_folder_of_specials_is_not_a_series() -> None:
    """Merry Doodles' specials: two numbered runs and dated shorts side by side, no single show."""
    names = [
        "1 - Nasza wspólna wycieczka (1949).mkv",
        "1 - Z Zającem Filipem w krainie lwów.mkv",
        "1948.10.30.MM.[OP].Dilly.Duck.[DVD-VO]+[ENG].mkv",
        "2 - Jak Zając Filip zdobywał dziki zachód (1978).mkv",
        "2 - Z Zającem Filipem w świecie niedźwiedzi.mkv",
        "3 - Sportowe wyczyny Filipa (1989).mkv",
        "3 - Z Zającem Filipem w świecie małp.mkv",
        "5 - Filip w Las Palmas (2003).mkv",
        "50-ta rocznica Merry Doodles i Zająca Filipa (1985).mkv",
        "Blooper Hare.VOB",
    ]
    assert bare_episode_folders(_SPECIALS + name for name in names) == frozenset()


@pytest.mark.parametrize(
    "paths",
    [
        # Two numbers are a coincidence, not a habit.
        ["Kolekcja/1 - Pierwszy.avi", "Kolekcja/2 - Drugi.avi"],
        # Numbered files in a minority of the folder.
        ["Mix/1 - A.avi", "Mix/2 - B.avi", "Mix/3 - C.avi", "Mix/Inny.avi", "Mix/Jeszcze jeden.avi", "Mix/Trzeci.avi"],
        # The top of the library is a shelf, never one show.
        ["1 - A.avi", "2 - B.avi", "3 - C.avi"],
        # Explicit markers make it a series already; bare numbers there are not read.
        ["Show/Show S01E01.mkv", "Show/Show S01E02.mkv", "Show/3 - Special.mkv", "Show/4 - Special.mkv", "Show/5 - X.mkv"],
    ],
)
def test_what_does_not_add_up_to_a_numbered_run(paths: list[str]) -> None:
    assert bare_episode_folders(paths) == frozenset()
