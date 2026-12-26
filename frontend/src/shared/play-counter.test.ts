import assert from "node:assert/strict";
import test, { mock } from "node:test";

import { PlayCounter } from "./play-counter.ts";
import type { MediaItem } from "./types.ts";

let clock = 1000;
mock.method(performance, "now", () => clock);
const media = { paused: false, seeking: false, readyState: 4, duration: 60 } as { -readonly [K in keyof HTMLMediaElement]: HTMLMediaElement[K] };
const track = { duration_ms: 20_000 } as MediaItem;

test("what was really heard makes a play, once, at the administrator's threshold", () => {
  const counter = new PlayCounter(25);
  counter.go();
  const looks = Array.from({ length: 12 }, () => { clock += 500; return counter.measure(media, track); });
  assert.deepEqual(looks.map((became, at) => became ? at : -1).filter((at) => at >= 0), [9]);
  assert.equal(counter.seconds, 6);
});

test("a pause, a jump and a tab that slept add nothing of their own", () => {
  const counter = new PlayCounter(100);
  counter.go();
  clock += 60_000;
  counter.measure(media, track);
  assert.equal(counter.seconds, 1);
  counter.hold();
  clock += 5000;
  counter.measure(media, track);
  assert.equal(counter.seconds, 1);
  media.seeking = true;
  clock += 700;
  counter.measure(media, track);
  media.seeking = false;
  clock += 700;
  counter.measure(media, track);
  assert.equal(counter.seconds, 1);
  counter.restart();
  assert.deepEqual([counter.seconds, counter.counted], [0, false]);
});

test("without a length in the catalogue the file's own counts, and without either nothing does", () => {
  const unnamed = { duration_ms: null } as MediaItem;
  const counter = new PlayCounter("nonsense");
  counter.restart(10);
  assert.equal(counter.measure(media, unnamed), true, "9 seconds of 60 at the default 15 per cent");
  counter.restart(10);
  assert.equal(counter.measure({ ...media, duration: Number.NaN } as HTMLMediaElement, unnamed), false);
});
