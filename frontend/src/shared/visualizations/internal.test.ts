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
const { classicVisualizers } = await import("./classic.ts");
const { failedPresets } = await import("./failed-presets.ts");
const { INTERNAL_ORDER } = await import("./internal-plugin.ts");
const { createInternal, internalPresetGroups } = await import("./internal.ts");
const { psychedelicVisualizers } = await import("./psychedelic.ts");

const fable = fablePresetIds();
const isFable = (id: string): boolean => fable.includes(id);
const internal2d = (): string[] => INTERNAL_ORDER.filter((id) => !isFable(id));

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
const fableCanvas = (internal: ExternalVisualizer): FakeCanvas => (internal.canvas as unknown as FakeNode).querySelectorAll("canvas").find((canvas: FakeCanvas) => canvas.gl) as FakeCanvas;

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

test("what moves by the frame moves as fast on every screen", async () => {
  for (const [plugins, id] of [[classicVisualizers, "flow-field"], [psychedelicVisualizers, "warp-tunnel"]] as const) {
    const plugin = plugins.find((each) => each.id === id)!;
    const { render } = plugin;
    let frames = 0;
    plugin.render = (frame) => { frames += 1; render.call(plugin, frame); };
    const internal = await open(id);
    frames = 0;
    await play(internal, 2000, 1000 / 144);
    plugin.render = render;
    assert.ok(Math.abs(frames / 2 - 60) <= 2, `${id}: ${frames / 2}`);
    assert.equal(internal.current(), id);
    internal.destroy();
  }
});

test("Droste's copies turn over smoothly while there is no music", async () => {
  const { Kit } = await import("./fable/core/kit.ts");
  const { draw } = Kit.prototype;
  const turns: number[] = [];
  Kit.prototype.draw = function (program, target, uniforms) {
    const { uPhi } = (uniforms ?? {}) as { uPhi?: number };
    if (uPhi !== undefined) turns.push(uPhi);
    return draw.call(this, program, target, uniforms);
  };
  const nothing = { getByteFrequencyData: (out: Uint8Array) => { out.fill(0); }, getByteTimeDomainData: (out: Uint8Array) => { out.fill(128); } };
  const silent = Object.assign(fakeAnalyser(), nothing);
  const { createAnalyser } = silent.context;
  silent.context.createAnalyser = () => Object.assign(createAnalyser(), nothing);
  const internal = await createInternal(silent as never, { preset: "droste--window" });
  internal.resize(800, 400);
  await play(internal, 300);
  await settled(60);
  await play(internal, 40_000, 1000 / 30);
  Kit.prototype.draw = draw;
  internal.destroy();
  assert.ok(Math.min(...turns) < -0.05 && Math.max(...turns) > 0.05, `it does turn over: ${Math.min(...turns)}…${Math.max(...turns)}`);
  const largest = Math.max(...turns.slice(1).map((turn, index) => Math.abs(turn - turns[index]!)));
  assert.ok(largest < 0.01, `${largest} radians between two frames`);
});

test("on a 4K screen the flat pictures are drawn at 1440p, on a phone as sharp as its screen", async () => {
  const [flat] = [...internal2d()];
  const internal = await open(flat);
  const largest = (): number => Math.max(...canvases.filter((canvas) => canvas.isConnected && !canvas.gl).map(({ width, height }) => width * height));
  for (const [width, height, ratio, most, least] of [[3840, 2160, 1, 2560 * 1440, 3_500_000], [390, 844, 3, 780 * 1688, 780 * 1688]] as const) {
    globalThis.devicePixelRatio = ratio;
    internal.resize(width, height);
    await play(internal, 100);
    assert.ok(largest() <= most && largest() >= least * 0.99, `${width} × ${height}: ${largest()} pixels`);
  }
  globalThis.devicePixelRatio = 1;
  internal.destroy();
});
