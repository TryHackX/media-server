import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { fakeAnalyser, FakeNode, forget, play, storage } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalOptions, ExternalVisualizer } from "./types";

/** The box over the picture, pressed by the test instead of a listener. */
let box: { save(slot: number): boolean; remove(slot: number): void };
stub(new URL("./geiss/overlay.ts", import.meta.url), {
  geissBox: (actions: typeof box) => {
    box = actions;
    return { element: new FakeNode(), refresh: () => undefined };
  }
});
const { createGeiss } = await import("./geiss/index.ts");

beforeEach(() => { forget(); });

async function open(options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  const geiss = await createGeiss(fakeAnalyser() as never, options);
  geiss.resize(320, 200);
  await play(geiss, 1000, 20);
  return geiss;
}

/** What GEISS.INI would keep of the picture on screen. */
function picture(slot = 99): Record<string, number> {
  const kept = storage.get("media-visualizer-geiss-presets");
  assert.ok(box.save(slot));
  const saved = (JSON.parse(storage.get("media-visualizer-geiss-presets")!) as Record<string, Record<string, number>>)[String(slot).padStart(2, "0")]!;
  if (kept) storage.set("media-visualizer-geiss-presets", kept);
  return saved;
}

test("the lock keeps the very picture on screen, and the same map comes after it", async () => {
  for (let round = 0; round < 4; round += 1) {
    forget();
    const geiss = await open();
    const map = geiss.current();
    const before = picture();
    geiss.choose(map);
    await play(geiss, 100, 20);
    assert.deepEqual(picture(), before);
    assert.equal(geiss.chosen(), map);
    assert.deepEqual(await play(geiss, 25_000, 60), [map]);
    geiss.destroy();
  }
});

/** What `presses` of › show, one after another. */
async function step(geiss: ExternalVisualizer, presses: number): Promise<Set<string>> {
  const seen = new Set<string>();
  for (let press = 0; press < presses; press += 1) {
    geiss.next();
    await play(geiss, 100, 20);
    seen.add(geiss.current());
  }
  return seen;
}

test("choosing the map that is pinned already gives it a new look", async () => {
  const geiss = await open({ preset: "map-04" });
  const before = picture();
  geiss.choose("map-04");
  await play(geiss, 100, 20);
  assert.notDeepEqual(picture(), before);
});

test("Auto over favourites plays the listener's saved presets too", async () => {
  const first = await open({ preset: "map-05" });
  box.save(1);
  first.choose("map-12");
  await play(first, 500, 20);
  box.save(2);
  first.destroy();
  storage.delete("media-visualizer-preset:geiss-classic");

  const saved = await open({ autoFilter: ["preset-01", "preset-02"] });
  assert.ok(saved.current().startsWith("preset-"), saved.current());
  assert.deepEqual(new Set(await play(saved, 100_000, 80)), new Set(["preset-01", "preset-02"]), "by itself as well");
  assert.deepEqual(await step(saved, 6), new Set(["preset-01", "preset-02"]));
  const kept = saved.current();
  saved.choose(kept);
  assert.deepEqual(await play(saved, 25_000, 80), [kept], "the lock holds a saved preset too");
  saved.destroy();

  storage.delete("media-visualizer-preset:geiss-classic");
  const mixed = await open({ autoFilter: ["preset-01", "map-07", "map-18"] });
  assert.deepEqual(await step(mixed, 24), new Set(["preset-01", "map-07", "map-18"]));
  mixed.setAutoFilter!(["map-07", "map-18"]);
  await play(mixed, 100, 20);
  assert.ok(!(await step(mixed, 12)).has("preset-01"));
  mixed.destroy();
});
