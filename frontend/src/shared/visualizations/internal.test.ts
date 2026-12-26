import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { canvases, card, FakeCanvas, fakeAnalyser, FakeNode, forget, loseCard, play, settled } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalOptions, ExternalVisualizer } from "./types";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });
/** The code of these Fable visualizations does not come while the network is away. */
let away = false;
const { FABLE, fablePresetIds } = await import("./fable/catalog.ts");
for (const entry of FABLE) {
  const load = entry.load;
  Object.assign(entry, { load: () => (away ? Promise.reject(new TypeError("Failed to fetch dynamically imported module")) : load()) });
}
const { failedPresets } = await import("./failed-presets.ts");
const { INTERNAL_ORDER } = await import("./internal-plugin.ts");
const { createInternal, internalPresetGroups } = await import("./internal.ts");

const fable = fablePresetIds();
const isFable = (id: string): boolean => fable.includes(id);

beforeEach(() => {
  forget();
  failedPresets("internal").clear();
  away = false;
});

async function open(preset?: string, options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  const internal = await createInternal(fakeAnalyser() as never, { ...options, ...(preset ? { preset } : {}) });
  internal.resize(800, 400);
  await play(internal, 300);
  await settled(60);
  await play(internal, 2000);
  return internal;
}

/** The canvas the Fable presets share: the last one with a WebGL context on the stage. */
const fableCanvas = (internal: ExternalVisualizer): FakeCanvas => (internal.canvas as unknown as FakeNode).children.find((child) => (child as FakeCanvas).gl) as FakeCanvas;

test("every preset of the list plays when it is chosen", async () => {
  const internal = await open();
  assert.equal(internal.presets().length, INTERNAL_ORDER.length + fable.length);
  for (const id of internal.presets()) {
    internal.choose(id);
    await play(internal, 100);
    await settled(20);
    await play(internal, 1500, 50);
    assert.equal(internal.current(), id);
  }
  assert.equal(failedPresets("internal").size, 0);
});

test("the list and the panel's search offer the same presets under the same names", async () => {
  const internal = await open();
  assert.deepEqual(internal.presetGroups!(), internalPresetGroups());
  assert.deepEqual(internal.presetGroups!()!.flatMap((group) => group.presets.map((preset) => preset.id)), [...internal.presets()]);
  assert.equal(internalPresetGroups(undefined, false).flatMap((group) => group.presets).length, INTERNAL_ORDER.length, "without WebGL 2 only the 2D ones");
});

test("a choice taken back while the other preset is on its way leaves the first on screen", async () => {
  for (const [first, second] of [["snow-spectrum", fable[0]!], [fable[0]!, fable[1]!], [fable[0]!, "poweramp"]] as const) {
    const internal = await open(first);
    assert.equal(internal.current(), first);
    card.slow = () => true;
    internal.choose(second);
    if (isFable(second)) await play(internal, 1000);
    internal.choose(first);
    await play(internal, 300);
    card.slow = () => false;
    assert.deepEqual(await play(internal, 4000), [first], `${first}, ${second}, ${first}`);
    internal.destroy();
  }
});

test("a Fable preset comes back by itself after the graphics card was taken away", async () => {
  const internal = await open(fable[2]);
  assert.equal(internal.current(), fable[2]);
  loseCard(fableCanvas(internal));
  await play(internal, 3000);
  assert.deepEqual([internal.current(), internal.chosen()], [fable[2], fable[2]]);
  assert.equal(fableCanvas(internal).gl!.state.lost, false);
  internal.choose(fable[5]!);
  await play(internal, 3000);
  assert.equal(internal.current(), fable[5]);

  internal.choose("poweramp");
  await play(internal, 3000);
  card.slow = () => true;
  internal.choose(fable[7]!);
  await play(internal, 500);
  loseCard(fableCanvas(internal));
  card.slow = () => false;
  await play(internal, 4000);
  assert.equal(internal.current(), fable[7], "one that was only on its way comes in as well");
});

test("a graphics card that keeps going away leaves the 2D presets playing", async () => {
  const internal = await open(fable[2]);
  for (let loss = 0; loss < 3; loss += 1) {
    loseCard(fableCanvas(internal));
    await play(internal, 3000);
  }
  assert.ok(!isFable(internal.current()) && internal.current(), internal.current());
  assert.deepEqual([...internal.presets()], [...INTERNAL_ORDER]);
  assert.equal(internal.chosen(), "auto");
});

test("a moment without the network takes no Fable preset away", async () => {
  const internal = await open(undefined, { autoFilter: fable });
  away = true;
  internal.next();
  await play(internal, 20_000, 50);
  away = false;
  assert.equal(internal.presets().length, INTERNAL_ORDER.length + fable.length);
  const seen = new Set<string>();
  for (let minute = 0; minute < 24; minute += 1) {
    for (const id of await play(internal, 60_000, 1500)) seen.add(id);
    await settled(10);
  }
  assert.equal(seen.size, fable.length);
});

test("closing Internal lets go of the sound and of every canvas's graphics card", async () => {
  const node = fakeAnalyser();
  const internal = await createInternal(node as never, { preset: fable[0] });
  internal.resize(800, 400);
  await play(internal, 500);
  await settled(60);
  await play(internal, 2000);
  internal.choose("poweramp");
  await play(internal, 300);
  internal.destroy();
  assert.equal(node.connected, 0);
  assert.ok(canvases.every((canvas) => !canvas.gl || canvas.gl.state.lost));
});
