import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { clock, fakeAnalyser, FakeCanvas, FakeNode, forget, loseCard, play, setOnline, network, storage, voltvizFrame, warnings } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalOptions, ExternalVisualizer } from "./types";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });
stub(new URL("./voltviz/audio/AudioEngine.ts", import.meta.url), {
  AudioEngine: { attach: async () => ({ frame: () => voltvizFrame(), suspend() {}, resume() {}, notifySongChange() {}, dispose() {} }) }
});

const { failedPresets } = await import("./failed-presets.ts");
const { DeviceLost } = await import("./voltviz/visualizers/lib/webgpu.ts");
/** What the test's own visualizations do; the build would find them in vendor/voltviz-extra. */
const does = { delay: 0, start: new Map<string, unknown>(), frame: new Map<string, unknown>(), made: [] as string[], closed: [] as string[], hang: "", empty: "", frames: new Map<string, number>() };
const extra = ["Aa", "Bb", "Cc", "Dd", "Ee", "Ff"].map((name) => ({
  id: name.toLowerCase(),
  name,
  ...(name === "Bb" ? { perFrame: true } : {}),
  async load() {
    if (does.hang === name) await new Promise(() => undefined);
    if (does.delay) await new Promise((resolve) => setTimeout(resolve, does.delay));
    if (!network.online) throw new TypeError("Failed to fetch dynamically imported module");
    if (does.empty === name) return undefined;
    return {
      default: ({ container }: { container: FakeNode }) => {
        if (does.start.has(name)) throw does.start.get(name);
        does.made.push(name);
        container.append(new FakeCanvas());
        return { frame() { does.frames.set(name, (does.frames.get(name) ?? 0) + 1); if (does.frame.has(name)) throw does.frame.get(name); }, dispose() { does.closed.push(name); } };
      }
    };
  }
}));
stub("virtual:voltviz-extra", { default: extra });
const { createVoltViz } = await import("./voltviz/index.ts");
const PRESET = "media-visualizer-preset:voltviz";
const own = extra.map((entry) => entry.id);

beforeEach(() => {
  forget();
  failedPresets("voltviz").clear();
  Object.assign(does, { delay: 0, start: new Map(), frame: new Map(), made: [], closed: [], hang: "", empty: "", frames: new Map() });
});

/** VoltViz dealing only the test's visualizations. */
async function open(options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  const voltviz = await createVoltViz(fakeAnalyser() as never, { autoFilter: own, ...options });
  voltviz.resize(800, 400);
  return voltviz;
}

test("the lock and a way back hold while the next visualization is on its way", async () => {
  does.delay = 1000;
  const voltviz = await open({ preset: "aa" });
  await play(voltviz, 3000);
  voltviz.choose("bb");
  await play(voltviz, 200);
  voltviz.choose("aa");
  assert.deepEqual(await play(voltviz, 10_000, 50), ["aa"]);
  voltviz.choose("auto");
  await play(voltviz, 3000);
  const playing = voltviz.current();
  await play(voltviz, 28_500, 50);
  voltviz.choose(playing);
  assert.deepEqual(await play(voltviz, 60_000, 50), [playing]);
});

test("every › in Auto shows another visualization", async () => {
  const voltviz = await open();
  const seen = await play(voltviz, 3000);
  for (let press = 0; press < 3; press += 1) {
    voltviz.next();
    seen.push(...await play(voltviz, 400));
  }
  assert.equal(new Set(seen).size, 4, String(seen));
});

test("one exception hides a visualization for this visit only", async () => {
  does.start.set("Bb", new TypeError("Cannot read properties of null (reading 'fillStyle')"));
  const voltviz = await open({ preset: "bb" });
  await play(voltviz, 3000);
  assert.ok(!voltviz.presets().includes("bb"));
  assert.ok(![...storage].some(([key, kept]) => key.startsWith("media-visualizer-failed") && Object.keys(JSON.parse(kept).failed).length));
});

