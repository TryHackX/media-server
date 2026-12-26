"""A whole installation for a real browser: the built pages, the bridge, the transfer service and films.

cd frontend && npm run build && cd ..
python -m pip install playwright
python -m pytest tests/test_browser_film.py --browser
Needs PHP, a database server, FFmpeg on PATH and Chrome or Edge (``MEDIA_SERVER_TEST_BROWSER=msedge``): Playwright's own Chromium
has no H.264 or AAC. The brightness of a film is the number of the second, every sound track is one tone, and the subtitles name
their second. ``Site`` stands in front the way Apache does and can cut a connection, refuse it or let a ticket expire.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

from bridge_harness import PROJECT_ROOT, TEST_PASSWORD, BridgeDatabase, BridgeServer, PhpRunner
from php_runner import unavailable

from media_server.catalog import scan_catalog
from media_server.metadata_worker import run_metadata_worker
from media_server.probe import ffprobe_for

BUILD = PROJECT_ROOT / "public" / "assets" / "build"
APACHE_EXAMPLE = PROJECT_ROOT / "deploy" / "apache" / "media-next.conf.example"
TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2", ".wasm": "application/wasm",
}
EXPIRED = json.dumps({"detail": "Nieprawidłowe lub wygasłe uprawnienie"}).encode("utf-8")

# The luma of second 0 and the step per second; the picture starts over every minute.
FIRST_LUMA = 20
LUMA_STEP = 3
TONES = {"pol": 440, "eng": 880}


def ffmpeg_binary() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        unavailable("FFmpeg nie jest dostępny w PATH")
    return found


def subtitles(seconds: int) -> str:
    lines = []
    for second in range(seconds):
        stamp = f"00:{second // 60:02}:{second % 60:02}"
        lines.append(f"{second + 1}\n{stamp},000 --> {stamp},980\nsekunda {second}\n")
    return "\n".join(lines)


def picture_subtitles(seconds: int) -> bytes:
    """The same as a Blu-ray keeps them: a bar drawn for every other second, as wide as the second says (see ``drawn_caption``)."""
    def segment(at: float, kind: int, body: bytes = b"") -> bytes:
        return b"PG" + struct.pack(">IIBH", int(at * 90000), 0, kind, len(body)) + body

    def screen(at: float, number: int, objects: bytes) -> bytes:
        state = 0x80 if objects else 0x00
        return segment(at, 0x16, struct.pack(">HHBHBBBB", 320, 180, 0x10, number, state, 0, 0, 1 if objects else 0) + objects)

    out = []
    for second in range(0, seconds - 2, 2):
        width = 8 + 2 * (second % 60)
        window = struct.pack(">BBHHHH", 1, 0, 20, 140, width, 20)
        line = bytes((0, 0xC0 | width >> 8, width & 0xFF, 1, 0, 0))
        drawing = struct.pack(">HH", width, 20) + line * 20
        out += [
            screen(second, second, struct.pack(">HBBHH", 0, 0, 0, 20, 140)), segment(second, 0x17, window),
            segment(second, 0x14, bytes((0, 0, 1, 235, 128, 128, 255))),
            segment(second, 0x15, struct.pack(">HBB", 0, 0, 0xC0) + len(drawing).to_bytes(3, "big") + drawing), segment(second, 0x80),
            screen(second + 1.8, second + 1, b""), segment(second + 1.8, 0x17, window), segment(second + 1.8, 0x80),
        ]
    return b"".join(out)


def make_film(
    target: Path,
    *,
    seconds: int = 60,
    codec: str = "h264",
    keyframe_every: int = 10,
    tones: Iterable[str] = ("pol", "eng"),
    embedded_subtitles: bool = True,
    drawn_subtitles: bool = False,
    size: str = "320x180",
    rate: int = 25,
    megabits: int = 0,
) -> Path:
    """A film whose picture, sound and subtitles all say which second it is; ``megabits`` pads it to the weight of a real one."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tones = tuple(tones)
    command = [ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
               "-f", "lavfi", "-i", f"color=black:s={size}:r={rate}:d={seconds},geq=lum={FIRST_LUMA}+{LUMA_STEP}*mod(floor(T)\\,60):cb=128:cr=128"]
    maps = ["-map", "0:v"]
    codecs: list[str] = []
    for index, language in enumerate(tones):
        command += ["-f", "lavfi", "-i", f"sine=frequency={TONES[language]}:sample_rate=48000:duration={seconds}"]
        maps += ["-map", f"{index + 1}:a"]
        codecs += [f"-metadata:s:a:{index}", f"language={language}"]
    source = None
    if drawn_subtitles:
        source = target.with_name(target.stem + ".napisy.sup")
        source.write_bytes(picture_subtitles(seconds))
    elif embedded_subtitles:
        source = target.with_name(target.stem + ".napisy.srt")
        source.write_text(subtitles(seconds), encoding="utf-8")
    if source is not None:
        command += ["-i", str(source)]
        maps += ["-map", f"{len(tones) + 1}:s"]
        codecs += ["-c:s", "copy" if drawn_subtitles else "srt", "-metadata:s:s:0", "language=pol"]
    gop = str(keyframe_every * rate)
    if codec == "h264":
        rate_control = ["-b:v", f"{megabits}M", "-minrate", f"{megabits}M", "-maxrate", f"{megabits}M", "-bufsize", f"{megabits}M",
                        "-x264-params", "nal-hrd=cbr"] if megabits else ["-crf", "18"]
        picture = ["-c:v", "libx264", "-preset", "veryfast", *rate_control, "-pix_fmt", "yuv420p", "-sc_threshold", "0"]
    else:
        picture = ["-c:v", codec, "-q:v", "3"]
    audio = ["-c:a", {".avi": "libmp3lame", ".wmv": "wmav2"}.get(target.suffix, "aac"), "-ac", "2"]
    subprocess.run([*command, *maps, *picture, "-g", gop, "-keyint_min", gop, *audio, *codecs, str(target)],
                   check=True, capture_output=True)
    if source is not None:
        source.unlink()
    return target


