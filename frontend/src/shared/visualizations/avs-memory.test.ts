import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { card, clock, fakeAnalyser, FakeCanvas, forget, network } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });
stub("virtual:avs-presets", { default: { index: "/avs/index.json", packs: [{ id: "P", name: "P", count: 1, categories: [] }] }, resources: "/avs/r/", images: [] });
type Job = { id: number; w: number };
const jobs: Job[] = [];
let cancelled = 0;
Object.assign(globalThis, {
  Worker: class {
    onmessage = null;
    onerror = null;
    postMessage(job: Job & { cancel?: number }): void {
      if (job.cancel) cancelled += 1;
      else jobs.push(job);
    }
  }
});
const { createAvs } = await import("./avs/index.ts");
const { registerVendorPorts } = await import("./avs/webvs/ape/apeHost.ts");

type Effect = Record<string, unknown>;
type Engine = { canvas: FakeCanvas; loadPreset(preset: object, options?: object): void; start(): void; stop(): void; notifyResize(): void; listenerCount(event: string): number };
const exposed = globalThis as { __avsExpose?: boolean; __avsMain?: Engine; __avsStep?: (time: number) => boolean; __avsSynchronousTables?: boolean };
exposed.__avsExpose = true;

let time = 1000;
/** The engine of a visualizer that plays an empty preset. */
async function start() {
  forget();
  card.refuse = () => false;
  network.files.clear();
  network.files.set("/avs/index.json", { packs: { P: { chunks: ["one.json"], groups: [{ category: "", group: "", folder: "", presets: [["one", 0]] }] } } });
  network.files.set("/avs/one.json", { one: { components: [] } });
  const avs = await createAvs(fakeAnalyser() as never, { preset: "one — P" });
  avs.resize(640, 360);
  const engine = exposed.__avsMain!;
  const gl = engine.canvas.gl!;
  const counted = { programs: 0, uploads: () => gl.state.uploads, reads: 0 };
  const { createProgram, readPixels } = gl;
  gl.createProgram = () => { counted.programs += 1; return createProgram(); };
  gl.readPixels = (...args: unknown[]) => { counted.reads += 1; return readPixels(...args); };
  const frames = (count: number): void => { for (let frame = 0; frame < count; frame += 1) exposed.__avsStep!((time += 17)); };
  return {
    engine, counted, frames,
    /** How many textures there are. */
    textures: (): number => [...gl.state.live.values()].filter((kind) => kind === "Texture").length,
    everything: (): number => gl.state.live.size,
    play(components: Effect[], count = 3): void {
      engine.stop();
      engine.loadPreset({ components });
      engine.start();
      frames(count);
    }
  };
}

const list = (components: Effect[] = [], more: Effect = {}): Effect => ({ type: "EffectList", input: "IGNORE", output: "ADDITIVE", components, ...more });
const scope = { type: "SuperScope", source: "WAVEFORM", colors: ["#ffffff"], code: { init: "n=2", perPoint: "x=i*2-1; y=0" } };
const broken = { type: "Convolution", kernel: [1, 2], scale: 1 };

beforeEach(() => {
  jobs.length = 0;
  cancelled = 0;
  exposed.__avsSynchronousTables = false;
});

test("the programs of a preset are made once, for all its effects and every time it comes back", async () => {
  const { counted, play } = await start();
  const preset = [scope, { type: "Invert" }, { type: "Invert" }, { type: "Mirror" }, list([{ type: "Invert" }, { type: "Mosaic", squareCount: 10 }])];
  play(preset);
  const first = counted.programs;
  assert.ok(first > 0 && first < 12, `${first} programs`);
  play([{ type: "FastBrightness", factor: 2 }]);
  const after = counted.programs;
  play(preset);
  play(preset);
  assert.equal(counted.programs, after);
});

test("what never draws compiles nothing, and thousands of presets do not fill the card", async () => {
  const { counted, play, engine } = await start();
  play([{ type: "Invert", enabled: false }, { type: "Movement", builtinEffect: "none" }]);
  assert.equal(counted.programs, 0);
  const programs = (): number => [...engine.canvas.gl!.state.live.values()].filter((kind) => kind === "Program").length;
  for (let index = 0; index < 700; index += 1) play([{ type: "Convolution", kernel: Array.from({ length: 81 }, (_, at) => (at === 40 ? index + 3 : at % 3)), scale: 9, autoScale: false }], 1);
  assert.ok(counted.programs >= 700 && programs() <= 520, `${programs()} of ${counted.programs}`);
});

