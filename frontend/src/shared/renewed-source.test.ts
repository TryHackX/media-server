import assert from "node:assert/strict";
import test, { after, before } from "node:test";

import "../../scripts/test-hooks.mjs";
const { RenewedSource } = await import("./renewed-source.ts");

const NETWORK = 2;
const NOT_SUPPORTED = 4;

/** As much of a media element as an address needs: it loads what it is given, and breaks when a test says so. */
class Media extends EventTarget {
  currentTime = 0;
  duration = 3600;
  paused = true;
  error: { code: number } | null = null;
  ended = false;
  seeking = false;
  readyState = 4;
  playbackRate = 1;
  defaultPlaybackRate = 1;
  ranges: [number, number][] = [];
  readonly loaded: string[] = [];
  /** Addresses that fail as soon as they are given. */
  broken = new Map<string, number>();

  set src(url: string) {
    this.loaded.push(url);
    this.error = null;
    this.currentTime = 0;
    this.paused = true;
    this.playbackRate = this.defaultPlaybackRate;
    this.ranges = [];
    queueMicrotask(() => {
      const fault = this.broken.get(url);
      if (fault === undefined) this.dispatchEvent(new Event("loadedmetadata"));
      else this.fail(fault);
    });
  }

  get buffered(): TimeRanges {
    return { length: this.ranges.length, start: (at) => this.ranges[at]![0], end: (at) => this.ranges[at]![1] };
  }

  async play(): Promise<void> {
    this.paused = false;
    this.dispatchEvent(new Event("play"));
  }

  pause(): void {
    this.paused = true;
    this.dispatchEvent(new Event("pause"));
  }

  fail(code = NETWORK): void {
    this.error = { code };
    this.pause();
    this.dispatchEvent(new Event("error"));
  }
}

const now = performance.now.bind(performance);
let clock = 0;
/** What waits for its time; run by a test, whatever the time. */
let timers: (() => void)[] = [];
before(() => {
  Object.assign(globalThis, {
    HTMLMediaElement: { HAVE_METADATA: 1 },
    window: Object.assign(new EventTarget(), {
      setTimeout: (run: () => void) => timers.push(run),
      clearTimeout: () => undefined
    })
  });
  performance.now = () => clock;
});
after(() => { performance.now = now; });

const settle = (): Promise<void> => new Promise((resolve) => { setImmediate(() => setImmediate(resolve)); });
async function elapse(): Promise<void> {
  const due = timers;
  timers = [];
  for (const run of due) run();
  await settle();
}

async function pass(seconds: number, media?: Media): Promise<void> {
  for (let half = 0; half < seconds * 2; half += 1) {
    clock += 500;
    if (media) media.currentTime += 0.5;
    await elapse();
  }
}

function player(address: () => Promise<string>): { media: Media; source: InstanceType<typeof RenewedSource>; said: string[] } {
  const media = new Media();
  const said: string[] = [];
  const source = new RenewedSource(media as unknown as HTMLMediaElement, {
    address,
    unplayable: () => said.push("unplayable"),
    pictureless: () => said.push("pictureless"),
    refused: (error) => said.push(`refused: ${(error as Error).message}`),
    unreachable: () => said.push("unreachable"),
    resumed: () => said.push("resumed")
  });
  return { media, source, said };
}

test("a file whose address ran out goes on from the same second, and plays when it was playing", async () => {
  const { media, source, said } = player(async () => "/new");
  source.start("/old");
  await media.play();
  await settle();
  media.currentTime = 754;
  media.fail();
  await settle();
  assert.deepEqual(media.loaded, ["/old", "/new"]);
  assert.equal(media.currentTime, 754);
  assert.equal(media.paused, false);
  assert.deepEqual(said, ["resumed"]);
});

test("a film whose picture the browser does not know is told from a film and from a song", async () => {
  for (const [videoWidth, told] of [[0, ["pictureless"]], [1920, []], [undefined, []]] as const) {
    const { media, source, said } = player(async () => "/new");
    if (videoWidth !== undefined) Object.assign(media, { videoWidth });
    source.start("/film");
    await settle();
    media.dispatchEvent(new Event("loadeddata"));
    assert.deepEqual(said, told);
  }
});

test("a paused file stays paused with its new address", async () => {
  const { media, source } = player(async () => "/new");
  source.start("/old");
  await media.play();
  await settle();
  media.pause();
  media.currentTime = 30;
  media.fail();
  await settle();
  assert.equal(media.paused, true);
  assert.equal(media.currentTime, 30);
});

test("a file started in the middle, and one the browser cannot play, both know the second they were to start from", async () => {
  const started = player(async () => "/new");
  started.source.start("/old", 1200);
  assert.equal(started.source.second, 1200);
  await settle();
  assert.equal(started.media.currentTime, 1200);

  const foreign = player(async () => "/new");
  foreign.media.broken = new Map([["/old", NOT_SUPPORTED], ["/new", NOT_SUPPORTED]]);
  foreign.source.start("/old", 1200);
  await settle();
  assert.deepEqual(foreign.said, ["resumed", "unplayable"]);
  assert.equal(foreign.source.second, 1200);
});

test("a failure of the decoder within a minute is the file's own; an hour later it is the address again", async () => {
  let asked = 0;
  const { media, source, said } = player(async () => `/new-${++asked}`);
  clock = 0;
  source.start("/old");
  await settle();
  media.fail();
  await settle();
  clock = 59_000;
  media.fail(NOT_SUPPORTED);
  await settle();
  assert.deepEqual(said, ["resumed", "unplayable"]);
  assert.equal(asked, 1);
  clock = 3_600_000;
  media.fail();
  await settle();
  assert.equal(asked, 2);
});

