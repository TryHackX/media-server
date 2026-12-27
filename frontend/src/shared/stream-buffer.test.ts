import assert from "node:assert/strict";
import test, { after, beforeEach } from "node:test";

import { stub } from "../../scripts/test-hooks.mjs";

/** One second of film in every test: the sizes are what matters, not the content. */
const SECOND = 512 * 1024;
const HALF = new Uint8Array(SECOND / 2);
const HEADER = 16;
stub(new URL("./mp4-codecs.ts", import.meta.url), {
  initSegmentEnd: (head: Uint8Array) => (head.length >= HEADER ? HEADER : -1),
  mp4MimeType: () => 'video/mp4; codecs="avc1.640028"'
});
const { StreamBuffer } = await import("./stream-buffer.ts");

/** Time that passes only when a test says so, and the film with it. */
class Clock {
  now = 0;
  private timers = new Map<number, { at: number; run: () => void }>();
  private last = 0;

  readonly setTimeout = (run: () => void, delay = 0): number => {
    this.timers.set(++this.last, { at: this.now + delay, run });
    return this.last;
  };
  readonly clearTimeout = (id: number): void => { this.timers.delete(id); };

  async settle(): Promise<void> {
    for (let turn = 0; turn < 12; turn += 1) await new Promise((resolve) => setImmediate(resolve));
  }

  async pass(seconds: number, video?: FakeVideo): Promise<void> {
    const end = this.now + seconds * 1000;
    while (this.now < end) {
      await this.settle();
      this.now = Math.min(end, this.now + 250);
      video?.advance(0.25);
      for (const [id, timer] of [...this.timers].sort((a, b) => a[1].at - b[1].at)) {
        if (timer.at > this.now || !this.timers.delete(id)) continue;
        timer.run();
        await this.settle();
      }
    }
    await this.settle();
  }
}

const sources = new Map<string, FakeMediaSource>();
let clock = new Clock();
/** What the browser will hold, in seconds of film. */
let quota = Infinity;
/** Seconds between key frames: a removal always reaches to the next one. */
let keyframes = 1;

class FakeSourceBuffer extends EventTarget {
  updating = false;
  start = 0;
  end = 0;
  readonly video: () => FakeVideo;
  constructor(video: () => FakeVideo) {
    super();
    this.video = video;
  }

  get buffered(): TimeRanges {
    const { start, end } = this;
    return { length: end > start ? 1 : 0, start: () => start, end: () => end };
  }

  appendBuffer(bytes: Uint8Array): void {
    const length = bytes.length / SECOND;
    const played = Math.floor(this.video().currentTime / keyframes) * keyframes;
    if (this.end - this.start + length > quota) this.start = Math.max(this.start, Math.min(played, this.end + length - quota));
    if (this.end - this.start + length > quota) throw new DOMException("full", "QuotaExceededError");
    this.end += length;
    this.update();
  }

  remove(_start: number, end: number): void {
    this.start = Math.min(this.end, Math.ceil(end / keyframes) * keyframes);
    this.update();
  }

  private update(): void {
    this.updating = true;
    queueMicrotask(() => {
      this.updating = false;
      this.dispatchEvent(new Event("updateend"));
    });
  }
}

class FakeMediaSource extends EventTarget {
  static isTypeSupported = (): boolean => true;
  readyState = "closed";
  ended: string | null = null;
  buffer: FakeSourceBuffer | null = null;
  video!: FakeVideo;

  addSourceBuffer(): FakeSourceBuffer {
    this.buffer = new FakeSourceBuffer(() => this.video);
    return this.buffer;
  }

  endOfStream(error?: string): void {
    this.readyState = "ended";
    this.ended = error ?? "whole";
  }
}

class FakeVideo extends EventTarget {
  currentTime = 0;
  paused = false;
  source: FakeMediaSource | null = null;

  set src(url: string) {
    this.source = sources.get(url)!;
    this.source.video = this;
    this.source.readyState = "open";
    queueMicrotask(() => this.source!.dispatchEvent(new Event("sourceopen")));
  }

  get buffered(): TimeRanges {
    return this.source?.buffer?.buffered ?? { length: 0, start: () => 0, end: () => 0 };
  }

  advance(seconds: number): void {
    const range = this.buffered;
    if (this.paused || range.length === 0 || this.currentTime < range.start(0)) return;
    this.currentTime = Math.min(range.end(0), this.currentTime + seconds);
    this.dispatchEvent(new Event("timeupdate"));
  }
}

const real = { now: performance.now.bind(performance), fetch: globalThis.fetch, create: URL.createObjectURL, revoke: URL.revokeObjectURL };
Object.assign(globalThis, { window: globalThis, MediaSource: FakeMediaSource });
const timers = { setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout };

beforeEach(() => {
  clock = new Clock();
  quota = Infinity;
  keyframes = 1;
  sources.clear();
  performance.now = () => clock.now;
  Object.assign(globalThis, { setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout });
  URL.createObjectURL = (source) => {
    const url = `blob:${sources.size}`;
    sources.set(url, source as unknown as FakeMediaSource);
    return url;
  };
  URL.revokeObjectURL = () => undefined;
});

after(() => {
  performance.now = real.now;
  Object.assign(globalThis, timers, { fetch: real.fetch });
  URL.createObjectURL = real.create;
  URL.revokeObjectURL = real.revoke;
});

