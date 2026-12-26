import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { engineHelpers } from "../../../scripts/butterchurn-patches.mjs";
import { card, clock, FakeCanvas, fakeAnalyser, forget, network, play, storage } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalOptions, ExternalVisualizer } from "./types";

/** butterchurn with its drawing left out: the staged loading is the patched engine's own (butterchurn-patches.mjs). */
const helpers = engineHelpers() as unknown as { stagedLoad(renderer: object, preset: object, blend: number): Promise<boolean>; stageTick(renderer: object): void };
let engines: { gl: { state: { lost: boolean } }; canvas: FakeCanvas; shown: string[]; frames: number }[] = [];
let wasm = true;
stub("butterchurn", {
  default: {
    createVisualizer() {
      const canvas = new FakeCanvas();
      const gl = canvas.getContext("webgl2");
      const shown: string[] = [];
      const engine = { gl, canvas, shown, frames: 0 };
      engines.push(engine);
      const renderer = {
        frameNum: 0, time: 0, preset: null as Record<string, any> | null,
        loadPreset(preset: Record<string, any>) {
          if (!wasm) throw new WebAssembly.CompileError("refused by the page's policy");
          if (preset.md?.badStart) throw new Error("the preset's first equations throw");
          gl.compileShader({ source: String(preset.warp ?? "") });
          this.preset = preset;
          shown.push(preset.comp);
        }
      };
      return {
        gl,
        renderer,
        connectAudio: (node: { connect(to: object): void }) => node.connect({}),
        disconnectAudio: (node: { disconnect(): void }) => node.disconnect(),
        setRendererSize: () => undefined,
        loseGLContext: () => gl.getExtension("WEBGL_lose_context").loseContext(),
        async loadPreset(preset: object, blend: number) {
          await helpers.stagedLoad(renderer, structuredClone(preset), blend);
        },
        render() {
          engine.frames += 1;
          if (renderer.preset?.md?.badFrame) throw new Error("the preset's equations throw");
          helpers.stageTick(renderer);
        }
      };
    }
  }
});
const builtin = ["w1", "w2", "w3"];
for (const pack of ["base", "extra", "md1", "image", "imageData"]) {
  stub(`butterchurn-presets/dist/${pack}.min.js`, { default: pack === "base" ? Object.fromEntries(builtin.map((name) => [name, { comp: name }])) : {} });
}
stub("butterchurn-presets/dist/presetPackMeta.min.js", { default: { getBasePresetKeys: () => ({ presets: builtin }) } });
const pack = (id: string, count: number) => ({ id, name: id, count, index: `/${id}/index.json`, categories: [] });
stub("virtual:milkdrop-presets", { default: { packs: [pack("A", 30), pack("B", 30)], textures: null } });
const said: string[] = [];
stub(new URL("../toast.ts", import.meta.url), { showToast: (text: string) => { said.push(text); } });

const { failedPresets } = await import("./failed-presets.ts");
const { milkdropVisualizers } = await import("./milkdrop.ts");
const PACK = "media-visualizer-pack:milkdrop";
const PRESET = "media-visualizer-preset:milkdrop";
const names = Array.from({ length: 30 }, (_, index) => `P${index}`);

/** Packs A and B of thirty presets each, every preset in a chunk of its own; `odd` replaces what a preset holds. */
function packs(odd: Record<string, object> = {}): void {
  network.files.clear();
  for (const id of ["A", "B"]) {
    network.files.set(`/${id}/index.json`, { chunks: names.map((name) => `${name}.json`), groups: [{ category: "", group: "", folder: "", presets: names.map((name, at) => [name, at]) }] });
    for (const name of names) network.files.set(`/${id}/${name}.json`, { [name]: { comp: `${id}:${name}`, ...odd[`${id}:${name}`] } });
  }
}

beforeEach(() => {
  forget();
  failedPresets("milkdrop").clear();
  packs();
  engines = [];
  wasm = true;
  said.length = 0;
});

async function open(options: ExternalOptions = {}, saved: Record<string, string> = {}, node = fakeAnalyser()): Promise<ExternalVisualizer> {
  for (const [key, value] of Object.entries(saved)) storage.set(key, value);
  let result: ExternalVisualizer | null = null;
  let problem: unknown = null;
  milkdropVisualizers[0]!.external!(node as never, options).then((renderer) => { result = renderer; }, (error: unknown) => { problem = error; });
  while (!result && !problem) await clock.step(10);
  if (problem) throw problem;
  result!.resize(800, 400);
  return result!;
}

