import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { card, fakeAnalyser, FakeCanvas, forget, network, play, storage } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalOptions, ExternalVisualizer } from "./types";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });
stub("virtual:avs-presets", { default: { index: "/avs/index.json", packs: [{ id: "P", name: "P", count: 1, categories: [] }] }, resources: "/avs/r/", images: [] });
type Job = { id: number };
const jobs: Job[] = [];
const workers: { onmessage(event: object): void }[] = [];
Object.assign(globalThis, {
  Worker: class {
    onmessage = (): void => undefined;
    constructor() { workers.push(this); }
    postMessage(job: Job): void { jobs.push(job); }
  }
});
const { failedPresets } = await import("./failed-presets.ts");
const { createAvs } = await import("./avs/index.ts");
const eel = await import("./avs/eel.ts");
const { registerVendorPorts } = await import("./avs/webvs/ape/apeHost.ts");
const { buildMovementTable } = await import("./avs/webvs/trans/movementTable.ts");

const PRESET = "media-visualizer-preset:avs";
const TRYING = "media-visualizer-trying:avs";
/** Hours of filling memory, in EEL2: only there may a loop hold two statements. */
const ENDLESS = "loop(1000000, memset(0, 0, 1048576); a = a + 1)";
type Engine = { loadPreset(preset: object): void; start(): void };
const exposed = globalThis as { __avsExpose?: boolean; __avsMain?: Engine; __avsStep?: (time: number) => boolean };
exposed.__avsExpose = true;

const scope = (code: object = {}) => ({ type: "SuperScope", source: "WAVEFORM", colors: ["#ffffff"], code: { init: "n=2", perPoint: "x=i*2-1; y=0", ...code } });
const id = (name: string): string => `${name} — P`;

beforeEach(() => {
  forget();
  failedPresets("avs").clear();
  card.refuse = () => false;
  jobs.length = 0;
});

/** AVS with a list of these presets, the first of them pinned. */
async function open(presets: Record<string, object[]>, options: ExternalOptions = {}, saved: Record<string, string> = {}): Promise<ExternalVisualizer> {
  const names = Object.keys(presets);
  network.files.clear();
  network.files.set("/avs/index.json", { packs: { P: { chunks: ["all.json"], groups: [{ category: "", group: "", folder: "", presets: names.map((name) => [name, 0]) }] } } });
  network.files.set("/avs/all.json", Object.fromEntries(names.map((name) => [name, { clearFrame: true, components: presets[name] }])));
  for (const [key, value] of Object.entries(saved)) storage.set(key, value);
  const avs = await createAvs(fakeAnalyser() as never, Object.keys(saved).length ? options : { preset: id(names[0]!), ...options });
  avs.resize(640, 360);
  return avs;
}
const glOf = (avs: ExternalVisualizer) => (avs.canvas as unknown as FakeCanvas).gl!;

test("a preset whose loops would never end is passed over, and the next one plays", async () => {
  const macros = `${Array.from({ length: 9 }, (_, at) => `#define f${9 - at}(x) ${Array(4).fill(`f${8 - at}(x)`).join("+")}`).join("\r\n")}\r\n#define f0(x) (x)\r\n`;
  const avs = await open({
    good: [scope()],
    loops: [scope({ perFrame: ENDLESS })],
    macros: [{ type: "AVSTransAutomation", code: macros, translateFirstLevel: true }, scope({ perPoint: "x=f9(i)" })]
  });
  for (const bad of ["loops", "macros"]) {
    await play(avs, 500);
    avs.choose(id(bad));
    await play(avs, 1000);
    assert.ok(failedPresets("avs").has(id(bad)), bad);
    assert.equal(avs.current(), id("good"));
  }
  const before = glOf(avs).state.draws;
  await play(avs, 200);
  assert.ok(glOf(avs).state.draws > before);
});

test("a preset that froze the page is passed over the next time it opens", async () => {
  const avs = await open({ good: [scope()], froze: [scope()] }, {}, { [PRESET]: id("froze"), [TRYING]: id("froze") });
  await play(avs, 500);
  assert.deepEqual([avs.chosen(), avs.presets(), storage.get(TRYING) ?? null], ["auto", [id("good")], null]);
});

test("a preset is under suspicion only while its code runs for the first time", async () => {
  const seen: string[] = [];
  const suspected = (): string => storage.get(TRYING) ?? "nobody";
  registerVendorPorts({ apes: [{
    id: "watch", name: "watch",
    create: () => {
      seen.push(suspected());
      return { render: () => { seen.push(suspected()); return -1; } };
    }
  }] } as never);
  const avs = await open({ good: [{ type: "Ape", apeId: "watch", config: "" }] });
  assert.equal(suspected(), "nobody", "closing the page now blames no preset");
  await play(avs, 100);
  assert.deepEqual(seen.slice(0, 4), [id("good"), id("good"), "nobody", "nobody"], "loading, the first frame, the second and the third");
  assert.equal(suspected(), "nobody");
});