def _headers_set(block: str) -> dict[str, str]:
    return dict(re.findall(r'^\s*Header always set (\S+) "([^"]*)"', block, re.M))


@dataclass
class Flow:
    path: str
    query: str
    asked: str
    began: float
    sent: int = 0
    over: bool = False


class _Handler(BaseHTTPRequestHandler):
    """The part Apache plays: files of the build, the bridge and the transfer service under one address."""

    protocol_version = "HTTP/1.1"
    server: "_Server"

    def do_GET(self) -> None:
        self._answer()

    do_HEAD = do_POST = do_DELETE = do_GET

    def log_message(self, *_args: Any) -> None:
        pass

    def _answer(self) -> None:
        site = self.server.site
        url = urlsplit(self.path)
        try:
            if site.silent:
                self._lie_dead()
            if site.unreachable:
                self.connection.shutdown(socket.SHUT_RDWR)
            elif url.path == "/media-next-api":
                self._pass_on(site.bridge.port, self.path)
            elif url.path.startswith("/media-transfer/"):
                self._transfer(url.path, url.query)
            else:
                self._file(url.path)
        except (ConnectionError, OSError, http.client.HTTPException):
            self.close_connection = True

    def _lie_dead(self) -> None:
        site = self.server.site
        with site.lock:
            site.dead.add(self)
        while self in site.dead:
            time.sleep(0.05)
        raise ConnectionResetError

    def _transfer(self, path: str, query: str) -> None:
        site = self.server.site
        if site.reserve is not None:
            query = re.sub(r"\breserve=180\b", f"reserve={site.reserve}", query)
        token = path.rsplit("/", 1)[-1]
        with site.lock:
            expired = token in site.expired
            site.tokens.add(token)
        if expired:
            site.note(self.command, path, query, 403)
            self._send(403, {"Content-Type": "application/json"}, EXPIRED)
            return
        self._pass_on(site.service_port, "/" + path.removeprefix("/media-transfer/") + (f"?{query}" if query else ""), (path, query))

    def _pass_on(self, port: int, path: str, noted: tuple[str, str] | None = None) -> None:
        site = self.server.site
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) or None
        upstream = http.client.HTTPConnection("127.0.0.1", port, timeout=3600)
        headers = {name: value for name, value in self.headers.items() if name.lower() not in {"host", "connection"}}
        with site.lock:
            site.open.add(self)
        try:
            upstream.request(self.command, path, body, headers)
            answer = upstream.getresponse()
            flow = Flow(path, noted[1] if noted else "", self.headers.get("Range", ""), time.monotonic())
            if noted is not None:
                site.note(self.command, *noted, answer.status)
                if self.command == "GET":
                    site.flows.append(flow)
            self.send_response(answer.status)
            for name, value in answer.getheaders():
                if name.lower() not in {"connection", "transfer-encoding", "server", "date"}:
                    self.send_header(name, value)
            sized = answer.getheader("Content-Length") is not None or self.command == "HEAD" or answer.status in {204, 304}
            if not sized:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            while self.command != "HEAD" and (chunk := answer.read1(65536)):
                if self in site.dead:
                    self._lie_dead()
                self.wfile.write(chunk if sized else b"%x\r\n%s\r\n" % (len(chunk), chunk))
                flow.sent += len(chunk)
            if not sized:
                self.wfile.write(b"0\r\n\r\n")
            flow.over = True
        finally:
            with site.lock:
                site.open.discard(self)
            upstream.close()

    def _file(self, path: str) -> None:
        if re.fullmatch(r"/account/[^/]+/?", path):
            path = "/account/"
        file = (BUILD / path.lstrip("/")).resolve()
        if file.is_dir():
            file = file / "index.html"
        if not file.is_relative_to(BUILD) or not file.is_file():
            self._send(404, {"Content-Type": "text/plain"}, b"404")
            return
        headers = dict(self.server.site.login_headers if path.startswith("/login/") else self.server.site.page_headers)
        headers["Content-Type"] = TYPES.get(file.suffix, "application/octet-stream")
        headers["Cache-Control"] = "no-cache" if file.suffix == ".html" or file.name == "sw.js" else "public, max-age=31536000, immutable"
        self._send(200, headers, file.read_bytes())

    def _send(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, site: "Site") -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.site = site

    def handle_error(self, *_args: Any) -> None:
        pass


