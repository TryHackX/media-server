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
  readonly loaded: string[] = [];
  /** Addresses that fail as soon as they are given. */
  broken = new Map<string, number>();

  set src(url: string) {
    this.loaded.push(url);
    this.error = null;
    this.currentTime = 0;
    this.paused = true;
    queueMicrotask(() => {
      const fault = this.broken.get(url);
      if (fault === undefined) this.dispatchEvent(new Event("loadedmetadata"));
      else this.fail(fault);
    });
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
