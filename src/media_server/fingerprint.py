"""Recognising the same file again, cheaply."""

from __future__ import annotations

import hashlib
from pathlib import Path

__all__ = ["CHUNK_BYTES", "fingerprint_file"]

# Enough of each end that two different files sharing both is not a coincidence
# anyone will meet, and small enough that reading it costs a seek, not a wait.
CHUNK_BYTES = 64 * 1024

# 16 bytes is 32 hex characters, which is what the column holds. A wider digest
# would buy collision resistance this is explicitly not claiming.
_DIGEST_BYTES = 16


def fingerprint_file(path: Path, size: int | None = None) -> str | None:
    """The fingerprint of one file, or None when it cannot be read."""
    try:
        if size is None:
            size = path.stat().st_size
        digest = hashlib.blake2b(digest_size=_DIGEST_BYTES)
        digest.update(str(size).encode("ascii"))
        with path.open("rb") as handle:
            head = handle.read(CHUNK_BYTES)
            digest.update(head)
            # Only seek for a tail that is not already in the head; a file
            # smaller than one chunk has been read in full by the line above.
            if size > CHUNK_BYTES:
                handle.seek(max(CHUNK_BYTES, size - CHUNK_BYTES))
                digest.update(handle.read(CHUNK_BYTES))
        return digest.hexdigest()
    except OSError:
        # A file that cannot be read is left without a fingerprint rather than
        # given a wrong one; the next scan will try it again.
        return None
