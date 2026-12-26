import { initSegmentEnd, mp4MimeType } from "./mp4-codecs";

/**
 * A film in compatibility mode, loaded ahead through Media Source.
 *
 * The server sends the film as fragmented MP4 on one long response (stereo.py:
 * FFmpeg, an empty moov, then a fragment every 2 s). Given to <video> as its src,
 * Chrome keeps only some 2–3 seconds of such a stream ahead — it cannot tell the
 * bitrate of a response without a length. Measured 11.11.2026: 2.3–2.4 s all the
 * way, on a computer and on a phone, so any slow moment of the network stopped
 * the picture. Here the page reads the response itself and hands it to a
 * SourceBuffer until `ahead` seconds lie loaded in front of the playhead, then
 * stops reading — FFmpeg on the server waits behind its own read-ahead — and
 * reads on as playback moves. The files stay as they are.
 *
 * What lies more than BEHIND seconds behind the playhead is let go, so the
 * browser's quota (some 150 MB of video on a computer, less on a phone) is spent
 * on what is ahead; when it is full anyway, the target shrinks to what fits.
 *
 * The element sees the same timeline as with a plain src: zero is the stream's
 * first frame. A seek inside what is loaded needs no new stream (covers()).
 *
 * A connection that breaks is not an error of the film: what is loaded plays on,
 * and the viewer asks for another stream when little of it is left. Only a stream
 * the decoder refuses ends the source with an error.
 */

/** Seconds of film kept behind the playhead (a step back stays instant). */
const BEHIND = 30;
/** Bytes collected before an append: fewer, larger appends cost the parser less. */
const APPEND_BYTES = 512 * 1024;
/** How long the reader waits for playback before it checks the buffer again. */
const IDLE_MS = 1000;
/** A network silent for this long: what has come so far is appended, however little it is. */
const QUIET_MS = 1000;
/** Playing time without room for one append after which the stream is given up. */
const NO_ROOM_MS = 60_000;

export interface StreamBufferOptions {
  /** Seconds to keep loaded ahead of the playhead. */
  ahead: number;
  /**
   * The stream turned out to be one Media Source cannot take (its codecs), before
   * anything played: the caller plays the same URL as a plain src instead.
   */
  onUnsupported(): void;
  /** No stream came; `status` is the answer's, null when nobody answered. */
  onRefused(status: number | null): void;
  /** The connection broke after the film had begun: what is loaded still plays, and nothing follows it. */
  onInterrupted(): void;
}

type Wake = () => void;
/** Bytes on an ordinary ArrayBuffer — what appendBuffer() takes. */
type Bytes = Uint8Array<ArrayBuffer>;
type Chunk = ReadableStreamReadResult<Bytes>;

export class StreamBuffer {
  /** Media Source and readable response bodies — everything this needs. */
  public static supported(): boolean {
    return typeof MediaSource !== "undefined"
      && typeof MediaSource.isTypeSupported === "function"
      && typeof ReadableStream !== "undefined";
  }

  private readonly abort = new AbortController();
  private readonly source = new MediaSource();
  private sourceBuffer: SourceBuffer | null = null;
  private objectUrl = "";
  private target: number;
  private destroyed = false;
  /** Everything there will ever be is loaded. */
  private finished = false;
  private wake: Wake | null = null;

  public constructor(
    private readonly video: HTMLVideoElement,
    private readonly url: string,
    private readonly options: StreamBufferOptions
  ) {
    this.target = Math.max(4, options.ahead);
  }

  /** Puts the stream on the element: its src becomes the Media Source. */
  public attach(): void {
    this.objectUrl = URL.createObjectURL(this.source);
    this.source.addEventListener("sourceopen", () => void this.run(), { once: true });
    this.video.addEventListener("timeupdate", this.nudge);
    this.video.addEventListener("seeking", this.nudge);
    this.video.src = this.objectUrl;
  }

  /** Whether `seconds` of the stream are loaded, so the element can seek there without a new stream. */
  public covers(seconds: number): boolean {
    if (this.destroyed || !this.sourceBuffer) return false;
    const ranges = this.video.buffered;
    for (let index = 0; index < ranges.length; index += 1) {
      if (seconds >= ranges.start(index) && seconds <= ranges.end(index) - 0.5) return true;
    }
    return false;
  }

