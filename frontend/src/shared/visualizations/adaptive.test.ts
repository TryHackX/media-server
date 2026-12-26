import assert from "node:assert/strict";
import test from "node:test";

import { AdaptiveScale, pixelRatio } from "./adaptive.ts";
import { setQuality } from "./quality.ts";

const BUDGET = 1000 / 60;

/** `seconds` of frames `delta` ms apart, each costing the GPU `gpu(scale)` ms (null: no timer). */
function run(adaptive: AdaptiveScale, seconds: number, delta: number, gpu: ((scale: number) => number) | null): number {
  for (let elapsed = 0; elapsed < seconds * 1000; elapsed += delta) adaptive.update(delta, gpu ? gpu(adaptive.scale) : null);
  return adaptive.scale;
}

test("a picture that is cheap stays at full size", () => {
  assert.equal(run(new AdaptiveScale(BUDGET), 20, BUDGET, () => 3), 1);
  assert.equal(run(new AdaptiveScale(BUDGET), 20, BUDGET, null), 1);
});

test("a picture too dear for the GPU is drawn smaller until it fits, never under the floor", () => {
  // The cost goes with the pixel count: 40 ms at full size.
  const adaptive = new AdaptiveScale(BUDGET, 0.35);
  const scale = run(adaptive, 30, 40, (at) => 40 * at * at);
  assert.ok(scale < 0.7 && scale >= 0.35, String(scale));
  assert.ok(40 * scale * scale <= BUDGET, "it fits the frame");
  // One that cannot fit at any size stops at the floor.
  assert.equal(run(new AdaptiveScale(BUDGET, 0.35), 30, 100, () => 100), 0.35);
});

test("with a GPU timer a slow frame clock alone changes nothing", () => {
  // A 30 Hz display, or a throttled tab: frames are far apart but the picture is cheap.
  assert.equal(run(new AdaptiveScale(BUDGET), 20, 33.3, () => 2), 1);
});

test("when there is room again the size comes back, a step at a time", () => {
  const adaptive = new AdaptiveScale(BUDGET, 0.35);
  let cost = 40;
  run(adaptive, 20, 20, (at) => cost * at * at);
  const low = adaptive.scale;
  assert.ok(low < 1);
  cost = 4;
  const seen: number[] = [];
  for (let elapsed = 0; elapsed < 120_000; elapsed += BUDGET) {
    const before = adaptive.scale;
    adaptive.update(BUDGET, cost * before * before);
    if (adaptive.scale !== before) seen.push(adaptive.scale / before);
  }
  assert.equal(adaptive.scale, 1);
  for (const step of seen) assert.ok(step > 1 && step <= 1.1 + 1e-9, `a step of ${step}`);
});

test("a step up that does not hold is taken back and tried again later, not at once", () => {
  // Fits at 0.8 of the size, not above it.
  const cost = (at: number): number => (at > 0.82 ? 30 : 6);
  const adaptive = new AdaptiveScale(BUDGET, 0.35, 0.8);
  let ups = 0;
  let downs = 0;
  for (let elapsed = 0; elapsed < 60_000; elapsed += BUDGET) {
    const before = adaptive.scale;
    adaptive.update(BUDGET, cost(before));
    if (adaptive.scale > before) ups += 1;
    if (adaptive.scale < before) downs += 1;
  }
  assert.ok(ups >= 1 && downs >= 1, "it tried");
  // Probing every 2.5 s it would overreach six times in the minute; each time doubles the wait.
  assert.ok(downs <= 3, `${downs} steps taken back in a minute`);
  assert.ok(adaptive.scale <= 0.82 * 1.1);
});

/** The same with the frames' length coming from the picture's size: `delta(scale)`. */
function clock(adaptive: AdaptiveScale, seconds: number, delta: (scale: number) => number): number {
  for (let elapsed = 0; elapsed < seconds * 1000;) {
    const passed = delta(adaptive.scale);
    adaptive.update(passed);
    elapsed += passed;
  }
  return adaptive.scale;
}

