import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { beforeEach, test } from "node:test";

import { forget, storage } from "../../../scripts/test-fakes.mjs";

const { version } = JSON.parse(readFileSync(new URL("../../../package.json", import.meta.url), "utf8")) as { version: string };
const DAY = 86_400_000;
const today = (): number => Math.floor(Date.now() / DAY);
const KEY = "media-visualizer-failed:avs";

let visit = 0;
/** The module as another opening of the page has it. */
const open = async () => (await import(`./failed-presets.ts?visit=${visit += 1}`)).failedPresets("avs") as import("./failed-presets").FailedPresets;
beforeEach(() => { forget(); });

test("a preset that failed is left out on the next visit too, until the listener brings it back", async () => {
  (await open()).add("a");
  const next = await open();
  assert.deepEqual([next.has("a"), next.has("b"), next.size], [true, false, 1]);
  next.clear();
  assert.equal((await open()).size, 0);
});

test("a new version of the site or a month gives every preset another chance", async () => {
  storage.set(KEY, JSON.stringify({ version: "0.0.1", failed: { a: today() } }));
  assert.equal((await open()).size, 0);
  storage.set(KEY, JSON.stringify({ version, failed: { a: today() - 31, b: today() - 29 } }));
  const kept = await open();
  assert.deepEqual([kept.has("a"), kept.has("b")], [false, true]);
});

test("two tabs keep what each of them found", async () => {
  const [one, two] = [await open(), await open()];
  one.add("a");
  two.add("b");
  assert.equal((await open()).size, 2);
});

test("a doubtful failure counts for the visit, and for good only when it happens again", async () => {
  const first = await open();
  first.add("a", true);
  assert.ok(first.has("a"));
  const second = await open();
  assert.ok(!second.has("a"));
  second.add("a", true);
  assert.ok((await open()).has("a"));
});

test("when many doubtful presets fail at once, it is the browser and nothing is remembered", async () => {
  for (const round of [1, 2, 3]) {
    const list = await open();
    for (const id of ["a", "b", "c", "d", "e"]) list.add(id, true);
    assert.equal(list.size, 5, `visit ${round}`);
  }
  assert.equal((await open()).size, 0);
});

test("the lists of before are dropped: a lost graphics card had filled them", async () => {
  storage.set("media-visualizer-failed-presets", '["good"]');
  storage.set("media-visualizer-failed-avs:2", '["good"]');
  await open();
  assert.deepEqual([...storage.keys()], []);
});

test("what cannot be read is no failure", async () => {
  for (const kept of ["{", "null", "[]", '"x"']) {
    storage.set(KEY, kept);
    assert.equal((await open()).size, 0, kept);
  }
});
