import assert from "node:assert/strict";
import { beforeEach, mock, test } from "node:test";

const stored = new Map<string, string>();
Object.assign(globalThis, {
  sessionStorage: { getItem: (key: string) => stored.get(key) ?? null, setItem: (key: string, value: string) => { stored.set(key, value); } }
});
const { SleepTimer } = await import("./sleep-timer.ts");
const MINUTE = 60_000;

mock.timers.enable({ apis: ["Date"], now: 1_000_000 });
beforeEach(() => stored.clear());

test("the music plays on in full, fades through its last minute, and is over at the time of the clock", () => {
  const sleep = new SleepTimer();
  assert.deepEqual([sleep.choice, sleep.due, sleep.loudness, sleep.minutes], [null, false, 1, null]);
  sleep.set(15);
  // The screen was off, and nothing looked at the clock in between.
  mock.timers.setTime(Date.now() + 14 * MINUTE);
  assert.deepEqual([sleep.due, sleep.loudness, sleep.minutes], [false, 1, 1]);
  mock.timers.setTime(Date.now() + 45_000);
  assert.deepEqual([sleep.due, sleep.loudness], [false, 0.25]);
  mock.timers.setTime(Date.now() + 20 * MINUTE);
  assert.deepEqual([sleep.due, sleep.loudness], [true, 0]);
});

test("a page loaded again goes on counting, but not from a time that has passed", () => {
  new SleepTimer().set(30);
  mock.timers.setTime(Date.now() + 10 * MINUTE);
  const again = new SleepTimer();
  assert.deepEqual([again.choice, again.minutes], [30, 20]);
  mock.timers.setTime(Date.now() + 21 * MINUTE);
  assert.equal(new SleepTimer().choice, null);
  again.set("track");
  assert.deepEqual([new SleepTimer().choice, again.due, again.minutes], ["track", false, null]);
  again.set(null);
  assert.equal(new SleepTimer().choice, null);
});