test("losing the graphics card takes no preset off the list, and closing afterwards does not throw", async () => {
  const milkdrop = await open({}, { [PACK]: "pack:A" });
  await play(milkdrop, 2000);
  engines[0]!.gl.state.lost = true;
  assert.ok(milkdrop.lost!());
  await play(milkdrop, 15_000);
  milkdrop.next();
  await play(milkdrop, 5000);
  assert.equal(failedPresets("milkdrop").size, 0);
  assert.equal(milkdrop.presets().length, 30);
  milkdrop.destroy();
});

test("the preset named is the one on screen until the next one really comes in", async () => {
  const milkdrop = await open({}, { [PACK]: "pack:A", [PRESET]: "A:P1" });
  await play(milkdrop, 200);
  network.delay = () => 3000;
  milkdrop.choose("A:P7");
  await play(milkdrop, 2500);
  assert.deepEqual([milkdrop.chosen(), milkdrop.current()], ["A:P7", "A:P1"]);
  await play(milkdrop, 1500);
  assert.equal(milkdrop.current(), "A:P7");
});

test("of several choices made while a preset loads, the last one plays", async () => {
  const milkdrop = await open({}, { [PACK]: "pack:A", [PRESET]: "A:P1" });
  await play(milkdrop, 200);
  network.delay = () => 500;
  for (const id of ["A:P2", "A:P3", "A:P2"]) {
    milkdrop.choose(id);
    await play(milkdrop, 60);
  }
  await play(milkdrop, 8000);
  assert.deepEqual([milkdrop.chosen(), milkdrop.current()], ["A:P2", "A:P2"]);
  milkdrop.choose("A:P4");
  await play(milkdrop, 100);
  milkdrop.choose("A:P2");
  assert.deepEqual(await play(milkdrop, 8000), ["A:P2"], "back to what is on screen: nothing changes");
});

test("a preset that throws in its first equations is passed over and the next ones play", async () => {
  packs({ "A:P5": { md: { badStart: true } } });
  const milkdrop = await open({}, { [PACK]: "pack:A", [PRESET]: "A:P1" });
  await play(milkdrop, 200);
  milkdrop.choose("A:P5");
  await play(milkdrop, 3000);
  assert.ok(!milkdrop.presets().includes("A:P5"));
  milkdrop.choose("A:P7");
  await play(milkdrop, 3000);
  assert.equal(milkdrop.current(), "A:P7");
  milkdrop.choose("auto");
  assert.ok(new Set(await play(milkdrop, 200_000, 100)).size > 6);
});

test("a preset that throws in every frame is the only one to pay for it", async () => {
  packs({ "A:P5": { md: { badFrame: true } } });
  const milkdrop = await open({}, { [PACK]: "pack:A", [PRESET]: "A:P1" });
  await play(milkdrop, 200);
  network.delay = () => 400;
  milkdrop.choose("A:P5");
  await play(milkdrop, 6000);
  assert.deepEqual(milkdrop.presets().length, 29);
  assert.equal(failedPresets("milkdrop").has("A:P5"), true);
  assert.ok(milkdrop.current() && milkdrop.current() !== "A:P5");
});

test("a shader this graphics card refuses drops the pack's preset", async () => {
  packs({ "A:P5": { warp: "refused" } });
  card.refuse = (source: string) => source.includes("refused");
  const milkdrop = await open({}, { [PACK]: "pack:A", [PRESET]: "A:P5" });
  await play(milkdrop, 500);
  assert.ok(failedPresets("milkdrop").has("A:P5"));
  assert.ok(milkdrop.current() && milkdrop.current() !== "A:P5");
});

test("a double preset left half-way when the visualizer is closed is not a broken one", async () => {
  const half = { comp: "half" };
  packs({ "A:P5": { double: { first: half, second: half, blend: { pattern: "", progress: 0.5, direction: 0, randoms: [] } } } });
  const milkdrop = await open({}, { [PACK]: "pack:A", [PRESET]: "A:P1" });
  await play(milkdrop, 200);
  milkdrop.choose("A:P5");
  await play(milkdrop, 1000);
  assert.equal(milkdrop.current(), "A:P5", "its first half is on screen");
  milkdrop.destroy();
  await clock.pass(5000);
  assert.equal(failedPresets("milkdrop").size, 0);
});