class Site:
    """The installation as one address, with a hand on its connections."""

    def __init__(self, database: BridgeDatabase, runner: PhpRunner, bridge: BridgeServer, work: Path) -> None:
        if not (BUILD / "index.html").is_file():
            unavailable("strona nie jest zbudowana (cd frontend && npm run build)")
        self.database, self.runner, self.bridge, self.work = database, runner, bridge, work
        self.ffmpeg = ffmpeg_binary()
        self.lock = threading.Lock()
        self.open: set[_Handler] = set()
        self.tokens: set[str] = set()
        self.expired: set[str] = set()
        self.unreachable = False
        self.silent = False
        self.dead: set[_Handler] = set()
        self.reserve: int | None = None
        self.requests: list[tuple[str, str, str, int]] = []
        self.flows: list[Flow] = []
        example = APACHE_EXAMPLE.read_text(encoding="utf-8")
        self.page_headers = _headers_set(example.split("<FilesMatch", 1)[0])
        # The sign-in page alone may load a provider's script.
        self.login_headers = self.page_headers | _headers_set(example.split('/public/assets/build/login">', 1)[1].split("</Directory>", 1)[0])
        self.media = work / "media"
        for kind in ("music", "movies"):
            (self.media / kind).mkdir(parents=True, exist_ok=True)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.service_port = probe.getsockname()[1]
        self.service = self._start_service()
        self.server = _Server(self)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def _start_service(self) -> subprocess.Popen[bytes]:
        config = self.database.config
        file = self.work / "config" / "config.local.toml"
        file.parent.mkdir(parents=True, exist_ok=True)
        values = {
            "server": {"host": "127.0.0.1", "port": self.service_port},
            "security": {"transfer_key": self.runner.encoded_key},
            "thumbnails": {"cache_path": (self.work / "thumbnails").as_posix(), "seek_seconds": 5},
            "stereo": {"ffmpeg_path": Path(self.ffmpeg).as_posix(), "subtitle_cache_path": (self.work / "subtitles").as_posix(),
                       "audio_cache_path": (self.work / "audio").as_posix()},
            "database": {"host": config.host, "port": config.port, "name": config.name,
                         "user": self.database.app_user, "password": self.database.app_password},
            "roots.music": {"path": (self.media / "music").as_posix()},
            "roots.movies": {"path": (self.media / "movies").as_posix()},
        }
        file.write_text("".join(
            f"[{name}]\n" + "".join(f"{key} = {json.dumps(value)}\n" for key, value in rows.items()) for name, rows in values.items()
        ), encoding="utf-8")
        environment = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT / "src"), "PYTHONUTF8": "1", "MEDIA_SERVER_LOG_DIR": str(self.work / "logs")}
        process = subprocess.Popen([sys.executable, "-m", "media_server", "--config", str(file), "serve"], env=environment,
                                   cwd=str(self.work), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 40
        while True:
            try:
                connection = http.client.HTTPConnection("127.0.0.1", self.service_port, timeout=2)
                connection.request("GET", "/health/live")
                if connection.getresponse().status == 200:
                    return process
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f"usługa nie wstała; dziennik: {self.work / 'logs'}") from None
                time.sleep(0.1)

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.service.terminate()
        self.service.wait(timeout=20)

    # -- the library ------------------------------------------------------

    def catalogue(self) -> None:
        for kind in ("music", "movies"):
            scan_catalog(database=self.database.config, root_slug=kind, root_path=self.media / kind, root_kind=kind, apply=True,
                         metadata_enabled=True, allow_mass_missing=True)
        run_metadata_worker(database=self.database.config, roots={kind: self.media / kind for kind in ("music", "movies")},
                            limit=1000, timeout_seconds=30.0, ffprobe_path=ffprobe_for(self.ffmpeg))

    # -- what an evening does to a connection -----------------------------

    def note(self, method: str, path: str, query: str, status: int) -> None:
        with self.lock:
            self.requests.append((method, path, query, status))

    def kill_encoder(self) -> int:
        """FFmpeg of this installation dies in the middle of its work."""
        listing = ["powershell", "-NoProfile", "-Command",
                   'Get-CimInstance Win32_Process -Filter "Name LIKE \'ffmpeg%\' OR Name LIKE \'python%\'" | ForEach-Object { "$($_.ProcessId) $($_.ParentProcessId) $($_.Name)" }'
                   ] if os.name == "nt" else ["ps", "-eo", "pid=,ppid=,comm="]
        rows = [line.split(None, 2) for line in subprocess.run(listing, capture_output=True, text=True, check=True).stdout.splitlines()]
        ours = {self.service.pid}
        # The interpreter of a Windows virtual environment runs the real one as its child.
        for _ in range(3):
            ours |= {int(pid) for pid, parent, *_name in rows if int(parent) in ours}
        found = [int(pid) for pid, _parent, *name in rows if int(pid) in ours and "".join(name).startswith("ffmpeg")]
        for pid in found:
            os.kill(pid, 9)
        return len(found)

    def streams(self) -> list[tuple[str, str, str, int]]:
        """The compatibility streams asked for so far."""
        return [request for request in self.requests if request[0] == "GET" and "/v1/stereo/" in request[1]]

    def music_sent(self, since: int = 0) -> int:
        return sum(flow.sent for flow in self.flows[since:] if "/v1/files/" in flow.path or "/v1/audio/" in flow.path)

    def cut(self) -> int:
        """Break every connection that is carrying something right now."""
        with self.lock:
            broken = list(self.open)
        for handler in broken:
            try:
                handler.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        return len(broken)

    def hush(self) -> None:
        with self.lock:
            self.dead |= self.open
            self.silent = True

    def bury(self) -> None:
        with self.lock:
            self.silent = False
            self.dead.clear()

    def settle(self) -> None:
        """Until what a closed page still had to say is answered: after the next test empties the database it would be that test's error."""
        deadline = time.monotonic() + 10
        quiet_since = time.monotonic()
        while time.monotonic() < deadline and time.monotonic() - quiet_since < 0.2:
            if self.open:
                quiet_since = time.monotonic()
            time.sleep(0.02)
        # A browser that went away leaves PHP at work. Its server takes one request at a time, so an answer to this one means that it is done.
        last = http.client.HTTPConnection("127.0.0.1", self.bridge.port, timeout=30)
        last.request("GET", "/nothing")
        last.getresponse().read()
        last.close()

    def expire_tickets(self) -> None:
        """Every ticket handed out so far is past its time; what is already flowing flows on."""
        with self.lock:
            self.expired |= self.tokens