test("one long frame, a tab that was hidden, changes nothing", () => {
  const adaptive = new AdaptiveScale(BUDGET);
  run(adaptive, 5, BUDGET, null);
  adaptive.update(250);
  assert.equal(run(adaptive, 5, BUDGET, null), 1);
});

test("a display that gives 30 frames a second whatever is drawn keeps the full picture", () => {
  for (const pace of [1000 / 30, 1000 / 48, 40]) {
    const adaptive = new AdaptiveScale(BUDGET);
    let small = 0;
    for (let elapsed = 0; elapsed < 120_000; elapsed += pace) if (adaptive.update(pace) < 1) small += pace;
    assert.equal(adaptive.scale, 1, `${pace} ms`);
    assert.ok(small < 5000, `${pace} ms: smaller for ${small} ms of two minutes`);
  }
});

test("a picture too dear without a GPU timer shrinks until its frames come in time, also where the display waits for a whole refresh", () => {
  const cost = (scale: number): number => 45 * scale * scale;
  assert.ok(cost(clock(new AdaptiveScale(BUDGET), 60, cost)) < BUDGET * 1.25);
  const refreshes = (scale: number): number => Math.ceil(cost(scale) / BUDGET - 1e-9) * BUDGET;
  assert.ok(cost(clock(new AdaptiveScale(BUDGET), 60, refreshes)) <= BUDGET);
});

test("a display back at its full rate after saving power is worth the full pace again", () => {
  const adaptive = new AdaptiveScale(BUDGET);
  clock(adaptive, 30, () => 1000 / 30);
  clock(adaptive, 10, () => BUDGET);
  assert.ok(clock(adaptive, 60, (scale) => Math.max(BUDGET, 40 * scale * scale)) < 0.8);
});

test("a load that came and went for minutes leaves no lasting mistrust", () => {
  const adaptive = new AdaptiveScale(BUDGET);
  for (let wave = 0; wave < 18; wave += 1) run(adaptive, 10, BUDGET, (scale) => (wave % 2 ? 40 : 6) * scale * scale);
  assert.equal(run(adaptive, 30, BUDGET, (scale) => 3 * scale * scale), 1);
});

test("where a change of size costs something there are only a few of them", () => {
  const sizes = [0.5, 0.7, 0.85, 1];
  let cost = 60;
  const adaptive = new AdaptiveScale(BUDGET, 0.5, 1, sizes);
  const seen = new Set([adaptive.scale]);
  let changes = 0;
  let [settled, all] = [0, 0];
  for (let elapsed = 0; elapsed < 180_000; elapsed += BUDGET) {
    if (elapsed > 60_000) cost = 4;
    const before = adaptive.scale;
    seen.add(adaptive.update(Math.max(BUDGET, cost * before * before), null));
    if (adaptive.scale !== before) changes += 1;
    if (elapsed < 20_000 || elapsed > 60_000) continue;
    all += 1;
    if (adaptive.scale === 0.5) settled += 1;
  }
  // The rest are its tries whether a larger one fits yet, further and further apart.
  assert.ok(settled > all * 0.9, `${settled} of ${all} frames at the size that fits`);
  assert.equal(adaptive.scale, 1);
  assert.ok([...seen].every((scale) => sizes.includes(scale)) && changes < 14, `${[...seen]} in ${changes} changes`);
});

test("the saving quality draws a small picture, and the full one never makes it smaller", () => {
  Object.assign(globalThis, { window: { devicePixelRatio: 2 } });
  const pixels = (width: number, height: number): number => Math.round(width * pixelRatio(width, height)) * Math.round(height * pixelRatio(width, height));
  try {
    setQuality("low");
    assert.ok(pixels(3840, 2160) <= 1280 * 720 * 1.01);
    assert.equal(pixelRatio(390, 700), 1);
    setQuality("full");
    assert.equal(pixelRatio(390, 700), 2);
    const adaptive = new AdaptiveScale(1000 / 30, 0.35, 0.6);
    assert.equal(run(adaptive, 10, 80, () => 70), 1);
    setQuality("auto");
    assert.ok(run(adaptive, 10, 80, () => 70) < 1);
  } finally {
    setQuality("auto");
  }
});