test("Auto over favourites follows the pack: a pack with one of them plays whole", async () => {
  const milkdrop = await open({ autoFilter: ["A:P1", "A:P2", "A:P3", "B:P9"] }, { [PACK]: "pack:A" });
  assert.deepEqual(new Set(await play(milkdrop, 300_000, 200)), new Set(["A:P1", "A:P2", "A:P3"]));
  milkdrop.choosePool!("pack:B");
  await play(milkdrop, 3000);
  const inB = new Set(await play(milkdrop, 1_200_000, 400));
  assert.ok(inB.size > 25 && [...inB].every((id) => id.startsWith("B:")), `${inB.size} presets`);
  milkdrop.choosePool!("pack:A");
  await play(milkdrop, 3000);
  assert.deepEqual(new Set(await play(milkdrop, 300_000, 200)), new Set(["A:P1", "A:P2", "A:P3"]));
});

test("a preset of another pack takes the list there", async () => {
  const milkdrop = await open({}, { [PACK]: "pack:A", [PRESET]: "A:P7" });
  await play(milkdrop, 200);
  network.delay = () => 300;
  milkdrop.choose("B:P9");
  assert.equal(milkdrop.chosen(), "B:P9");
  await play(milkdrop, 100);
  assert.equal(milkdrop.presets().length, 30, "the old list stays until the new one is there");
  await play(milkdrop, 4000);
  assert.deepEqual([milkdrop.pool!(), milkdrop.current(), storage.get(PACK), storage.get(PRESET)], ["pack:B", "B:P9", "pack:B", "B:P9"]);
});

test("a pack that cannot be fetched changes nothing, one of several is left out, and both are said", async () => {
  const milkdrop = await open({}, { [PACK]: "pack:A", [PRESET]: "A:P7" });
  await play(milkdrop, 200);
  network.files.delete("/B/index.json");
  milkdrop.choosePool!("pack:B");
  await play(milkdrop, 200);
  assert.deepEqual([milkdrop.pool!(), milkdrop.current(), milkdrop.chosen()], ["pack:A", "A:P7", "A:P7"]);
  milkdrop.choosePool!("all");
  await play(milkdrop, 200);
  assert.equal(milkdrop.presets().length, 33);
  assert.equal(said.length, 2);
});

test("a preset that cannot be fetched is tried again and the one before comes back", async () => {
  const milkdrop = await open({}, { [PACK]: "pack:A", [PRESET]: "A:P0" });
  await play(milkdrop, 200);
  network.online = false;
  milkdrop.choose("A:P1");
  await play(milkdrop, 30_000, 100);
  assert.deepEqual([milkdrop.chosen(), milkdrop.current(), said.length], ["A:P0", "A:P0", 1]);
  assert.equal(milkdrop.presets().length, 30);
});

test("a start that fails lets go of the sound, the pointer and the graphics card", async () => {
  wasm = false;
  const node = fakeAnalyser();
  const before = window.addEventListener;
  let pointers = 0;
  window.addEventListener = ((type: string, ...rest: [never]) => { if (type === "pointerup") pointers += 1; before(type, ...rest); }) as never;
  const remove = window.removeEventListener;
  window.removeEventListener = ((type: string, ...rest: [never]) => { if (type === "pointerup") pointers -= 1; remove(type, ...rest); }) as never;
  await assert.rejects(open({}, {}, node), /policy/);
  Object.assign(window, { addEventListener: before, removeEventListener: remove });
  assert.deepEqual([node.connected, pointers, engines[0]!.gl.state.lost], [0, 0, true]);
});

test("a pack's preset that cannot be had at the start leaves one of butterchurn's playing meanwhile", async () => {
  network.files.delete("/A/P5.json");
  const milkdrop = await open({}, { [PACK]: "pack:A", [PRESET]: "A:P5" });
  assert.ok(builtin.includes(milkdrop.current()));
  packs();
  await play(milkdrop, 12_000, 50);
  assert.equal(milkdrop.current(), "A:P5");
});

test("a faster screen does not play the presets faster", async () => {
  for (const rate of [60, 75, 144]) {
    const milkdrop = await open();
    await play(milkdrop, 500, 1000 / rate);
    const before = engines.at(-1)!.frames;
    await play(milkdrop, 2000, 1000 / rate);
    const drawn = (engines.at(-1)!.frames - before) / 2;
    assert.ok(Math.abs(drawn - 60) <= 2, `${rate} Hz: ${drawn}`);
    milkdrop.destroy();
  }
});
