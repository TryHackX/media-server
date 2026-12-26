"""
Reading the release year out of a path.

Nothing opens a file to learn this. ffprobe reads the picture and the sound and
has no opinion on the story, audio tags hardly ever carry a genre, and
so the only thing on this disk that knows a film came out in 2006 is the name
somebody typed: ``Blue Amber (2006) [1080p] [AVC] [BluRay] [Lektor PL].mkv``.

A file name is a hostile place to look for a year, because a release name is
mostly numbers that are not one::

    [1080p] [8 bits] [HEVC ~4000 kbs] [AC-3 640 kbs] 1920x1080 x264 5.1 S02E20

so every one of those is struck out before a year is read, the same way
``EpisodeOrder`` strikes them out before reading an episode number. Three rules
then decide:

* **A range is not a year.** ``Robokéty (1997 – 2023)`` and ``The Z-Notes
  [S01-S11] (1993 – 2018)`` are how a series folder writes down its span, and
  the episode inside it came out somewhere in the middle, not in 1993. Ranges
  are removed before anything is read, so a span never answers "what year is
  this file", and an episode whose name does not say simply gets no year rather
  than a wrong one.
* **Brackets beat bare digits.** ``1923 (2019)`` and ``1685 [S01E03] (2023)``
  are both a number that is a title next to a number that is a year, and only
  the parentheses tell them apart.
* **A bare year may not open the name.** It is the same trap without the
  brackets: a name that starts with four digits starts with its title.

What is not found is left empty. A wrong year is worse than no year here,
because a smart collection asking for the nineties would quietly fill up with
films that are not from the nineties, and nothing on screen would say why.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date

__all__ = [
    "SearchSubject",
    "bare_episode_folders",
    "episode_marker",
    "numbered_run_subject",
    "release_year_from_path",
    "search_subject_from_path",
    "strip_technical_tokens",
]

# 1888 is Roundhay Garden Scene. A film from the future is a number in a title ("Blade Runner 2049").
_MIN_YEAR = 1888

_YEAR = r"(?:18[89]\d|19\d{2}|20[0-4]\d)"

# Hyphen, non breaking hyphen, figure/en/em dash and horizontal bar: a folder
# named by hand uses whichever one the keyboard offered that day.
_DASH = "[-‐‑‒–—―]"

_BRACKETED_YEAR = re.compile(r"[(\[]\s*(" + _YEAR + r")\s*[)\]]")
_BARE_YEAR = re.compile(r"(?<![A-Za-z0-9])(" + _YEAR + r")(?![0-9])")

# "1997 - 2023", "1989–1990", "(2023 -)" (a series still running); in "Avatar - 2009 - Lektor PL" the year is one.
_YEAR_RANGE = re.compile(_YEAR + r"\s*" + _DASH + r"\s*(?:" + _YEAR + r"|(?=[)\]]|$))")

# Everything that carries digits and is never a year. Order matters only in that
# the wider patterns must not eat a narrower one's left edge, which is why each
# is anchored on a non-alphanumeric boundary.
_TECHNICAL_TOKENS = (
    re.compile(r"(?<![A-Za-z0-9])s\s*\d{1,2}\s*[._\- ]?\s*e\s*\d{1,3}(?![0-9])", re.I),  # S01E02
    re.compile(r"(?<![A-Za-z0-9])s(?:\d{1,2}|\s+0\d)(?![0-9])", re.I),                    # S01, but not "Ocean's 11"
    re.compile(r"(?<![A-Za-z0-9])\d{3,4}\s?x\s?\d{3,4}(?![0-9])"),                        # 1920x1080
    re.compile(r"(?<![A-Za-z0-9])\d{3,4}[pi](?![A-Za-z0-9])", re.I),                      # 1080p, 576i
    re.compile(r"(?<![A-Za-z0-9])[xh]\s?26[45](?![0-9])", re.I),                          # x264, h265
    re.compile(r"H\.\s?26[45]", re.I),                                                    # H.264
    re.compile(r"(?<![A-Za-z0-9])\d{1,2}\s?bits?(?![A-Za-z])", re.I),                     # 8 bits, 10Bit
    re.compile(r"(?<![A-Za-z0-9])\d{2,6}\s?k?b(?:ps|it)?s?(?![A-Za-z])", re.I),           # 4000 kbs
    re.compile(r"(?<![A-Za-z0-9])\d{2,5}(?:\.\d+)?\s?[MG]B(?![A-Za-z])", re.I),           # 800MB
    re.compile(r"(?<![A-Za-z0-9])[2457]\.[01](?![0-9])"),                                 # 5.1, 7.1
    re.compile(r"(?<![A-Za-z0-9])(?:AC\s?-?\s?3|DD\s?P?\s?\d(?:\.\d)?|MPEG\s?-?\s?[24]|MP3)", re.I),
)

_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,5}$")


def strip_technical_tokens(name: str) -> str:
    """
    The name with every digit-bearing release tag replaced by a space.

    Shared with the year reader rather than inlined so that whatever else needs
    to read a name later — a search title for an external lookup, say — strikes
    out exactly the same things.
    """
    for pattern in _TECHNICAL_TOKENS:
        name = pattern.sub(" ", name)
    return name


def _latest_year() -> int:
    return date.today().year + 1


def _plausible(year: int) -> bool:
    return _MIN_YEAR <= year <= _latest_year()


def _year_in(name: str) -> int | None:
    """The year a single path segment states, or None when it states none."""
    cleaned = _YEAR_RANGE.sub(" ", strip_technical_tokens(name))

    bracketed = [int(value) for value in _BRACKETED_YEAR.findall(cleaned)]
    bracketed = [value for value in bracketed if _plausible(value)]
    if bracketed:
        # The last one wins: "Trylogia (1977) - Powrót Jedi (1983)" names the
        # collection first and this film second.
        return bracketed[-1]

    for match in reversed(list(_BARE_YEAR.finditer(cleaned))):
        # A name that opens with four digits opens with its title ("1685",
        # "1923", "2012"). Leading punctuation and brackets do not count as text.
        if not cleaned[: match.start()].strip(" .-_[](){}"):
            continue
        value = int(match.group(1))
        if _plausible(value):
            return value
    return None


def release_year_from_path(relative_path: str) -> int | None:
    """
    The release year for a catalogued file, or None when the path does not say.

    The file's own name is asked first and the folders after it, nearest first:
    ``Lampart (2024)/Lampart (2024)/Lampart (2024) [1080p] ....mkv`` agrees with itself
    all the way up, but ``Merry Tea Time (2017 - 2019)/Merry Tea Time 2U
    (2019)/[4K]/00001.m2ts`` only agrees on the level that names the film.
    """
    segments = [segment for segment in relative_path.replace("\\", "/").split("/") if segment]
    if not segments:
        return None
    segments[-1] = _EXTENSION.sub("", segments[-1])
    for segment in reversed(segments):
        year = _year_in(segment)
        if year is not None:
            return year
    return None


# "S01E02", "[S03E03]", "1x02", "S1.E2", and the season-less "E30" that a show
# ripped in one run tends to use — an unambiguous claim to being an episode.
#
# A bare number is deliberately not here. "1 - Astrokrasnal.avi" is an episode of
# a cartoon and "1 - Nasza wspólna wycieczka (1949).mkv" is a Merry Doodles short
# that Filmweb catalogues on its own, and nothing in either name tells them
# apart. The folder can: ``bare_episode_folders`` weighs a name up against the
# rest of its folder, the way EpisodeOrder does, and a caller that has the whole
# library at hand passes its answer to ``search_subject_from_path``.
_EPISODE_MARKER = re.compile(
    r"(?<![A-Za-z0-9])s\s*(\d{1,2})\s*[._\- ]?\s*e\s*(\d{1,4})(?![0-9])"
    r"|(?<![A-Za-z0-9])(\d{1,2})\s*x\s*(\d{1,3})(?![0-9])"
    # As EpisodeOrder.php spells it, to the character: the two are one rule
    # (tests/test_episode_rules_agree.py puts the same names to both).
    r"|(?<![A-Za-z0-9])odc(?:inek)?\s*[._\-]?\s*()(\d{1,4})(?![0-9])"
    r"|(?<![A-Za-z0-9])ep(?:isode)?\s*[._\-]?\s*()((?!(?:19|20)\d{2})\d{1,4})(?![0-9])"
    r"|(?<![A-Za-z0-9])e\s*[._\- ]?()(\d{1,3})(?![0-9])",
    re.I,
)

# A folder called "S03", "Season 4", "Sezon 2" or "S04 720p" says series even
# when the files inside it are named after nothing but their plot. The same
# marker appearing anywhere in a folder's name — "Robokety S01 - Green League",
# "The Z-Notes [S01-S11]" — means that folder is a season or a run of them
# rather than the show itself.
_SEASON_FOLDER = re.compile(r"^(?:s|season|sezon|seria)\s?\.?\s?\d{1,2}\b", re.I)
_SEASON_MARKER = re.compile(r"(?<![A-Za-z0-9])(?:s|season|sezon|seria)\s?\.?\s?\d{1,2}(?![0-9])", re.I)

# What EpisodeOrder strikes out before it reads a bare number, in its order: the
# bracketed technical tags and years, a bare year, then the numbers a release name
# carries that are never an episode. Kept identical, so the player's idea of a
# numbered run and the title queue's are the same idea.
_BARE_NOISE = (
    re.compile(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}"),
    re.compile(r"(?<![A-Za-z0-9])\d{3,4}\s?x\s?\d{3,4}(?![0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?:19|20)\d{2}(?![0-9])"),
    re.compile(r"(?<![A-Za-z0-9])\d{3,4}[pi](?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])[xh]\s?26[45](?![0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])\d{1,2}\s?bits?(?![A-Za-z])", re.I),
    re.compile(r"(?<![A-Za-z0-9])[2457]\.[01](?![0-9])"),
    re.compile(r"(?<![A-Za-z0-9])\d{2,5}\s?k(?:b|bps|bit)?s?(?![A-Za-z])", re.I),
)
_BARE_NUMBER = re.compile(r"(?<![A-Za-z0-9])(\d{1,3}|(?!1080|1440|2160)\d{4})(?![0-9])")
# EpisodeOrder's bar for believing a bare number: the folder's habit, not a
# coincidence in one or two names.
_BARE_MINIMUM = 3
_BARE_MAJORITY = 0.6
# Numbered files that carry a year of their own are works of their own: the
# sequels of a film shelf ("Tin Story 2 (1999)") and a cartoon anthology's shorts
# ("1 - Nasza wspólna wycieczka (1949)"). An episode states no release; a run in
# which more than this share of the numbered files does is not a run of episodes.
_BARE_MAX_DATED_SHARE = 0.2

# What no title holds: the title of a film ends before the first of them.
_PACKAGING = re.compile(
    r"[\[{]"
    r"|(?<![A-Za-z0-9])(?:"
    r"blu\s?-?ray|brrip|bdrip|dvd\s?-?rip|dvdscr|web\s?-?dl|web\s?-?rip|hdtv|hdrip|remux|"
    r"hevc|xvid|divx|avc|aac|ac\s?-?3|dts|uhd|[xh]\W?26[45]|\d{3,4}[pi]|\d{3,4}\s?x\s?\d{3,4}|"
    r"pl\W?dub(?:bing)?|dub(?:bing)?\W?pl|pl\W?sub(?:bed)?|lektor\W{1,3}pl|napisy\W{1,3}pl"
    r")(?![A-Za-z0-9])",
    re.I,
)

# What a name may trail when nothing else says where the title ended. Inside a
# title they are words like any other ("A Complete Unknown", "Lektor (2008)").
_TRAILING_WORD = re.compile(
    r"[\s\-–—.(]+(?:lektor|napisy|dubbing|dub|multi|subbed|nf|amzn|dsnp|hmax|atvp|itunes|hd|sdr|hdr|imax|"
    r"theatrical|extended|unrated|directors?\s?cut|remastered|repack|proper|"
    r"anthology|collection|kolekcja|pentalogy|trilogy|tetralogy|duologia|trylogia|"
    r"pl|eng|pol|ita|ger|fra|esp|vo|ov)[\s)]*$",
    re.I,
)
_ARTICLE = re.compile(r"(?:the|a|an)", re.I)

# "S01E02", "S01": which episode, never what the show is called.
_EPISODE_TOKENS = re.compile(r"(?<![A-Za-z0-9])s(?:\d{1,2}|\s+0\d)(?:\s*[._\- ]?\s*e\s*\d{1,4})?(?![0-9])", re.I)


def _without_release_group(name: str) -> str:
    """
    "Some.Film-GRP" without its tag: only of a name written with dots, for a title written like a title may end the same
    way ("Catch-22", "K-PAX"), and only a tag with a digit or a second capital in it ("Otter-Man" has neither).
    """
    head, hyphen, tag = name.rpartition("-")
    dotted = " " not in name and re.search(r"[._]", head)
    return head if hyphen and dotted and tag.isalnum() and re.search(r"\d|(?<=.)[A-Z]", tag) else name

_BRACKETED_GROUP = re.compile(r"\[[^\]]*\]|\{[^}]*\}|\([^)]*\)")


@dataclass(frozen=True)
class SearchSubject:
    """What to look up for one catalogued file, and how sure we are of it."""

    title: str
    year: int | None
    is_episode: bool
    # For an episode this is the series folder, which is what gets looked up;
    # every episode under it shares one answer and one network call.
    group_key: str


def episode_marker(name: str) -> tuple[int, int] | None:
    """
    The (season, episode) a name spells out, or None when it does not.

    A season-less "E30" reports season 0, the same way EpisodeOrder does: the
    folder knows which season it is and the file does not.
    """
    match = _EPISODE_MARKER.search(name)
    if match is None:
        return None
    season, episode = (value for value in match.groups() if value is not None)
    return int(season or 0), int(episode)


def _bare_number(name: str) -> int | None:
    """The first plain number left once everything that only looks like one is gone (EpisodeOrder)."""
    for pattern in _BARE_NOISE:
        name = pattern.sub(" ", name)
    match = _BARE_NUMBER.search(name)
    return int(match.group(1)) if match else None


def _has_own_year(name: str, number: int) -> bool:
    """Whether a name states a year after its number, the way a film's does; a show's own stands before (EpisodeOrder)."""
    return re.search(rf"(?<![A-Za-z0-9])0*{number}(?![0-9]).*(?<![A-Za-z0-9]){_YEAR}(?![0-9xp])", name, re.I | re.S) is not None


def _folder_of(relative_path: str) -> str:
    return "/".join(segment for segment in relative_path.replace("\\", "/").split("/")[:-1] if segment)


def _numbered_without_year(stem: str) -> bool:
    """A name whose only claim to a place in a run is a bare number: no marker, no year of its own."""
    number = _bare_number(stem)
    return episode_marker(stem) is None and number is not None and not _has_own_year(stem, number)


def bare_episode_folders(relative_paths: Iterable[str]) -> frozenset[str]:
    """
    The folders whose files are a run of episodes numbered by a bare number alone.

    ``Krasnale/305 - Astrokrasnal.avi`` is an episode and ``Tin Story 2 (1999).mkv``
    is a film, and one name says neither. The folder does, by EpisodeOrder's rule:
    at least three different numbers, on at least 60 % of its files, and fewer
    than two explicit ``S01E02`` markers (two make it a series already). One more
    condition: the numbered files do not carry years of their
    own. A shelf of sequels and a cartoon anthology are numbered too, but each of
    their files states its own release — ``Silver Compass 2 (2003)``,
    ``1 - Nasza wspólna wycieczka (1949)`` — and is a work Filmweb lists on its
    own; an episode states none. The top of the library is never one show.
    """
    stems: dict[str, list[str]] = defaultdict(list)
    for path in relative_paths:
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        stems[_folder_of(path)].append(_EXTENSION.sub("", name))
    found: set[str] = set()
    for folder, names in stems.items():
        if not folder or len({episode_marker(name) for name in names} - {None}) >= 2:
            continue
        numbered = [(name, number) for name in names if episode_marker(name) is None and (number := _bare_number(name)) is not None]
        distinct = {number for _name, number in numbered}
        if len(distinct) < _BARE_MINIMUM or len(distinct) < len(names) * _BARE_MAJORITY:
            continue
        if sum(1 for name, number in numbered if _has_own_year(name, number)) > len(numbered) * _BARE_MAX_DATED_SHARE:
            continue
        found.add(folder)
    return frozenset(found)


def _tidy(text: str) -> str:
    # Dots and underscores stand in for spaces in a scene release name.
    text = re.sub(r"[._]+", " ", _BRACKETED_GROUP.sub(" ", text))
    return re.sub(r"\s+", " ", text).strip(" -–—_.[](){}")


def _title_part(name: str) -> str:
    """
    A name up to where its title ends: at the year the film came out in, or at the first word of its packaging.

    Whatever stands before that is the title's own, however much it looks like packaging or like a year:
    "Lektor (2008)", "Blade Runner 2049 (2017)", "K-PAX [1080p]".
    """
    bracketed = [match for match in _BRACKETED_YEAR.finditer(name) if _plausible(int(match.group(1)))]
    ends = [match.start() for match in (bracketed[-1] if bracketed else None, _PACKAGING.search(name, 1)) if match]
    cut = name[: min(ends)] if ends else name
    if not bracketed:
        years = [match for match in _BARE_YEAR.finditer(cut) if _plausible(int(match.group(1))) and _tidy(cut[: match.start()])]
        if years:
            return _tidy(cut[: years[-1].start()])
    cut = _tidy(cut if ends else _without_release_group(cut))
    while (match := _TRAILING_WORD.search(cut)) and (rest := _tidy(cut[: match.start()])) and not _ARTICLE.fullmatch(rest):
        cut = rest
    return cut


def _clean_title(segment: str) -> str:
    """A path segment, without its extension, reduced to the words a person would search for."""
    text = _YEAR_RANGE.sub(" ", _EPISODE_TOKENS.sub(" ", segment))
    # A name that opens with its packaging says its title after it ("[GRP] Film").
    return _title_part(text) or _title_part(_BRACKETED_GROUP.sub(" ", text))


def _names_something(title: str, segment: str = "") -> bool:
    """
    Whether a cleaned title is worth searching for.

    "00001.m2ts" and "22392.mp4" are a disc stream and a camera dump, and
    "VTS_01_1.VOB" and "film.mkv" say no more; the folder above usually does. A
    bare year is a title, because that is how "1923" is spelled, and so is any
    number with a year beside it in `segment` ("300 (2006)").
    """
    if not title or _BRACKETED_YEAR.search(segment):
        return bool(title)
    if _NAMES_NOTHING.fullmatch(title):
        return False
    return any(character.isalpha() for character in title) or (bool(re.fullmatch(_YEAR, title)) and _plausible(int(title)))


# The folders and files of a disc, and what a file is called when nobody named it.
_NAMES_NOTHING = re.compile(
    r"(?:video|audio) ts|bdmv|stream|vts \d+ \d+|(?:film|movie|video|title|cd|dvd|disc|disk|dysk|płyta|part|cz|część)\W?\d{0,2}", re.I)


def _series_folder(ancestors: list[str]) -> str:
    """
    Which folder above an episode names the show.

    Not the topmost one. "Morskie Opowieści Kolekcja" is a shelf
    and holds two different series plus the films, so treating the top of the
    tree as the show would look up one title for all of them. Not the nearest
    one either, because that is usually a season.

    So: the deepest folder whose name does not carry a season marker anywhere in
    it — which skips "S04 720p" and "Robokety S01 - Green League" alike, and
    stops at "Sea Tales Rise of the Harbour". When every level is marked, as in
    "The Z-Notes [S01-S11] (1993 – 2018)", the top of the tree is all there is.
    """
    if not ancestors:
        return ""
    for folder in reversed(ancestors):
        if not _SEASON_MARKER.search(folder):
            return folder
    return ancestors[0]


def numbered_run_subject(relative_path: str) -> SearchSubject | None:
    """The subject a file has when its folder counts as a numbered run, whether it does today or not."""
    return search_subject_from_path(relative_path, numbered_folders=frozenset({_folder_of(relative_path)}))


def search_subject_from_path(
    relative_path: str, *, numbered_folders: Collection[str] = frozenset()
) -> SearchSubject | None:
    """
    The work to look up for a catalogued file, or None when the path names none.

    An episode is looked up as its **series**, not as itself. Filmweb and IMDb
    both file a genre against the show rather than against episode 7 of season 6,
    the year that matters is the year the show started, and one answer per series
    folder turns thousands of files into a few hundred questions — which is the
    difference between a background job and an afternoon of hammering somebody
    else's server.

    ``numbered_folders`` is ``bare_episode_folders`` of the library: a file there
    whose name carries a bare number and no year of its own is an episode too.
    """
    segments = [segment for segment in relative_path.replace("\\", "/").split("/") if segment]
    if not segments:
        return None
    file_name = _EXTENSION.sub("", segments[-1])

    inside_a_season = any(_SEASON_FOLDER.match(part) for part in segments[:-1])
    numbered_episode = bool(numbered_folders) and (
        "/".join(segments[:-1]) in numbered_folders and _numbered_without_year(file_name)
    )
    marker = episode_marker(file_name)
    # "Star Wars Episode 4 - A New Hope (1977)": an episode of a show has no year of its own in brackets.
    marked = marker is not None and not (marker[0] == 0 and _BRACKETED_YEAR.search(file_name))
    if marked or inside_a_season or numbered_episode:
        series_folder = _series_folder(segments[:-1])
        title = _clean_title(series_folder)
        if not _names_something(title):
            return None
        return SearchSubject(
            title=title,
            year=_year_in(series_folder) or _series_start_year(series_folder),
            is_episode=True,
            group_key=series_folder,
        )

    # "Merry Tea Time 2U (2019)/[4K] [10 Bit] [HDR]/00001.m2ts" — the file is a
    # disc stream number, so the nearest folder that names something wins.
    for index in range(len(segments) - 1, -1, -1):
        named = file_name if index == len(segments) - 1 else segments[index]
        title = _clean_title(named)
        if _names_something(title, named):
            return SearchSubject(
                title=title,
                year=release_year_from_path(relative_path),
                is_episode=False,
                # The same file name in two folders is one film kept twice; the same folder name may be two films.
                group_key=segments[index] if index == len(segments) - 1 else "/".join(segments[: index + 1]),
            )
    return None


def _series_start_year(segment: str) -> int | None:
    """
    The first year of a span like "(1997 – 2023)".

    Used only as a hint for picking the right show out of a search result, never
    written down as a release year: it says when the series began, which is not
    when the episode in hand came out.
    """
    match = re.search(_YEAR + r"\s*" + _DASH, strip_technical_tokens(segment))
    if match is None:
        return None
    value = int(re.match(_YEAR, match.group(0)).group(0))  # type: ignore[union-attr]
    return value if _plausible(value) else None