test("a connection that breaks again at once is waited for, and given up after three times in one place", async () => {
  let asked = 0;
  const { media, source, said } = player(async () => `/new-${++asked}`);
  clock = 0;
  source.start("/old");
  await media.play();
  await settle();
  for (const second of [600, 601, 602]) {
    media.currentTime = second;
    media.fail();
    await settle();
    await elapse();
  }
  assert.deepEqual(said, ["resumed", "unreachable", "resumed", "unreachable", "resumed"]);
  assert.equal(media.currentTime, 602);
  assert.equal(media.paused, false);
  media.fail();
  await settle();
  assert.equal(said.at(-1), "unplayable");
});

test("a refusal is passed on, and a server that does not answer is asked again", async () => {
  const refused = player(async () => { throw new Error("no longer yours"); });
  refused.source.start("/old");
  refused.media.fail();
  await settle();
  assert.deepEqual(refused.said, ["refused: no longer yours"]);

  let down = true;
  const waiting = player(async () => {
    if (down) throw new TypeError("fetch failed");
    return "/new";
  });
  waiting.source.start("/old", 40);
  await settle();
  waiting.media.fail();
  await settle();
  await elapse();
  assert.deepEqual(waiting.said, ["unreachable", "unreachable"]);
  down = false;
  window.dispatchEvent(new Event("online"));
  await settle();
  assert.deepEqual(waiting.said, ["unreachable", "unreachable", "resumed"]);
  assert.equal(waiting.media.currentTime, 40);
});

test("another file started meanwhile is left alone, and so is an element let go of", async () => {
  let answer: (url: string) => void = () => undefined;
  const { media, source, said } = player(() => new Promise((resolve) => { answer = resolve; }));
  source.start("/one");
  media.fail();
  await settle();
  source.start("/two");
  answer("/one-again");
  await settle();
  assert.deepEqual(media.loaded, ["/one", "/two"]);
  source.stop();
  media.fail();
  await settle();
  assert.deepEqual(media.loaded, ["/one", "/two"]);
  assert.deepEqual(said, []);
});

test("a film whose connection died without a word goes on from the same second with a new address", async () => {
  const addresses = ["/2", "/3"];
  const { media, source, said } = player(async () => addresses.shift()!);
  source.start("/1");
  await settle();
  await media.play();
  media.playbackRate = 1.5;
  media.ranges = [[0, 40]];
  media.dispatchEvent(new Event("timeupdate"));
  await pass(20, media);
  media.currentTime = 40;
  await pass(1);
  assert.deepEqual(media.loaded, ["/1", "/2"], "nothing came for the last fifteen seconds, so it does not wait any longer");
  assert.equal(media.currentTime, 40);
  assert.equal(media.paused, false);
  assert.equal(media.playbackRate, 1.5);
  await pass(10);
  assert.deepEqual(media.loaded, ["/1", "/2"], "a try that brought nothing is given twice the time");
  await pass(4);
  assert.deepEqual(media.loaded, ["/1", "/2", "/3"]);
  assert.deepEqual(said, ["resumed", "resumed"]);
  source.stop();
});

test("a film that stands a moment before its end is not over", async () => {
  const { media, source } = player(async () => "/2");
  source.start("/1");
  await settle();
  await media.play();
  media.duration = 100;
  media.ranges = [[0, 99.5]];
  media.currentTime = 90;
  await pass(20);
  assert.deepEqual(media.loaded, ["/1"], "the rest is there, so it only waits for the player");
  media.currentTime = 99.4;
  await pass(8);
  assert.deepEqual(media.loaded, ["/1", "/2"]);
  source.stop();
});

test("a film that a slow network feeds, or that is paused, is left alone", async () => {
  const { media, source } = player(async () => "/2");
  source.start("/1");
  await settle();
  await media.play();
  for (let bit = 1; bit <= 20; bit += 1) {
    media.ranges = [[0, bit / 5]];
    await pass(4);
  }
  media.pause();
  await pass(60);
  assert.deepEqual(media.loaded, ["/1"]);
  source.stop();
});

test("a film that comes back by itself before its new address plays on where it is", async () => {
  let give: (url: string) => void = () => undefined;
  const { media, source, said } = player(() => new Promise((resolve) => { give = resolve; }));
  source.start("/1");
  await settle();
  await media.play();
  media.currentTime = 40;
  await pass(8);
  assert.equal(source.second, 40);
  await pass(2, media);
  give("/2");
  await settle();
  assert.deepEqual(media.loaded, ["/1"]);
  assert.deepEqual(said, ["resumed"]);
  assert.equal(source.second, 42);
  source.stop();
});

test("an address that did not come in time is asked for again", async () => {
  let asked = 0;
  const { media, source, said } = player(async () => {
    asked += 1;
    if (asked < 3) throw new DOMException("signal is aborted", "AbortError");
    return "/2";
  });
  source.start("/1");
  await settle();
  await media.play();
  media.currentTime = 40;
  media.fail();
  await settle();
  await elapse();
  await elapse();
  assert.deepEqual(media.loaded, ["/1", "/2"]);
  assert.deepEqual(said, ["unreachable", "unreachable", "resumed"]);
  source.stop();
});
