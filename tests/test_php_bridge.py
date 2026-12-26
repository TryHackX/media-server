from __future__ import annotations

import base64
import time

from php_runner import php

from media_server.security import open_grant


def _key(transfer_key: bytes) -> str:
    return base64.urlsafe_b64encode(transfer_key).rstrip(b"=").decode("ascii")


def test_php_bridge_token_is_compatible(transfer_key: bytes) -> None:
    token = php("out(TransferToken::file($data['key'], 'music', 'Artist/Album/song.flac', 'song.flac', true, 300, '7'));", key=_key(transfer_key))

    grant = open_grant(
        token,
        key=transfer_key,
        clock_skew_seconds=5,
        now=int(time.time()),
    )
    assert grant.items[0].path == "Artist/Album/song.flac"
    assert grant.disposition == "inline"
    assert grant.subject == "7"


def test_php_bridge_seals_stream_and_download_caps(transfer_key: bytes) -> None:
    inline_video, attachment, archive = php("""
    $k = $data['key'];
    out([TransferToken::file($k, 'movies', 'film.mkv', 'film.mkv', true, 900, '7', 3, 4, 'compat'),
         TransferToken::file($k, 'music', 'a.flac', 'a.flac', false, 300, '7', 0, 4),
         TransferToken::archive($k, [['root' => 'music', 'path' => 'a.flac']], 'x.zip', 300, '7', 2)]);
    """, key=_key(transfer_key))

    def opened(token: str):
        return open_grant(token, key=transfer_key, clock_skew_seconds=5, now=int(time.time()))

    # A compatibility grant carries the stream cap but never the download cap.
    assert opened(inline_video).max_streams == 3
    assert opened(inline_video).max_downloads == 0
    assert opened(attachment).max_downloads == 4
    assert opened(attachment).max_streams == 0
    assert opened(archive).kind == "archive"
    assert opened(archive).max_downloads == 2


def test_php_bridge_seals_the_purpose_python_enforces(transfer_key: bytes) -> None:
    """The bridge names what each grant is for, and refuses a purpose that does not fit."""
    play, download, thumb, compat, archive, refused = php("""
    $k = $data['key'];
    $refused = [];
    // Each of these must be refused before a token exists.
    foreach ([[true, 0, 'download'], [false, 0, 'play'], [false, 0, 'compat'], [true, 2, 'play'], [true, 0, 'nope']] as [$inline, $streams, $purpose]) {
        try {
            TransferToken::file($k, 'music', 'a.flac', 'a.flac', $inline, 300, '7', $streams, 0, $purpose);
            $refused[] = false;
        } catch (InvalidArgumentException) {
            $refused[] = true;
        }
    }
    out([TransferToken::file($k, 'music', 'a.flac', 'a.flac', true),
         TransferToken::file($k, 'music', 'a.flac', 'a.flac', false),
         TransferToken::file($k, 'music', 'a.flac', 'a.flac', true, 300, '7', 0, 0, 'thumb'),
         TransferToken::file($k, 'movies', 'f.mkv', 'f.mkv', true, 900, '7', 2, 0, 'compat'),
         TransferToken::archive($k, [['root' => 'music', 'path' => 'a.flac']], 'x.zip'), $refused]);
    """, key=_key(transfer_key))

    def uses(token: str) -> frozenset[str]:
        return open_grant(token, key=transfer_key, clock_skew_seconds=5, now=int(time.time())).uses

    assert uses(play) == {"play"}
    assert uses(download) == {"download"}
    assert uses(thumb) == {"thumb"}
    assert uses(compat) == {"compat"}
    assert uses(archive) == {"download"}
    assert refused == [True] * 5