test("a Movement whose loops take too long for every pixel keeps to its grid, one whose worker failed gets its table here", async () => {
  const movement = (code: string) => ({ type: "Movement", code, coordinates: "CARTESIAN", output: "Replace", bilinear: true });
  const avs = await open({ endless: [scope(), movement("x=x+0*loop(9,assign(a,a+1))")], failing: [scope(), movement("x=x*0.98")] });
  await play(avs, 100);
  assert.equal(jobs.length, 1);
  const sent = glOf(avs).state.uploads;
  workers[0]!.onmessage({ data: { endless: true, id: jobs[0]!.id } });
  assert.equal(glOf(avs).state.uploads, sent, "an answer without a table is not taken for one");
  avs.resize(640, 360);
  const before = glOf(avs).state.draws;
  await play(avs, 300);
  assert.deepEqual([jobs.length, avs.current()], [1, id("endless")], "not asked for again");
  assert.ok(glOf(avs).state.draws > before);

  avs.choose(id("failing"));
  await play(avs, 600);
  const job = jobs.at(-1)!;
  const asked = jobs.length;
  const uploads = glOf(avs).state.uploads;
  workers[0]!.onmessage({ data: { error: "out of memory", id: job.id } });
  await play(avs, 300);
  assert.deepEqual([jobs.length, failedPresets("avs").size], [asked, 0]);
  assert.ok(glOf(avs).state.uploads > uploads, "the table went to the card");
});

test("a table that would take minutes is given up, and leaves the frame's work alone", () => {
  const main = { getAnalyser: () => ({}), getBootTime: () => 0, getRegisterBank: () => ({}), getRctx: () => ({ getGl: () => ({ drawingBufferWidth: 64, drawingBufferHeight: 48 }) }) };
  const table = (code: string) => buildMovementTable(32767, 64, 48, { code, dialect: "eel2", rect: true, sh: 48, subpixel: true, sw: 64, wrap: false }, main);
  eel.workLeft.value = 12_345;
  assert.equal(table("loop(1000000, loop(1000000, a = a + 1)); x = x * 0.9;"), null);
  assert.ok(table("loop(20, a = a + 1); x = x * 0.9;"));
  assert.equal(eel.workLeft.value, 12_345);
});

test("simulations need float textures: without them their presets are passed over, not black", async () => {
  const simulations = ["MscopesFluid", "MscopesReactionDiffusion", "MscopesFlowParticles"];
  const others = ["MscopesScope", "MscopesRing", "MscopesParticles", "MscopesVectorscope", "MscopesStarfield", "MscopesBloom", "MscopesVignette"];
  for (const floats of [true, false]) {
    await open({ good: [scope()] });
    const engine = exposed.__avsMain!;
    const { canvas } = engine as unknown as { canvas: FakeCanvas };
    const { getExtension } = canvas.gl!;
    if (!floats) canvas.gl!.getExtension = (name: string) => (/float/.test(name) ? null : getExtension(name));
    const loads = (type: string): boolean => {
      try {
        engine.loadPreset({ components: [{ type }] });
        engine.start();
        exposed.__avsStep!(1000);
        return true;
      } catch {
        return false;
      }
    };
    assert.deepEqual(simulations.map(loads), simulations.map(() => floats), `float textures: ${floats}`);
    assert.deepEqual(others.map(loads), others.map(() => true), `float textures: ${floats}`);
  }
});

test("a convolution divides by whatever a file says without hanging", async () => {
  await open({ good: [scope()] });
  const engine = exposed.__avsMain!;
  const division = (scale: number): string => {
    const sources: string[] = [];
    card.refuse = (source: string) => { sources.push(source); return false; };
    // Nine by nine is not AVS's own size: the general shader, with its division written out.
    engine.loadPreset({ components: [{ type: "Convolution", kernel: Array.from({ length: 81 }, (_, at) => at % 3), scale, autoScale: false, edgeMode: "EXTEND" }] });
    engine.start();
    exposed.__avsStep!(1000);
    card.refuse = () => false;
    return /vec3 y = x;|vec3 y = floor\(x [^;]+;|vec3 hi = .*\n?.*vec3 y = .*/.exec(sources.join("\n"))?.[0] ?? "";
  };
  assert.equal(division(1), "vec3 y = x;");
  assert.equal(division(1024), "vec3 y = floor(x / 1024.0);");
  assert.equal(division(-2147483648), "vec3 y = floor(x / 2147483648.0);");
  const multiplied = division(3);
  assert.match(multiplied, /65536/);
  assert.equal(division(1073741825).replace(/\d+\.\d+/g, "#"), multiplied.replace(/\d+\.\d+/g, "#"));
});

test("a preset is loaded from a copy: coming back to it translates its macros from the start", async () => {
  await open({ good: [scope()] });
  const preset = { components: [{ type: "AVSTransAutomation", code: "#define sin(x) sin((x)*$pi)\r\n", translateFirstLevel: true }, { type: "EffectList", components: [scope({ perPoint: "x=sin(i); y=0" })] }] };
  const before = structuredClone(preset);
  exposed.__avsMain!.loadPreset(preset);
  assert.deepEqual(preset, before);
});

test("a plug-in's port that fails lets go of what it held, once", async () => {
  let ended = 0;
  const port = (name: string, end: () => void) => ({ id: name, name, create: () => ({ render() { throw new Error("broken"); }, destroy: end }) });
  registerVendorPorts({ apes: [port("fails", () => { ended += 1; }), port("fails twice", () => { ended += 1; throw new Error("again"); })] } as never);
  await open({ good: [scope()] });
  const engine = exposed.__avsMain!;
  for (const apeId of ["fails", "fails twice"]) {
    ended = 0;
    engine.loadPreset({ components: [{ type: "Ape", apeId, config: "" }] });
    engine.start();
    for (let frame = 0; frame < 3; frame += 1) exposed.__avsStep!(1000 + frame * 17);
    assert.equal(ended, 1, apeId);
    engine.loadPreset({ components: [] });
    assert.equal(ended, 1, apeId);
  }
});