/** A film on the element, and the hand that sends it. */
async function play(ahead: number): Promise<{
  video: FakeVideo; source: () => FakeMediaSource; said: string[]; buffer: InstanceType<typeof StreamBuffer>;
  /** Seconds of film more to come, in halves; `end` closes the stream after them, `cut` breaks it at once. */
  send(seconds: number): void; end(): void; cut(): void;
}> {
  let left = 0;
  let over = false;
  let more: () => void = () => undefined;
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  globalThis.fetch = async () => new Response(new ReadableStream<Uint8Array>({
    start: (own) => {
      controller = own;
      own.enqueue(new Uint8Array(HEADER));
    },
    pull: async () => {
      while (left === 0 && !over) await new Promise<void>((resolve) => { more = resolve; });
      if (left > 0) {
        left -= 0.5;
        controller.enqueue(HALF);
      } else {
        controller.close();
      }
    }
  }, { highWaterMark: 0 }));
  const video = new FakeVideo();
  const said: string[] = [];
  const buffer = new StreamBuffer(video as unknown as HTMLVideoElement, "/stream", {
    ahead,
    onUnsupported: () => said.push("unsupported"),
    onRefused: (status) => said.push(`refused ${status}`),
    onInterrupted: () => said.push("interrupted")
  });
  buffer.attach();
  await clock.settle();
  return {
    video, said, buffer, source: () => video.source!,
    send: (seconds) => {
      left += seconds;
      more();
    },
    end: () => {
      over = true;
      more();
    },
    cut: () => controller.error(new TypeError("network error"))
  };
}

test("a film ends whole when its stream does", async () => {
  const film = await play(60);
  film.send(9);
  film.end();
  await clock.pass(2, film.video);
  assert.equal(film.source().ended, "whole");
  assert.ok(Math.abs(film.source().buffer!.end - 9) < 0.01, String(film.source().buffer!.end));
});

test("a broken connection leaves everything that came to be played, and is not an error of the film", async () => {
  const film = await play(60);
  film.send(9.5);
  await clock.pass(0.5, film.video);
  film.cut();
  await clock.pass(5, film.video);
  assert.deepEqual(film.said, ["interrupted"]);
  assert.equal(film.source().ended, null);
  assert.ok(Math.abs(film.source().buffer!.end - 9.5) < 0.01);
  assert.ok(film.video.currentTime > 5);
  assert.equal(await film.buffer.whenLoaded(20, 60_000), false, "nothing more will come, so nobody waits for it");
});

test("a silent network does not keep the last little piece from the viewer", async () => {
  const film = await play(60);
  film.send(1.5);
  await clock.pass(3, film.video);
  assert.ok(film.source().buffer!.end > 1.49, `loaded ${film.source().buffer!.end} s of 1.5 s`);
  film.send(2);
  film.end();
  await clock.pass(3, film.video);
  assert.equal(film.source().ended, "whole");
  assert.ok(Math.abs(film.source().buffer!.end - 3.5) < 0.01, "what came after the silence follows it");
});

test("a connection silent for a quarter of a minute is over, and a slow one is not", async () => {
  const film = await play(60);
  film.send(4);
  for (let bit = 0; bit < 4; bit += 1) {
    await clock.pass(12, film.video);
    assert.deepEqual(film.said, []);
    film.send(1);
  }
  await clock.pass(18, film.video);
  assert.deepEqual(film.said, ["interrupted"]);
  assert.equal(film.source().ended, null);
});

test("nobody listens for the network while there is enough of the film", async () => {
  const film = await play(4);
  film.send(5);
  await clock.pass(0.5);
  film.video.paused = true;
  await clock.pass(60, film.video);
  assert.deepEqual(film.said, []);
});

test("a long pause with the browser's memory full is not an error either", async () => {
  quota = 34;
  const film = await play(60);
  film.video.paused = true;
  film.send(200);
  await clock.pass(600, film.video);
  film.video.paused = false;
  await clock.pass(120, film.video);
  assert.deepEqual(film.said, []);
  assert.equal(film.source().ended, null);
  assert.ok(film.video.currentTime > 119, `the film stopped at ${film.video.currentTime}`);
});

test("a heavy film with rare key frames keeps what it is playing", async () => {
  quota = 12;
  keyframes = 10;
  const film = await play(60);
  film.send(300);
  await clock.pass(120, film.video);
  assert.ok(film.video.currentTime > 115, `the film stopped at ${film.video.currentTime}`);
  assert.equal(film.source().ended, null);
});

test("a film no append of which ever fits is given up after a minute of trying, not of pausing", async () => {
  quota = 3;
  keyframes = 1000;
  const film = await play(60);
  film.send(30);
  await clock.pass(1, film.video);
  film.video.paused = true;
  await clock.pass(300, film.video);
  assert.equal(film.source().ended, null);
  film.video.paused = false;
  await clock.pass(70, film.video);
  assert.equal(film.source().ended, "decode");
});

test("a stream that was refused says with what, and an unreachable server says nothing", async () => {
  for (const [answer, said] of [
    [async () => new Response("{}", { status: 429 }), "refused 429"],
    [async () => { throw new TypeError("fetch failed"); }, "refused null"]
  ] as const) {
    globalThis.fetch = answer as typeof fetch;
    const video = new FakeVideo();
    const heard: string[] = [];
    new StreamBuffer(video as unknown as HTMLVideoElement, "/stream", {
      ahead: 60,
      onUnsupported: () => heard.push("unsupported"),
      onRefused: (status) => heard.push(`refused ${status}`),
      onInterrupted: () => heard.push("interrupted")
    }).attach();
    await clock.pass(1);
    assert.deepEqual(heard, [said]);
    assert.equal(video.source!.ended, null);
  }
});