test("a preset that cannot be built leaves nothing behind", async () => {
  const { engine, play, everything } = await start();
  play([list([scope, { type: "Water" }]), list([list([scope])])]);
  play([]);
  const [things, listeners] = [everything(), engine.listenerCount("resize")];
  for (let attempt = 0; attempt < 5; attempt += 1) {
    assert.throws(() => play([list([scope, { type: "Water" }]), list([list([scope]), broken])]));
  }
  play([]);
  assert.deepEqual([everything(), engine.listenerCount("resize")], [things, listeners]);
});

test("the frames of a delay go back to the card with the next preset", async () => {
  const { play, textures } = await start();
  play([]);
  const before = textures();
  const delay = { type: "VideoDelay", useBeats: false, delay: 10 };
  play([delay, delay, delay], 30);
  assert.ok(textures() > before + 15, `${textures()} textures with the delay`);
  play([]);
  assert.ok(textures() <= before + 4, `${textures()} after it, ${before} before`);
  play([{ type: "Water" }, delay], 20);
  play([]);
  assert.ok(textures() <= before + 4, `${textures()} after another`);
});

test("effect lists share the texture they need only while they draw", async () => {
  const { engine, play, textures } = await start();
  play([]);
  const before = textures();
  play([...Array.from({ length: 12 }, () => list([{ type: "Invert" }])), list([list([list([{ type: "Invert" }])])])]);
  assert.ok(textures() <= before + 15 + 4, `${textures() - before} more textures for 15 lists`);
  engine.canvas.width = 800;
  engine.notifyResize();
  play([]);
  assert.ok(textures() <= before + 5, `${textures()} after them, ${before} before`);
});

test("while a window's edge is dragged no table is begun for every size", async () => {
  const { engine, play, frames } = await start();
  play([scope, { type: "Movement", code: "x=x*0.98", coordinates: "CARTESIAN", output: "Replace", bilinear: true }]);
  assert.equal(jobs.length, 1, "the first size at once");
  for (let step = 0; step < 60; step += 1) {
    engine.canvas.width = 640 + step * 4;
    engine.notifyResize();
    await clock.pass(17, 17);
    frames(1);
  }
  assert.equal(jobs.length, 1);
  await clock.pass(400);
  frames(1);
  assert.deepEqual([jobs.length, jobs.at(-1)!.w, cancelled], [2, 640 + 59 * 4, 1]);
});

test("a plug-in's frame goes to the processor and back only when something changes it", async () => {
  const { counted, play, frames } = await start();
  const cost = (components: Effect[]): number[] => {
    play(components, 3);
    const [reads, uploads] = [counted.reads, counted.uploads()];
    frames(1);
    return [counted.reads - reads, counted.uploads() - uploads];
  };
  const normalise = (on: number): Effect => ({ type: "Ape", apeId: "Trans: Normalise", config: Buffer.from([on, 0, 0, 0]).toString("base64") });
  card.brightness = 200;
  assert.deepEqual(cost([normalise(0)]), [0, 0], "switched off");
  assert.deepEqual(cost([normalise(1)]), [1, 1], "a dim frame is stretched");
  const port = (id: string, render: (context: { globalBuffer(...at: unknown[]): Int32Array }) => number) => ({ id, name: id, create: () => ({ render }) });
  registerVendorPorts({ apes: [
    port("idle", () => -1),
    port("reads", (context) => { context.globalBuffer(1, true, false); return -1; }),
    port("writes", (context) => { context.globalBuffer(1, true)[0] = 1; return -1; })
  ] } as never);
  const plugin = (apeId: string): Effect => ({ type: "Ape", apeId, config: "" });
  assert.deepEqual(cost([plugin("idle")]), [1, 0]);
  assert.deepEqual(cost([plugin("reads")]), [2, 0]);
  assert.deepEqual(cost([plugin("writes")]), [2, 1]);
});

test("triangles take a depth buffer only when one of them asks for it", async () => {
  const { play } = await start();
  const triangle = (zbuf: number): Effect => ({ type: "Triangle", code: { init: "", onBeat: "", perFrame: "n=1", perPoint: `x1=-1;y1=-1;x2=1;y2=-1;x3=0;y3=1;z1=1;zbuf=${zbuf}` } });
  const { Uint32Array: own } = globalThis;
  let taken = 0;
  globalThis.Uint32Array = new Proxy(own, { construct(target, args: [number]) { if (args[0] === 640 * 360) taken += 1; return new target(...args); } });
  try {
    play([triangle(0)]);
    assert.equal(taken, 0);
    play([triangle(1)], 5);
    assert.equal(taken, 1);
  } finally {
    globalThis.Uint32Array = own;
  }
});
