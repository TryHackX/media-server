import assert from "node:assert/strict";
import test from "node:test";

import { StreamRecovery } from "./stream-recovery.ts";

test("a server that does not answer is asked less and less often, and never given up", () => {
  const recovery = new StreamRecovery();
  assert.equal(recovery.unanswered, false);
  assert.deepEqual([1, 2, 3, 4, 5, 6].map(() => recovery.reconnectDelay()), [1, 3, 8, 15, 15, 15]);
  assert.equal(recovery.unanswered, true);
  recovery.answered();
  assert.equal(recovery.unanswered, false);
  assert.equal(recovery.reconnectDelay(), 1);
});

test("a stream stopping in one place is asked for again twice, wherever the film stands by then", () => {
  const recovery = new StreamRecovery();
  assert.deepEqual([600, 598, 603].map((second) => recovery.brokeAt(second)), [true, true, false]);
  assert.equal(recovery.exhausted, true);
  recovery.reset();
  assert.equal(recovery.exhausted, false);
  assert.equal(recovery.brokeAt(600), true);
});

test("a film that moves on between breaks is never given up", () => {
  const recovery = new StreamRecovery();
  for (let second = 0; second < 3000; second += 30) assert.equal(recovery.brokeAt(second), true, String(second));
});

test("a connection that breaks all the time but in one place stops the film even when the first break was at zero", () => {
  const recovery = new StreamRecovery();
  assert.deepEqual([0, 0, 0].map((second) => recovery.brokeAt(second)), [true, true, false]);
});

test("the third decoder error within a minute is the last one tried", () => {
  const recovery = new StreamRecovery();
  assert.deepEqual([1000, 20_000, 40_000].map((now) => recovery.decoderFailed(now)), [true, true, false]);
  const calmer = new StreamRecovery();
  assert.deepEqual([1000, 40_000, 80_000, 120_000].map((now) => calmer.decoderFailed(now)), [true, true, true, true]);
});