# -- the browser ----------------------------------------------------------

PICTURE_SECOND = f"""() => {{
  const video = document.querySelector("video.viewer__video");
  if (!video || video.videoWidth === 0) return -1;
  const canvas = document.createElement("canvas");
  canvas.width = 16; canvas.height = 9;
  const context = canvas.getContext("2d");
  context.drawImage(video, 0, 0, 16, 9);
  const luma = context.getImageData(8, 4, 1, 1).data[1] * 219 / 255 + 16;
  return (luma - {FIRST_LUMA}) / {LUMA_STEP};
}}"""
TONE = """async () => {
  const video = document.querySelector("video.viewer__video");
  const context = new AudioContext();
  await context.resume();
  const analyser = context.createAnalyser();
  analyser.fftSize = 16384;
  context.createMediaStreamSource(new MediaStream(video.captureStream().getAudioTracks())).connect(analyser);
  await new Promise((resolve) => setTimeout(resolve, 900));
  const bins = new Float32Array(analyser.frequencyBinCount);
  analyser.getFloatFrequencyData(bins);
  const top = bins.indexOf(Math.max(...bins));
  const rate = context.sampleRate;
  await context.close();
  return Number.isFinite(bins[top]) && bins[top] > -90 ? top * rate / analyser.fftSize : 0;
}"""


