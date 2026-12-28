"""Asking Filmweb what a film is, and deciding whether to believe the answer."""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from .naming import SearchSubject
from .told import ToldError

__all__ = [
    "Candidate",
    "FilmwebClient",
    "FilmwebError",
    "FilmwebUnavailable",
    "Match",
    "best_match",
    "score_candidate",
]

_BASE = "https://www.filmweb.pl/api/v1"

# The site answers in Polish or English depending on this header, and the genre dictionary seeded by migration 029
# carries both spellings, so only the ids are actually read off a response — the locale just has to be a valid one.
_LOCALE = "pl_PL"

_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TryHackXMediaServer/1.0"

# Confidence at or above which a match is written into the catalogue unattended, and the margin by which it must beat
# the runner-up.
ACCEPT_CONFIDENCE = 82
ACCEPT_MARGIN = 12

# Below this a candidate is not even worth showing as an alternative — and when the best one is below it, there is
# nothing to review: the work is recorded as found nowhere, instead of offering "Asterix" for a trailer of something
# else.
OFFER_CONFIDENCE = 30

# How far a file's runtime may stray from the catalogue's and still be the same film when title and year agree
# exactly: director's cuts, extended editions and PAL speed-up (Gladiator, 155 min, ships at 171) — but not a 2-minute
# trailer.
SOLE_MATCH_RUNTIME_SLACK = 30

# How close a search hit's name has to be before its full record is worth fetching, and how many are read at most.
_PREVIEW_THRESHOLD = 0.55
_MAX_PREVIEWS = 4


class FilmwebError(ToldError):
    """This lookup cannot be answered: the request failed or the answer made no sense."""


class FilmwebUnavailable(FilmwebError):
    """Filmweb itself did not answer — the network, a timeout, a 5xx, a 429, a refusal to us (403) or a page in place of data."""


# HTTP answers that mean "not now" rather than "not this".
_UNAVAILABLE_STATUSES = frozenset({401, 403, 408, 425, 429, 451, 500, 502, 503, 504, *range(520, 527)})
# The longest wait Filmweb may ask for ("Retry-After") that is worth sitting out in the middle of a run.
_LONGEST_WAIT = 60


@dataclass(frozen=True)
class Candidate:
    filmweb_id: int
    entity: str  # "film" or "serial"
    title: str
    original_title: str
    year: int | None
    duration_minutes: int | None
    genre_ids: tuple[int, ...]

    @property
    def url(self) -> str:
        return f"https://www.filmweb.pl/{'serial' if self.entity == 'serial' else 'film'}/-0-{self.filmweb_id}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "filmweb_id": self.filmweb_id,
            "entity": self.entity,
            "title": self.title,
            "original_title": self.original_title,
            "year": self.year,
            "duration_minutes": self.duration_minutes,
            "genre_ids": list(self.genre_ids),
            "url": self.url,
        }


