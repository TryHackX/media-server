"""Uploaded playlists and ratings files (integrations/php/PlaylistParser.php).

An uploaded file is the one input to this server that a stranger could have
written, so these cases are as much about what the parser refuses as about what
it reads: an oversized upload, a million entries, and an XML file carrying an
external entity are all things a playlist can be.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from php_runner import php


def _parse(body: str | bytes) -> dict:
    """The result of one document, or the refusal. Bytes in a file of their own: text on Windows turns a CRLF into CR CRLF."""
    with tempfile.TemporaryDirectory() as folder:
        document = Path(folder) / "upload.bin"
        document.write_bytes(body.encode("utf-8") if isinstance(body, str) else body)
        return php("""
        try {
            $parsed = PlaylistParser::parse(file_get_contents($data['document']));
            out(['ok' => true, 'count' => count($parsed['entries']), 'entries' => array_slice($parsed['entries'], 0, 100)] + $parsed);
        } catch (BridgeException $error) {
            out(['ok' => false, 'error' => $error->getMessage()]);
        }
        """, document=str(document))


def test_our_own_m3u_round_trips() -> None:
    parsed = _parse(
        "#EXTM3U\n"
        "#TRYHACKX-SOURCE:ms-0123\n"
        "#EXTINF:245,Artist - Title\n"
        "#TRYHACKX-FINGERPRINT:0123456789abcdef0123456789abcdef\n"
        "tryhackx:item:42\n"
    )
    assert parsed["ok"] and parsed["kind"] == "playlist"
    entry = parsed["entries"][0]
    assert entry["item_id"] == 42 and entry["source"] == "ms-0123"
    assert entry["fingerprint"] == "0123456789abcdef0123456789abcdef"
    assert entry["label"] == "Artist - Title"


def test_a_foreign_playlist_keeps_the_name_and_drops_the_path() -> None:
    # Somebody else's path points into somebody else's library; only the name
    # travels, and storing the rest would be keeping a stranger's directory tree.
    parsed = _parse("#EXTM3U\nC:\\Music\\Album\\01 - Intro.mp3\n../rel/02 - Outro.flac\n")
    assert [entry["file_names"] for entry in parsed["entries"]] == [["01 - Intro.mp3"], ["02 - Outro.flac"]]
    assert all(entry["item_id"] is None for entry in parsed["entries"])


@pytest.mark.parametrize(("line", "names"), [
    ("/m/The Who/Who Are You?.mp3", ["Who Are You?.mp3"]),
    ("D:\\Muzyka\\100% live.mp3", ["100% live.mp3"]),
    ("Album/01%20-%20Intro%3F.mp3", ["01%20-%20Intro%3F.mp3", "01 - Intro?.mp3"]),
    ("http://host/x/a%20b.mp3?token=1", ["a b.mp3"]),
    ("file:///D:/Muzyka/01%20-%20Zebra.mp3#t=5", ["01 - Zebra.mp3"]),
    ("https://host/stream/?id=5", []),
])
def test_a_path_keeps_every_character_and_an_address_is_read_as_one(line: str, names: list[str]) -> None:
    entry = _parse(f"#EXTM3U\n{line}\n")["entries"][0]
    assert entry["file_names"] == names and entry["label"] == (names[-1] if names else line)


def test_xspf_reads_identifier_and_fingerprint() -> None:
    parsed = _parse(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<playlist version="1" xmlns="http://xspf.org/ns/0/"><trackList>'
        "<track><identifier>tryhackx:item:7</identifier><title>Song</title><creator>Band</creator>"
        '<meta rel="urn:tryhackx:fingerprint">abcdefabcdefabcdefabcdefabcdefab</meta></track>'
        "</trackList></playlist>"
    )
    entry = parsed["entries"][0]
    assert entry["item_id"] == 7
    assert entry["fingerprint"] == "abcdefabcdefabcdefabcdefabcdefab"
    assert entry["label"] == "Band - Song"


def _track(*fields: str) -> dict:
    return _parse('<?xml version="1.0"?><playlist version="1" xmlns="http://xspf.org/ns/0/"><meta rel="urn:tryhackx:source">ms-9</meta><trackList><track>'
                  + "".join(fields) + "</track></trackList></playlist>")["entries"][0]


def test_an_address_another_program_made_up_does_not_hide_the_file() -> None:
    foreign = "<identifier>http://musicbrainz.org/recording/1</identifier>"
    place = "<location>file:///D:/Muzyka/01%20-%20Zebra.mp3</location>"
    assert _track(foreign, place)["file_names"] == ["01 - Zebra.mp3"]
    assert _track(foreign)["file_names"] == ["1"]
    ours = _track("<identifier>tryhackx:item:7</identifier>", place)
    assert (ours["item_id"], ours["file_names"], ours["source"]) == (7, [], "ms-9")


def test_an_xspf_cut_in_half_is_refused_rather_than_half_read() -> None:
    assert _parse('<?xml version="1.0"?><playlist><trackList><track><title>A</title></track><track><ti')["ok"] is False


def test_an_external_entity_reads_nothing_off_disk(tmp_path: Path) -> None:
    """
    The reason XSPF is parsed as XML with entity substitution left off.

    An uploaded document the server parses is the classic place to smuggle an
    entity that opens a local file, or one that unfolds into gigabytes. A
    playlist has no use for either, so a document that declares any is refused.
    """
    assert _parse('<?xml version="1.0"?><!DOCTYPE p [<!ENTITY a "ha"><!ENTITY b "&a;&a;">]>'
                  "<playlist><trackList><track><title>&b;</title></track></trackList></playlist>")["ok"] is False
    secret = tmp_path / "secret.txt"
    secret.write_text("of this machine", encoding="utf-8")
    parsed = _parse(
        f'<?xml version="1.0"?><!DOCTYPE p [<!ENTITY x SYSTEM "{secret.as_uri()}">]>'
        '<playlist xmlns="http://xspf.org/ns/0/"><trackList><track><title>&x;</title></track>'
        "</trackList></playlist>"
    )
    assert parsed["ok"] is False and "entries" not in parsed


def test_csv_survives_the_bom_and_reads_columns_by_name() -> None:
    parsed = _parse(
        "\ufeffmedia_item_id,fingerprint,media_kind,title,artist,rating,favorite\r\n"
        '42,0123456789abcdef0123456789abcdef,audio,"Song, with comma","Band",4.5,1\r\n'
    )
    assert parsed["kind"] == "ratings"
    entry = parsed["entries"][0]
    # The BOM our own export writes for Excel must not become part of the first
    # column's name, or the id is never found.
    assert entry["item_id"] == 42
    assert "Song, with comma" in entry["label"]
    assert entry["rating"] == 4.5
    assert entry["favorite"] is True


def test_columns_in_a_foreign_order_are_still_read_correctly() -> None:
    # Reading the fourth field because ours happens to be the artist there is
    # how an import writes a rating of "Depeche Mode".
    parsed = _parse("favorite,rating,title,media_item_id\r\n1,3.5,Whatever,99\r\n")
    entry = parsed["entries"][0]
    assert entry["item_id"] == 99
    assert entry["rating"] == 3.5


SHEET = [
    ["media_item_id", "fingerprint", "title", "artist", "rating", "favorite", "source"],
    ["7", "", "Zażółć; gęślą", "Jaźń", "4,5", "0", "ms-1"],
    ["8", "", "'=1+1", "", "", "1", "ms-1"],
]


@pytest.mark.parametrize("separator", [";", "\t"])
@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp1250"])
def test_ratings_saved_by_a_polish_spreadsheet_are_still_ratings(separator: str, encoding: str) -> None:
    lines = [separator.join(f'"{field}"' if ";" in field else field for field in row) for row in SHEET]
    parsed = _parse("\r\n".join(lines).encode(encoding))
    assert parsed["kind"] == "ratings"
    assert [(entry["item_id"], entry["label"], entry["rating"], entry["favorite"], entry["source"]) for entry in parsed["entries"]] == [
        (7, "Jaźń - Zażółć; gęślą", 4.5, False, "ms-1"), (8, "=1+1", None, True, "ms-1")]


def test_a_row_stating_neither_rating_nor_favourite_is_dropped() -> None:
    parsed = _parse("media_item_id,title,rating,favorite\r\n43,Other,,0\r\n")
    assert parsed["entries"] == []


def test_only_our_own_ratings_json_is_accepted() -> None:
    ours = json.dumps(
        {
            "format": "tryhackx-media-ratings",
            "version": 1,
            "source": "ms-5",
            "entries": [{"media_item_id": 5, "title": "T", "rating": 5.0, "favorite": True}, {"media_item_id": 6, "favorite": True}],
        }
    )
    assert [(entry["item_id"], entry["source"], entry["rating"]) for entry in _parse(ours)["entries"]] == [(5, "ms-5", 5.0), (6, "ms-5", None)]
    assert _parse('{"format":"something-else","entries":[]}')["ok"] is False


def test_an_empty_upload_is_refused() -> None:
    assert _parse("")["ok"] is False


def test_an_oversized_upload_is_refused_before_it_is_parsed() -> None:
    assert _parse("x" * (20 * 1024 * 1024 + 1))["ok"] is False


def test_too_many_entries_are_capped_and_said_so() -> None:
    # Silently keeping the first of them would look like a complete import.
    parsed = _parse("#EXTM3U\n" + "tryhackx:item:1\n" * 50050)
    assert parsed["count"] == 50000
    assert parsed["truncated"] is True