test("a file that is gone or never comes takes nothing off the list, and the choice stays", async () => {
  const voltviz = await open({ preset: "aa" });
  await play(voltviz, 3000);
  does.empty = "Bb";
  does.hang = "Cc";
  for (const id of ["bb", "cc"]) {
    voltviz.choose(id);
    await play(voltviz, 90_000, 100);
    assert.deepEqual([voltviz.current(), storage.get(PRESET), voltviz.presets().includes(id)], ["aa", id, true], id);
  }
  setOnline(false);
  voltviz.choose("auto");
  await play(voltviz, 60_000, 100);
  setOnline(true);
  assert.ok(own.every((id) => voltviz.presets().includes(id)));
});

test("a visualization whose graphics device is taken away starts again, but not without end", async () => {
  const voltviz = await open({ preset: "aa" });
  await play(voltviz, 2000);
  does.frame.set("Aa", new DeviceLost("WebGPU device lost"));
  await play(voltviz, 700);
  does.frame.clear();
  await play(voltviz, 3000);
  assert.deepEqual([voltviz.current(), does.made], ["aa", ["Aa", "Aa"]]);
  does.frame.set("Aa", new DeviceLost("WebGPU device lost"));
  await play(voltviz, 20_000);
  assert.equal(does.made.filter((name) => name === "Aa").length, 3);
  assert.deepEqual([voltviz.presets().includes("aa"), voltviz.chosen()], [false, "auto"]);
  assert.ok(voltviz.current());
});

test("the WebGPU visualizations draw through WebGL 2 where there is no device, and survive its loss", async () => {
  const voltviz = await open({ preset: "aa" });
  const list = voltviz.presetGroups!()!.flatMap((group) => group.presets);
  const four = list.filter((preset) => /^(Blob Tracker|Daybreak|Oscilloscope|Pulsar) \(WebGL\)$/.test(preset.label));
  assert.equal(four.length, 4);
  for (const { id } of four) {
    voltviz.choose(id);
    await play(voltviz, 200);
    for (let turn = 0; turn < 40 && voltviz.current() !== id; turn += 1) await play(voltviz, 100);
    assert.equal(voltviz.current(), id, warnings.join("\n"));
    const canvas = (voltviz.canvas as unknown as FakeNode).querySelectorAll("canvas").findLast((each) => (each as FakeCanvas).gl) as FakeCanvas;
    loseCard(canvas);
    await play(voltviz, 6000);
    assert.equal(voltviz.current(), id, `${id} plays again`);
    assert.ok(!(voltviz.canvas as unknown as FakeNode).textContent.includes("WEBGPU"));
    await play(voltviz, 60_000, 500);
  }
  assert.equal(failedPresets("voltviz").size, 0);
});

test("an adapter without a device counts as no WebGPU", async () => {
  const { webgpuAvailable } = await import("./voltviz/listing.ts?visit=2");
  Object.assign(navigator, { gpu: { requestAdapter: async () => ({ requestDevice: async () => { throw new DOMException("no device", "OperationError"); } }) } });
  assert.equal(await webgpuAvailable(), false);
  let closed = 0;
  Object.assign(navigator, { gpu: { requestAdapter: async () => ({ requestDevice: async () => ({ destroy() { closed += 1; } }) }) } });
  assert.equal(await (await import("./voltviz/listing.ts?visit=3")).webgpuAvailable(), true);
  assert.equal(closed, 1);
  delete (navigator as { gpu?: unknown }).gpu;
  await clock.pass(4000);
});

test("what moves by the frame gets sixty a second on a faster screen, and keeps its last picture meanwhile", async () => {
  for (const [id, name, frames] of [["aa", "Aa", 144], ["bb", "Bb", 60]] as const) {
    const voltviz = await open({ preset: id });
    await play(voltviz, 1000, 1000 / 144);
    does.frames.clear();
    await play(voltviz, 2000, 1000 / 144);
    const drawn = does.frames.get(name)! / 2;
    assert.ok(Math.abs(drawn - frames) <= 2, `${id}: ${drawn}`);
    assert.equal(voltviz.current(), id);
  }
});