  /** Stops reading and lets the stream go (the element's src is the caller's to change). */
  public destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;
    this.abort.abort();
    this.video.removeEventListener("timeupdate", this.nudge);
    this.video.removeEventListener("seeking", this.nudge);
    this.nudge();
    if (this.objectUrl) URL.revokeObjectURL(this.objectUrl);
  }

  private readonly nudge = (): void => {
    const wake = this.wake;
    this.wake = null;
    wake?.();
  };

  /** Until playback moves (timeupdate, a seek) or a second passes. */
  private idle(): Promise<void> {
    return new Promise((resolve) => {
      const timer = window.setTimeout(() => {
        if (this.wake === done) this.wake = null;
        resolve();
      }, IDLE_MS);
      const done: Wake = () => {
        window.clearTimeout(timer);
        resolve();
      };
      this.wake = done;
    });
  }

  /** Waits until `seconds` of the stream are loaded; false when they will not be, or not soon. */
  public async whenLoaded(seconds: number, patienceMs: number): Promise<boolean> {
    const deadline = performance.now() + patienceMs;
    while (!this.covers(seconds)) {
      if (this.destroyed || this.finished || performance.now() > deadline) return false;
      await new Promise((resolve) => window.setTimeout(resolve, 50));
    }
    return true;
  }

  /** Seconds loaded in front of the playhead, in the range it stands in. */
  public ahead(): number {
    const now = this.video.currentTime;
    const ranges = this.video.buffered;
    for (let index = 0; index < ranges.length; index += 1) {
      if (ranges.start(index) <= now + 0.3 && ranges.end(index) > now) return ranges.end(index) - now;
    }
    return 0;
  }

  private settled(): Promise<void> {
    const buffer = this.sourceBuffer;
    if (!buffer || !buffer.updating) return Promise.resolve();
    return new Promise((resolve) => {
      const done = (): void => {
        buffer.removeEventListener("updateend", done);
        buffer.removeEventListener("error", done);
        resolve();
      };
      buffer.addEventListener("updateend", done);
      buffer.addEventListener("error", done);
    });
  }

  /** Lets go of what lies behind the playhead — `keep` seconds of it stay. */
  private async trim(keep: number): Promise<void> {
    const buffer = this.sourceBuffer;
    if (!buffer) return;
    const ranges = buffer.buffered;
    if (ranges.length === 0) return;
    const cut = this.video.currentTime - keep;
    if (ranges.start(0) >= cut - 1) return;
    await this.settled();
    if (this.destroyed || this.source.readyState !== "open") return;
    buffer.remove(ranges.start(0), cut);
    await this.settled();
  }

  /**
   * One append, made to fit: a full quota lowers the target and waits for playback to make room.
   *
   * Nothing is removed here to help. The browser lets go of what is behind the playhead by itself,
   * and a removal reaches to the next key frame, which may lie ahead: the film lost what it was playing.
   */
  private async append(bytes: Bytes): Promise<void> {
    const buffer = this.sourceBuffer;
    if (!buffer) return;
    let waited = 0;
    for (;;) {
      await this.trim(BEHIND);
      await this.settled();
      if (this.destroyed || this.source.readyState !== "open") return;
      try {
        buffer.appendBuffer(bytes);
        await this.settled();
        return;
      } catch (error) {
        if (!(error instanceof DOMException) || error.name !== "QuotaExceededError" || waited >= NO_ROOM_MS) throw error;
        this.target = Math.max(4, Math.min(this.target, this.ahead() * 0.8));
        do {
          const since = performance.now();
          await this.idle();
          if (!this.video.paused) waited += performance.now() - since;
        } while (!this.destroyed && this.ahead() >= this.target);
      }
    }
  }

  /** What the network brings next, or null when it has been silent for a while; `chunk` stays valid then. */
  private async orSilence(chunk: Promise<Chunk>): Promise<Chunk | null> {
    let timer = 0;
    const silence = new Promise<null>((resolve) => { timer = window.setTimeout(() => resolve(null), QUIET_MS); });
    try {
      return await Promise.race([chunk, silence]);
    } finally {
      window.clearTimeout(timer);
    }
  }

  private async run(): Promise<void> {
    let reader: ReadableStreamDefaultReader<Bytes>;
    let head: Bytes = new Uint8Array(0);
    let headerEnd = -1;
    try {
      const response = await fetch(this.url, { credentials: "same-origin", cache: "no-store", signal: this.abort.signal });
      if (!response.ok || !response.body) {
        this.refuse(response.status);
        return;
      }
      reader = response.body.getReader() as ReadableStreamDefaultReader<Bytes>;
      // The header first: the codecs are read from it before a SourceBuffer can exist.
      while (headerEnd < 0) {
        const { done, value } = await reader.read();
        if (this.destroyed) return;
        if (done || head.length > 8 * 1024 * 1024) {
          this.refuse(response.status);
          return;
        }
        head = concat([head, value]);
        headerEnd = initSegmentEnd(head);
      }
    } catch {
      this.refuse(null);
      return;
    }
    try {
      const mime = mp4MimeType(head.subarray(0, headerEnd));
      if (!mime || !MediaSource.isTypeSupported(mime)) {
        this.unsupported(reader);
        return;
      }
      this.sourceBuffer = this.source.addSourceBuffer(mime);
      await this.append(head);
      this.startAtFirstFrame();
      // Then the rest, as far ahead as the target.
      let pending: Bytes[] = [];
      let pendingBytes = 0;
      const flush = async (): Promise<void> => {
        if (pendingBytes === 0) return;
        const bytes = concat(pending);
        pending = [];
        pendingBytes = 0;
        await this.append(bytes);
      };
      let next: Promise<Chunk> | null = null;
      for (;;) {
        while (!this.destroyed && this.ahead() >= this.target) await this.idle();
        // A decoder that refused what it was given closes the source; the element reports it.
        if (this.destroyed || this.source.readyState !== "open") {
          this.abort.abort();
          return;
        }
        if (!next) {
          next = reader.read();
          next.catch(() => undefined);
        }
        let chunk: Chunk | null;
        try {
          chunk = await this.orSilence(next);
        } catch {
          await flush();
          this.interrupt();
          return;
        }
        if (this.destroyed) return;
        if (chunk) next = null;
        if (chunk?.value) {
          pending.push(chunk.value);
          pendingBytes += chunk.value.length;
        }
        if (!chunk || chunk.done || pendingBytes >= APPEND_BYTES) await flush();
        if (chunk?.done) break;
      }
      await this.settled();
      this.finished = true;
      if (!this.destroyed && this.source.readyState === "open") this.source.endOfStream();
    } catch {
      this.fail();
    }
  }

  /**
   * A stream whose first frame lies a hair after zero would leave the element
   * waiting at zero for data that never comes; start it where the picture does.
   */
  private startAtFirstFrame(): void {
    const ranges = this.video.buffered;
    if (ranges.length > 0 && ranges.start(0) > this.video.currentTime + 0.001 && ranges.start(0) < 3) {
      this.video.currentTime = ranges.start(0);
    }
  }

  private unsupported(reader: ReadableStreamDefaultReader<Bytes>): void {
    void reader.cancel().catch(() => undefined);
    if (this.destroyed) return;
    this.options.onUnsupported();
  }

  private refuse(status: number | null): void {
    if (this.destroyed) return;
    this.destroy();
    this.options.onRefused(status);
  }

  private interrupt(): void {
    if (this.destroyed) return;
    this.finished = true;
    this.options.onInterrupted();
  }

  /** The film cannot be taken in: the source ends with an error, which the element reports as its own. */
  private fail(): void {
    if (this.destroyed) return;
    this.destroy();
    try {
      if (this.source.readyState === "open") this.source.endOfStream("decode");
    } catch { /* źródło już zamknięte */ }
  }
}

function concat(parts: Bytes[]): Bytes {
  if (parts.length === 1) return parts[0]!;
  const out = new Uint8Array(parts.reduce((sum, part) => sum + part.length, 0));
  let at = 0;
  for (const part of parts) {
    out.set(part, at);
    at += part.length;
  }
  return out;
}