def candidates_from_stored(rows: list[dict[str, Any]]) -> list[Candidate]:
    """Candidates as `media_title_lookups.candidates_json` keeps them; unreadable rows are skipped."""
    candidates: list[Candidate] = []
    for row in rows:
        try:
            candidates.append(Candidate(
                filmweb_id=int(row["filmweb_id"]),
                entity=str(row.get("entity") or "film"),
                title=str(row.get("title") or ""),
                original_title=str(row.get("original_title") or ""),
                year=int(row["year"]) if row.get("year") else None,
                duration_minutes=int(row["duration_minutes"]) if row.get("duration_minutes") else None,
                genre_ids=tuple(int(genre) for genre in row.get("genre_ids") or ()),
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return candidates


@dataclass
class Match:
    """The outcome of one lookup: what won, how sure, and what else was close."""

    candidate: Candidate | None
    confidence: int
    reasons: list[str] = field(default_factory=list)
    alternatives: list[tuple[Candidate, int]] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return self.candidate is not None and self.confidence >= ACCEPT_CONFIDENCE


def _fold(text: str) -> str:
    """A title reduced to what two spellings of it have in common."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = text.replace("ł", "l").replace("Ł", "L")
    text = re.sub(r"[\W_]+", " ", text.casefold())
    # Leading articles move around between languages and catalogues.
    text = re.sub(r"^(?:the|a|an)\s+", "", text)
    return re.sub(r"\s+", " ", text).strip()


# A part number at the end of a title: "Scary Movie 2", "Rocky IV", "Kill Bill Vol 2", "Harry Potter czesc 1".
_PART = re.compile(
    r"^(?P<base>.+?)(?:\s+(?:part|vol|volume|chapter|cz|czesc|rozdzial))?\s+"
    r"(?P<number>\d{1,2}|ii|iii|iv|v|vi|vii|viii|ix|x)$"
)
_ROMAN = {"ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}


def _part(folded: str) -> tuple[str, int]:
    """A folded title split into the series name and its part number (1 when unnumbered)."""
    match = _PART.match(folded)
    if not match:
        return folded, 1
    number = match.group("number")
    return match.group("base"), int(number) if number.isdigit() else _ROMAN[number]


def other_part(left: str, right: str) -> bool:
    """Two titles of the same series with different part numbers."""
    left_base, left_number = _part(_fold(left))
    right_base, right_number = _part(_fold(right))
    return bool(left_base) and left_base == right_base and left_number != right_number


def _similarity(left: str, right: str) -> float:
    left, right = _fold(left), _fold(right)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    if other_part(left, right):
        return 0.5
    ratio = SequenceMatcher(None, left, right).ratio()
    # "Batman" against "Batman Forever" is a real containment rather than a coincidence, but it is still not an
    # identity, so it is capped below one.
    if min(len(left), len(right)) > 3 and (f" {left} " in f" {right} " or f" {right} " in f" {left} "):
        ratio = max(ratio, 0.88)
    return ratio


_BETWEEN_TITLES = re.compile(r"\s+[-‐‑‒–—―]\s+")


def _pairs_of_titles(name: str) -> list[tuple[str, str]]:
    return [(name[: dash.start()], name[dash.end() :]) for dash in _BETWEEN_TITLES.finditer(name)]


def _titles_in(name: str) -> list[str]:
    pairs = _pairs_of_titles(name)
    middle = pairs[max(0, len(pairs) - 1) // 2 : len(pairs) // 2 + 1]
    return list(dict.fromkeys(title for pair in middle for title in pair))


def _both_titles(name: str, candidate: Candidate) -> float:
    titles = (candidate.title, candidate.original_title)
    return max(
        (
            min(_similarity(left, one), _similarity(right, other))
            for left, right in _pairs_of_titles(name)
            for one, other in (titles, titles[::-1])
        ),
        default=0.0,
    )


def _name_agreement(name: str, candidate: Candidate) -> float:
    return max(_similarity(name, candidate.title), _similarity(name, candidate.original_title), _both_titles(name, candidate))


def _likest(title: str, hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    near = [hit for hit in hits if _similarity(title, hit["title"]) >= _PREVIEW_THRESHOLD]
    # The likest first, whatever order the page has them in: the film itself may stand behind all its sequels.
    return sorted(near, key=lambda hit: _similarity(title, hit["title"]), reverse=True)


class FilmwebClient:
    """A polite, cached, blocking reader of the two endpoints above."""

    def __init__(
        self,
        *,
        cache_path: Path,
        min_interval: float = 1.0,
        timeout_seconds: float = 15.0,
        cache_ttl_seconds: float = 30 * 24 * 3600,
        opener: Any = None,
        retries: int = 1,
        retry_pause: float = 5.0,
        sleep: Any = None,
    ) -> None:
        self._cache_path = cache_path
        self._min_interval = max(0.0, min_interval)
        self._timeout = timeout_seconds
        self._ttl = cache_ttl_seconds
        self._opener = opener or urllib.request.urlopen
        self._retries = max(0, retries)
        self._retry_pause = max(0.0, retry_pause)
        self._sleep = sleep or time.sleep
        self._last_request = 0.0
        self.requests_made = 0

    def _cache_file(self, key: str) -> Path:
        """One file per key, whatever the key is written in."""
        readable = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")[:60]
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]
        return self._cache_path / (f"{readable}-{digest}.json" if readable else f"{digest}.json")

    def _read_cache(self, key: str) -> Any | None:
        path = self._cache_file(key)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(raw, dict) or "stored_at" not in raw:
            return None
        try:
            stored_at = float(raw["stored_at"])
        except (TypeError, ValueError):
            return None
        if time.time() - stored_at > self._ttl:
            return None
        return raw.get("body")

    def _forget(self, key: str) -> None:
        """Drop one cached answer — one that could not be read must not be read again for a month."""
        try:
            self._cache_file(key).unlink(missing_ok=True)
        except OSError:
            pass

    def _write_cache(self, key: str, body: Any) -> None:
        try:
            self._cache_path.mkdir(parents=True, exist_ok=True)
            self._cache_file(key).write_text(
                json.dumps({"stored_at": time.time(), "body": body}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            # A cache that cannot be written is a slower lookup, not a failure.
            pass

    def _get(self, path: str, cache_key: str) -> Any:
        cached = self._read_cache(cache_key)
        if cached is not None:
            return cached

        wait = self._min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            self._sleep(wait)

        request = urllib.request.Request(
            _BASE + path,
            headers={
                "Accept": "application/json",
                "X-Locale": _LOCALE,
                "User-Agent": _USER_AGENT,
            },
        )
        # One more try after a pause for a failure that is Filmweb's rather than
        # the record's: a dropped connection should not cost the work a day.
        pause = 0
        for attempt in range(1 + self._retries):
            try:
                with self._opener(request, timeout=self._timeout) as response:
                    payload = response.read()
                break
            except urllib.error.HTTPError as exc:
                if exc.code not in _UNAVAILABLE_STATUSES:
                    raise FilmwebError("Filmweb odmówił odpowiedzi", f"HTTP {exc.code}") from exc
                failure: FilmwebError = FilmwebUnavailable("Filmweb nie odpowiada", f"HTTP {exc.code}")
                asked = (exc.headers or {}).get("Retry-After") or ""
                pause = int(asked) if asked.isdigit() else 0
                if pause > _LONGEST_WAIT:
                    raise failure from exc
            except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
                failure = FilmwebUnavailable("Filmweb nie odpowiada", repr(exc))
            except ValueError as exc:
                raise FilmwebError("Filmweb odmówił odpowiedzi", str(exc)) from exc
            finally:
                self._last_request = time.monotonic()
                self.requests_made += 1
            if attempt >= self._retries:
                raise failure
            self._sleep(max(pause, self._retry_pause * (attempt + 1)))

        try:
            body = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise FilmwebUnavailable("Nie udało się odczytać odpowiedzi Filmwebu", "JSON") from exc
        self._write_cache(cache_key, body)
        return body

    def search(self, title: str, *, limit: int = 6) -> list[dict[str, Any]]:
        """Raw search hits for a phrase: films and series, people dropped."""
        query = title.strip()
        if not query:
            return []
        cache_key = f"search-{unicodedata.normalize('NFKC', query).casefold()}"
        body = self._get("/live/search?query=" + urllib.parse.quote(query, safe=""), cache_key)
        hits = []
        try:
            found = (body or {}).get("searchHits", []) if isinstance(body, dict) else []
            for hit in found or []:
                if not isinstance(hit, dict):
                    continue
                entity = str(hit.get("type") or "")
                if entity not in {"film", "serial"} or not hit.get("id"):
                    continue
                hits.append({"id": int(hit["id"]), "entity": entity, "title": str(hit.get("matchedTitle") or "")})
                if len(hits) >= limit:
                    break
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            # An answer in a shape nobody expected. It is not kept: read back from
            # the cache it would fail this lookup the same way for a month.
            self._forget(cache_key)
            raise FilmwebError("Nie udało się odczytać odpowiedzi Filmwebu", repr(exc)) from exc
        return hits

    def lookup(self, subject: SearchSubject, *, duration_ms: int | None = None) -> Match:
        """One subject, start to finish: search, read the plausible hits, decide."""
        hits = self.search(subject.title)
        candidates = self._read(_likest(subject.title, hits) or hits)
        match = best_match(subject, candidates, duration_ms=duration_ms)
        for title in _titles_in(subject.title):
            if match.accepted:
                break
            known = {candidate.filmweb_id for candidate in candidates}
            others = [hit for hit in _likest(title, self.search(title)) if hit["id"] not in known]
            candidates += [found for found in self._read(others) if _both_titles(subject.title, found) >= _PREVIEW_THRESHOLD]
            match = best_match(subject, candidates, duration_ms=duration_ms)
        return match

    def _read(self, hits: list[dict[str, Any]]) -> list[Candidate]:
        candidates = []
        unread: FilmwebError | None = None
        for hit in hits[:_MAX_PREVIEWS]:
            try:
                candidate = self.preview(hit["id"], hit["entity"])
            except FilmwebUnavailable:
                raise
            except FilmwebError as error:
                # One unreadable candidate is one candidate fewer, not a failed lookup: the others are still evidence,
                # and the bars that guard the catalogue still apply to whichever of them wins.
                unread = error
                continue
            if candidate is not None:
                candidates.append(candidate)
        if unread is not None and not candidates:
            raise unread
        return candidates

    def preview(self, filmweb_id: int, entity: str) -> Candidate | None:
        """One title's year, runtime, genres and both spellings of its name."""
        cache_key = f"preview-{filmweb_id}"
        body = self._get(f"/film/{filmweb_id}/preview", cache_key)
        if not isinstance(body, dict):
            return None
        try:
            title = str((body.get("title") or {}).get("title") or "")
            original = str((body.get("originalTitle") or {}).get("title") or "")
            genre_ids = tuple(
                int(genre["id"]) for genre in body.get("genres") or [] if isinstance(genre, dict) and genre.get("id")
            )
            duration = body.get("duration")
            return Candidate(
                filmweb_id=filmweb_id,
                entity=str(body.get("entityName") or entity),
                title=title or original,
                original_title=original or title,
                year=int(body["year"]) if body.get("year") else None,
                duration_minutes=int(duration) if duration else None,
                genre_ids=genre_ids,
            )
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            # A year of "2006-2010", a title that is a string instead of an
            # object: not ours to guess at. Not kept either — see search().
            self._forget(cache_key)
            raise FilmwebError("Nie udało się odczytać odpowiedzi Filmwebu", f"{filmweb_id}: {exc!r}") from exc


def score_candidate(
    subject: SearchSubject,
    candidate: Candidate,
    *,
    duration_ms: int | None = None,
) -> tuple[int, list[str]]:
    """How far a candidate agrees with what is already known, from 0 to 100."""
    reasons: list[str] = []

    name = _name_agreement(subject.title, candidate)
    score = name * 60.0
    reasons.append(f"title {name:.0%}")
    if name <= 0.5 and (
        other_part(subject.title, candidate.title) or other_part(subject.title, candidate.original_title)
    ):
        reasons.append("another part of the series")

    expected_entity = "serial" if subject.is_episode else "film"
    if candidate.entity != expected_entity:
        # A series and the film made from it share a name and nothing else.
        score -= 25.0
        reasons.append(f"wrong kind ({candidate.entity})")

    if subject.year and candidate.year:
        gap = abs(subject.year - candidate.year)
        if gap == 0:
            score += 22.0
            reasons.append("year exact")
        elif gap == 1:
            # A film released in December reaches Poland in January.
            score += 12.0
            reasons.append("year ±1")
        else:
            score -= min(30.0, 8.0 * gap)
            reasons.append(f"year off by {gap}")
    elif subject.year or candidate.year:
        reasons.append("year unknown on one side")

    # Runtime is the witness the file itself provides, so it is worth as much as the year — but only for a film.
    if duration_ms and candidate.duration_minutes and not subject.is_episode:
        measured = duration_ms / 60000.0
        gap = abs(measured - candidate.duration_minutes)
        if gap <= 2:
            score += 22.0
            reasons.append("runtime matches")
        elif gap <= 6:
            score += 10.0
            reasons.append(f"runtime ~{gap:.0f} min out")
        else:
            score -= min(35.0, gap)
            reasons.append(f"runtime {gap:.0f} min out")
    elif not subject.is_episode:
        reasons.append("runtime not comparable")

    return max(0, min(100, round(score))), reasons


def _sole_exact(subject: SearchSubject, candidate: Candidate, runner_up: int, duration_ms: int | None) -> bool:
    """Exact title, exact year, a film for a film, and no rival worth offering."""
    if runner_up >= OFFER_CONFIDENCE or subject.is_episode or candidate.entity != "film":
        return False
    if not subject.year or candidate.year != subject.year:
        return False
    if _name_agreement(subject.title, candidate) < 1.0:
        return False
    if duration_ms and candidate.duration_minutes:
        return abs(duration_ms / 60000.0 - candidate.duration_minutes) <= SOLE_MATCH_RUNTIME_SLACK
    return True


def best_match(
    subject: SearchSubject,
    candidates: list[Candidate],
    *,
    duration_ms: int | None = None,
) -> Match:
    """The candidate to believe, if any, and everything else worth offering."""
    if not candidates:
        return Match(candidate=None, confidence=0, reasons=["nothing found"])

    ranked = sorted(
        ((candidate, *score_candidate(subject, candidate, duration_ms=duration_ms)) for candidate in candidates),
        key=lambda row: row[1],
        reverse=True,
    )
    winner, confidence, reasons = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0
    alternatives = [(candidate, value) for candidate, value, _ in ranked[1:] if value >= OFFER_CONFIDENCE]

    if confidence < OFFER_CONFIDENCE:
        return Match(candidate=None, confidence=confidence, reasons=[*reasons, "no plausible candidate"])

    if confidence < ACCEPT_CONFIDENCE and _sole_exact(subject, winner, runner_up, duration_ms):
        reasons = [*reasons, "exact title and year, nothing else close"]
        confidence = ACCEPT_CONFIDENCE

    if confidence >= ACCEPT_CONFIDENCE and (confidence - runner_up) < ACCEPT_MARGIN:
        reasons = [*reasons, f"too close to call ({confidence} vs {runner_up})"]
        # Reported below the bar on purpose: the number is what decides whether
        # this is written unattended, and this one must not be.
        confidence = min(confidence, ACCEPT_CONFIDENCE - 1)
        # The alternatives the same way.
        alternatives = [(candidate, min(value, confidence)) for candidate, value in alternatives]

    return Match(candidate=winner, confidence=confidence, reasons=reasons, alternatives=alternatives)
