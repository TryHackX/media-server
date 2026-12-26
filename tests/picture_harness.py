"""A stand-in for FFmpeg drawing picture subtitles."""
from __future__ import annotations

import asyncio
import re
import struct
import zlib
from pathlib import Path

from media_tools import item_of

from media_server.paths import ResolvedItem


def _showinfo(index: int, seconds: float, checksum: str, stdev: float) -> str:
    return (
        f"[Parsed_showinfo_0 @ 00] n:{index:4d} pts: {int(seconds * 1e6):9d} pts_time:{seconds} "
        f"duration: 0 duration_time:0 fmt:bgra s:1920x808 i:P iskey:0 type:? "
        f"checksum:{checksum} plane_checksum:[{checksum}] mean:[3] stdev:[{stdev}]\n"
    )


def _png(width: int, height: int, pixels: bytes, *, colour: int = 6) -> bytes:
    """A real PNG, the way FFmpeg's encoder writes one: 8-bit RGBA, no filter."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    stride = width * 4
    rows = b"".join(b"\x00" + pixels[row * stride : (row + 1) * stride] for row in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, colour, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def _picture(checksum: str) -> bytes:
    """The picture a fake frame shows: transparent for a clear, its checksum's bytes otherwise."""
    if set(checksum) == {"0"}:
        return _png(4, 2, bytes(32))
    return _png(4, 2, (checksum.encode("ascii") * 4)[:32])


def _cue(checksum: str, start: float = 1.0, end: float = 3.0) -> list[tuple[float, str, float]]:
    """What sub2video emits for one PGS cue: a clear, the picture, the re-sent picture, the wipe."""
    return [(start, "00000000", 0.0), (start, checksum, 14.7), (end, checksum, 14.7), (end, "00000000", 0.0)]


class _FakeFFmpeg:
    def __init__(
        self,
        frames: dict[int, list[tuple[float, str, float]]],
        *,
        packets: dict[int, int] | None = None,
        extraction_fails: bool = False,
        sup_refuses: bool = False,
        gate: asyncio.Event | None = None,
        authored: dict[int, tuple[int, int]] | None = None,
    ) -> None:
        self.frames = frames
        self.packets = packets or {}
        self.extraction_fails = extraction_fails
        # Raw .sup refusing a packet the way it did on a Blu-ray .m2ts.
        self.sup_refuses = sup_refuses
        # The size each copied track was drawn at, as `ffmpeg -i copy` reports it.
        self.authored = authored or {}
        self.gate = gate
        self.started = asyncio.Event() if gate is not None else None
        self.calls: list[tuple[str, list[str]]] = []

    async def __call__(self, command: list[str], *, timeout: float, background: bool, what: str) -> tuple[int, str]:
        self.calls.append((what, list(command)))
        if what == "Subtitle probe":
            inputs = [command[position + 1] for position, argument in enumerate(command) if argument == "-i"]
            lines = []
            for number, path in enumerate(inputs):
                size = self.authored.get(int(Path(path).stem))
                if size is not None:
                    lines.append(f"  Stream #{number}:0: Subtitle: hdmv_pgs_subtitle (pgssub), {size[0]}x{size[1]}")
            return 1, "\n".join(lines) + "\nAt least one output file must be specified\n"
        source = command[command.index("-i") + 1]
        if what == "Subtitle extraction":
            outputs = [position for position, argument in enumerate(command) if argument == "-f"]
            if self.extraction_fails or (self.sup_refuses and any(command[p + 1] == "sup" for p in outputs)):
                return 1, "[out#3/sup @ 0000] Error muxing a packet\n"
            lines = []
            for output, position in enumerate(outputs):
                muxer, target = command[position + 1], command[position + 2]
                if muxer == "null":
                    lines.append(f"[out#{output}/null @ 0000]   Total: 999 packets (1 bytes) muxed")
                    continue
                track = int(Path(target).stem)
                Path(target).write_bytes(b"copy")
                count = self.packets.get(track, 4)
                lines.append(f"[out#{output}/{muxer} @ 0000]   Total: {count} packets (10 bytes) muxed")
            return 0, "\n".join(lines) + "\n"
        graph = command[command.index("-filter_complex") + 1]
        if Path(source).parent.parent.name == "work":
            track = int(Path(source).stem)
        else:
            track = int(re.match(r"\[0:s:(\d+)\]", graph).group(1))
        if self.gate is not None:
            self.started.set()
            await self.gate.wait()
        directory = Path(command[-1]).parent
        stderr = ""
        for index, (seconds, checksum, stdev) in enumerate(self.frames[track]):
            (directory / f"{index + 1:06d}.png").write_bytes(_picture(checksum))
            stderr += _showinfo(index, seconds, checksum, stdev)
        return 0, stderr


def _media(tmp_path: Path, name: str) -> ResolvedItem:
    film = tmp_path / "media" / name
    film.parent.mkdir(parents=True, exist_ok=True)
    film.write_bytes(b"film")
    return item_of(film)


def _pgs(*indices: int) -> list[dict]:
    return [{"index": index, "codec": "hdmv_pgs_subtitle", "image": True} for index in indices]