class Viewer:
    """One person in front of the site: signed in, with the film player's parts at hand."""

    def __init__(self, page: Any, site: Site) -> None:
        self.page, self.site = page, site

    def sign_in(self, username: str) -> None:
        self.page.goto(f"{self.site.url}/login/")
        if "SMART-TV" in self.page.evaluate("navigator.userAgent"):
            self.page.get_by_role("button", name="Zaloguj hasłem").click()
        self.page.fill("input[name=username]", username)
        self.page.fill("input[name=password]", TEST_PASSWORD)
        self.page.press("input[name=password]", "Enter")
        # Not for the whole page: its pictures are made by FFmpeg the first time, and may take longer than a test waits.
        self.page.wait_for_url(lambda url: "/login/" not in url, wait_until="domcontentloaded")

    def bridge(self, action: str, payload: dict[str, Any]) -> Any:
        return self.page.evaluate("""async ([action, payload]) => {
          const session = await (await fetch("/media-next-api?action=session")).json();
          const answer = await fetch(`/media-next-api?action=${action}`, {
            method: "POST", body: JSON.stringify(payload),
            headers: { "Content-Type": "application/json", "X-CSRF-Token": session.csrf_token }
          });
          return { status: answer.status, body: await answer.json() };
        }""", [action, payload])

    def open_film(self, name: str) -> None:
        folder = name.rpartition("/")[0]
        place = f"directory={self.site.database.directory_id(folder, 'movies')}&" if folder else ""
        self.page.goto(f"{self.site.url}/movies/?{place}play={self.site.database.item_id(name, 'movies')}")
        self.wait_for_picture()

    def hurry(self, rate: float = 4) -> None:
        """Let the film run faster, so a test need not sit through a minute of it."""
        self.page.evaluate("(rate) => { document.querySelector('video.viewer__video').playbackRate = rate; }", rate)

    def wait_for_picture(self, timeout: float = 25) -> None:
        self.wait(lambda: self.page.evaluate(
            "() => { const v = document.querySelector('video.viewer__video'); return Boolean(v) && v.readyState >= 3 && !v.paused; }"
        ), "film nie ruszył", timeout)

    def wait(self, ready: Any, otherwise: str, timeout: float = 20) -> None:
        deadline = time.monotonic() + timeout
        while not ready():
            if time.monotonic() > deadline:
                raise AssertionError(f"{otherwise} ({self.state()})")
            self.page.wait_for_timeout(100)

    def wait_until(self, ready: Any, otherwise: str, timeout: float = 10) -> None:
        """The same for what the page no longer has a part in."""
        deadline = time.monotonic() + timeout
        while not ready():
            assert time.monotonic() < deadline, otherwise
            time.sleep(0.1)

    def state(self) -> dict[str, Any]:
        return self.page.evaluate("""() => {
          const video = document.querySelector("video.viewer__video");
          return {
            clock: document.querySelector(".viewer-controls__time")?.textContent ?? null,
            status: document.querySelector(".viewer__compatibility p")?.textContent ?? null,
            video: video && { paused: video.paused, ended: video.ended, ready: video.readyState, time: video.currentTime, error: video.error?.message ?? null }
          };
        }""")

    def clock(self) -> float:
        """Where the player says the film is, whichever mode it plays in."""
        return float(self.page.evaluate("""() => {
          const bar = document.querySelector(".viewer-controls__progress");
          return bar ? Number(bar.value) : document.querySelector("video.viewer__video").currentTime;
        }"""))

    def picture(self) -> float:
        """The second the picture itself shows."""
        return float(self.page.evaluate(PICTURE_SECOND))

    def caption(self) -> int:
        """The second the subtitle on screen names, or -1."""
        text = self.page.evaluate("""() => {
          for (const track of document.querySelector("video.viewer__video").textTracks) {
            const cue = track.mode === "showing" ? track.activeCues?.[0] : null;
            if (cue) return cue.text;
          }
          return "";
        }""")
        found = re.search(r"sekunda (\d+)", text)
        return int(found.group(1)) if found else -1

    def drawn_caption(self) -> int:
        """The second the picture subtitle on screen names (of its minute), or -1."""
        width = int(self.page.evaluate("""() => {
          const picture = document.querySelector(".viewer__subtitle-picture.is-visible");
          if (!picture?.complete || !picture.naturalWidth) return -1;
          const canvas = document.createElement("canvas");
          canvas.width = picture.naturalWidth; canvas.height = picture.naturalHeight;
          const context = canvas.getContext("2d");
          context.drawImage(picture, 0, 0);
          const row = context.getImageData(0, Math.round(canvas.height * 150 / 180), canvas.width, 1).data;
          let opaque = 0;
          for (let at = 3; at < row.length; at += 4) opaque += row[at] > 127 ? 1 : 0;
          return Math.round(opaque * 320 / canvas.width);
        }"""))
        return round((width - 8) / 2) if width >= 8 else -1

    def tone(self) -> str | None:
        """Which sound track is heard."""
        heard = float(self.page.evaluate(TONE))
        return next((language for language, tone in TONES.items() if abs(heard - tone) < tone * 0.04), None)

    def assert_in_step(self, *, captions: bool = False) -> None:
        """The clock, the picture and (when asked) the subtitle are at the same second."""
        def apart(seconds: float) -> float:
            return (seconds + 30) % 60 - 30

        # The bar moves four times a second: at four times the speed it stands a whole second behind the picture.
        self.hurry(1)
        self.page.wait_for_timeout(500)
        for _ in range(3):
            # The film runs on between one reading and the next.
            before, picture, caption, after = self.clock(), self.picture(), self.caption() if captions else -1, self.clock()
            assert apart(before - picture) <= 1.6 and apart(after - picture) >= -0.6, f"zegar {before:.1f}, na obrazie sekunda {picture:.0f}"
            assert caption < 0 or -1.2 <= apart(caption - picture) <= 1.2 + after - before, f"napis z sekundy {caption}, na obrazie {picture:.0f}"
            self.page.wait_for_timeout(400)

    def seek_blindly(self, seconds: float) -> None:
        """A press on the bar at that second, the way a mouse does it, whatever comes of it."""
        self.page.hover(".viewer__video-stage")
        box = self.page.locator(".viewer-controls__progress").bounding_box()
        length = float(self.page.evaluate("() => Number(document.querySelector('.viewer-controls__progress').max)"))
        self.page.mouse.click(box["x"] + box["width"] * seconds / length, box["y"] + box["height"] / 2)

    def seek(self, seconds: float) -> None:
        self.seek_blindly(seconds)
        self.wait(lambda: abs(self.clock() - seconds) < 12 and not self.page.locator(".is-seeking").count(), f"przewinięcie do {seconds} s nie doszło")
        self.page.wait_for_timeout(600)
