import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { fakeAnalyser, FakeCanvas, forget, network, play } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalOptions, ExternalVisualizer } from "./types";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });
stub("virtual:avs-presets", { default: { index: "/avs/index.json", packs: [{ id: "P", name: "P", count: 1, categories: [] }] }, resources: "/avs/r/", images: [["avsres_texer_circle_heavyblur_21x21.bmp", "0"]] });
const { createAvs } = await import("./avs/index.ts");
const { avsPlotter } = await import("./avs/webvs/avsDraw.ts");
const { overlapsEdge } = await import("./avs/webvs/render/TexerII.ts");
const { resizeGeometry } = await import("./avs/webvs/render/texerParticle.ts");
const { GridMovement } = await import("./avs/webvs/trans/Extras.ts");

type Engine = { getRegisterBank(): Record<string, number> };
const exposed = globalThis as { __avsExpose?: boolean; __avsMain?: Engine };
exposed.__avsExpose = true;

beforeEach(() => { forget(); });

/** AVS playing a preset of these effects. */
async function open(components: object[], options: ExternalOptions = {}): Promise<{ avs: ExternalVisualizer; engine: Engine; uploads(): number }> {
  network.files.clear();
  network.files.set("/avs/index.json", { packs: { P: { chunks: ["one.json"], groups: [{ category: "", group: "", folder: "", presets: [["one", 0]] }] } } });
  network.files.set("/avs/one.json", { one: { clearFrame: true, components } });
  const avs = await createAvs(fakeAnalyser() as never, { preset: "one — P", ...options });
  return { avs, engine: exposed.__avsMain!, uploads: () => (avs.canvas as unknown as FakeCanvas).gl!.state.uploads };
}

const scope = (code: object = {}, more: object = {}) => ({ type: "SuperScope", source: "WAVEFORM", colors: ["#ffffff"], code: { init: "n=2", perFrame: "", perPoint: "x=i*1.6-0.8; y=0", ...code }, ...more });

/** The same two registers from any effect with code: the window's size as it was told. */
const told = (at: number): string => `reg${at}=w; reg${at + 1}=h`;
const everyEffect = [
  scope({ perFrame: told(20) }),
  { type: "TexerII", imageSrc: "", code: { init: "", perFrame: `n=1; ${told(22)}`, perPoint: "x=0; y=0" } },
  { type: "DynamicMovement", code: { init: "", onBeat: "", perFrame: told(24), perPoint: "x=x" }, coord: "RECT", gridW: 4, gridH: 4 },
  { type: "DynamicShift", code: { init: "", onBeat: "", perFrame: told(26) } },
  { type: "Triangle", code: { init: "", onBeat: "", perFrame: `n=1; ${told(28)}`, perPoint: "" } },
  { type: "EffectList", code: { enabled: true, init: "", perFrame: told(30) }, components: [] },
  { type: "GlobalVariables", code: { init: "", onBeat: "", perFrame: told(32) } }
];

test("every effect's code is told the size of AVS's window, now and after every change of the screen's", async () => {
  const { avs, engine } = await open(everyEffect);
  for (const [width, height, w, h] of [[1280, 720, 853, 480], [640, 360, 640, 360], [854, 480, 854, 480]] as const) {
    avs.resize(width, height);
    await play(avs, 200);
    const bank = engine.getRegisterBank();
    everyEffect.forEach(({ type }, index) => {
      const at = 20 + index * 2;
      assert.deepEqual([bank[`reg${at}`], bank[`reg${at + 1}`]], [w, h], `${type}, ${width} × ${height}`);
    });
  }
});

test("what moves the picture is told the frame's own size where the preset lies over every other pixel", async () => {
  const moving = [
    { type: "DynamicMovement", code: { init: "", onBeat: "", perFrame: told(24), perPoint: "x=x" }, coord: "RECT", gridW: 4, gridH: 4 },
    { type: "Movement", code: "reg34=sw; reg35=sh; x=x/(sw/8)", coordinates: "CARTESIAN", output: "Replace", bilinear: false }
  ];
  const list = (output: string) => ({ type: "EffectList", input: "IGNORE", output, components: [scope()] });
  for (const [output, w, h] of [["ADDITIVE", 853, 480], ["EVERY_OTHER_PIXEL", 1280, 720], ["EVERY_OTHER_LINE", 1280, 720]] as const) {
    const { avs, engine } = await open([{ type: "EffectList", input: "IGNORE", output: "REPLACE", components: [list(output)] }, scope({ perFrame: told(20) }), ...moving]);
    avs.resize(1280, 720);
    await play(avs, 200);
    const { reg20, reg21, reg24, reg25, reg34, reg35 } = engine.getRegisterBank();
    assert.deepEqual([reg24, reg25, reg34, reg35], [w, h, w, h], output);
    assert.deepEqual([reg20, reg21], [853, 480], "what draws counts in the window either way");
  }
});

