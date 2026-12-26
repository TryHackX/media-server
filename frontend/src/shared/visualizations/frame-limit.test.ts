import assert from "node:assert/strict";
import { test } from "node:test";

const { FrameLimit } = await import("./frame-limit.ts");

/** The frames a second a screen of `rate` Hz draws, on average over `seconds`. */
function drawn(rate: number, seconds = 20, every?: number, limit = new FrameLimit(), from = 1000): number {
  let frames = 0;
  const all = Math.round(seconds * rate);
  for (let frame = 0; frame < all; frame += 1) if (limit.passes(from + frame * 1000 / rate, every)) frames += 1;
  return frames / seconds;
}

test("sixty frames a second on average, whatever the screen's rate", () => {
  for (const rate of [75, 90, 100, 120, 144, 165, 240]) {
    const found = drawn(rate);
    assert.ok(found > 59 && found < 61, `${rate} Hz: ${found}`);
  }
});

test("a screen of about sixty, or a slower one, misses no frame", () => {
  for (const rate of [24, 30, 48, 50, 59.94, 60, 60.1, 61]) assert.ok(Math.abs(drawn(rate, 60) - rate) < 0.05, `${rate} Hz`);
});

test("a preset that wants its frames farther apart gets them so", () => {
  for (const rate of [60, 75, 144]) {
    const found = drawn(rate, 20, 1000 / 30);
    assert.ok(found > 29 && found < 31, `${rate} Hz: ${found}`);
  }
});

test("the window moved to another screen keeps its pace, and after a pause there is no rush", () => {
  const limit = new FrameLimit();
  drawn(60.1, 600, undefined, limit);
  const found = drawn(144, 1, undefined, limit, 601_100);
  assert.ok(found > 55 && found < 64, String(found));
  const burst = drawn(144, 0.2, undefined, limit, 900_000) * 0.2;
  assert.ok(burst <= 14, `${burst} frames in a fifth of a second`);
});