/** The rectangles and the dots a scope draws in one frame, on a screen of that height. */
async function drawn(height: number, code: object, more: object = {}): Promise<{ rects: number[][]; dots: number }> {
  const { avs, engine } = await open([scope(code, more)]);
  avs.resize(Math.round(height * 16 / 9), height);
  await play(avs, 100);
  const plotter = avsPlotter(engine as never) as { rect(...at: number[]): void; plot(...at: number[]): void };
  const seen = { rects: [] as number[][], dots: 0 };
  const { rect, plot } = plotter;
  plotter.rect = function (...at) { seen.rects.push(at); rect.apply(this, at); };
  plotter.plot = function (...at) { seen.dots += 1; plot.apply(this, at); };
  await play(avs, 17, 17);
  return seen;
}

test("a scope's line and dots are as thick on a full screen as in AVS's window", async () => {
  const thick = async (height: number, code: object): Promise<number> => Math.max(...(await drawn(height, code)).rects.map(([, , , tall]) => tall!));
  assert.deepEqual([await thick(480, {}), await thick(720, {})], [1, 2], "the line a preset does not ask for");
  assert.deepEqual([await thick(480, { perFrame: "linesize=h/10" }), await thick(720, { perFrame: "linesize=h/10" })], [48, 72]);
  assert.deepEqual([await thick(480, { perFrame: "linesize=9999" }), await thick(720, { perFrame: "linesize=9999" })], [255, 383], "AVS's limit, of its own window's pixels");
  const dots = async (height: number): Promise<number> => (await drawn(height, {}, { drawMode: "DOTS" })).dots;
  assert.deepEqual([await dots(480), await dots(720)], [2, 8], "two dots: a pixel each, then a block each");
});

test("a wrapped sprite that reaches over the edge is drawn on the other side too, at any size of the screen", () => {
  let cut = 0;
  for (let round = 0; round < 4000; round += 1) {
    const scale = [1, 1.5][round % 2]!;
    const [w, h] = scale === 1 ? [853, 480] as const : [1280, 720] as const;
    const pixels = 8 + Math.floor(Math.random() * 250);
    const size = 0.3 + Math.random() * 2;
    const x = 0.8 + Math.random() * 0.4;
    const box = { left2: 0, top2: 0, right2: 0, bottom2: 0, cx0: 0, cy0: 0, sdx: 0, sdy: 0 };
    if (!resizeGeometry(w, h, pixels, pixels, x, 0, size * scale, size * scale, box)) continue;
    // The sprite's own right side, a pixel or more past the last column it could be drawn in.
    const right = (pixels - 2) / 2 * size * scale + 0.5 + (x + 1) / 2 * (w - 1);
    if (right < w || box.right2 !== w - 1 || x > 1) continue;
    cut += 1;
    assert.ok(overlapsEdge(x, size * scale, pixels, w), `${pixels} px × ${size} at ${x} on ${w}`);
  }
  assert.ok(cut > 100, `${cut} cases`);
});

test("Text uploads a word once, and shows the track that is playing", async () => {
  let title = "First";
  const text = (words: string[], more: object = {}) => ({ type: "Text", text: words, normSpeed: 1, fontHeight: 20, color: "#ffffff", ...more });
  const perSecond = async (component: object): Promise<number> => {
    const { avs, uploads } = await open([component], { track: () => ({ title, artist: "" }), playback: () => ({ position: 5, duration: 10 }) });
    avs.resize(1280, 720);
    await play(avs, 500);
    const before = uploads();
    await play(avs, 1000);
    const made = uploads() - before;
    title = "Second";
    await play(avs, 100);
    const changed = uploads() - before - made;
    title = "First";
    avs.destroy();
    return made * 1000 + changed;
  };
  assert.equal(await perSecond(text(["Hello"])), 0, "one word that never changes");
  assert.equal(await perSecond(text(["$(title)"])), 1, "a title: once for each track");
  assert.ok(await perSecond(text(["Hello", "World"])) > 50_000, "two words, a frame each");
});

test("the grid that stands in for a Movement wraps where the Movement does", () => {
  assert.equal(GridMovement.translate({ code: "x=x+0.02", wrap: true }).wrap, true);
  assert.equal(GridMovement.translate({ code: "x=x+0.02" }).wrap, false);
});
