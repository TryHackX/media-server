import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { openEngine } from "../../../scripts/test-avs.mjs";
import { settled } from "../../../scripts/test-fakes.mjs";

const { apePort, registerVendorPorts } = await import("./avs/webvs/ape/apeHost.ts");
const { MscopesAnalyzer } = await import("./avs/webvs/mscopes/analysis.ts");
const { default: mscopes } = await import("./avs/webvs/mscopes/presets.json");
const { default: starter } = await import("./avs/starter.json");
const { default: compileExpr } = await import("./avs/webvs/expr/compileExpr.ts");

type Effect = Record<string, unknown>;
type Picture = Int32Array & { width: number; height: number };
type Component = Record<string, unknown> & { init(): void };
const page = globalThis as { __avsSynchronousTables?: boolean; __avsTexerGpu?: boolean };

const WHITE = 0xffffff;
const scope = (perPoint = "x=i*2-1; y=0", more: Effect = {}): Effect => ({ type: "SuperScope", source: "WAVEFORM", colors: ["#ffffff"], code: { init: "n=2", perPoint }, ...more });
/** A plug-in's settings as a preset holds them: numbers of four bytes, and names in fields of 260. */
const config = (...parts: (number | string)[]): string => Buffer.concat(parts.map((part) => {
  const bytes = Buffer.alloc(typeof part === "number" ? 4 : 260);
  if (typeof part === "number") bytes.writeInt32LE(part);
  else bytes.write(part, "latin1");
  return bytes;
})).toString("base64");
/** What the effects that do nothing by themselves need in their presets. */
const SETTINGS: Record<string, Effect> = {
  Ape: { apeId: "test: paints", config: "" },
  AVI: { blend: 1, speed: 1, video: { pages: ["/clip.webp"], width: 8, height: 8, length: 2, cols: 2, rows: 1, map: [[0, 0], [0, 1]] } },
  BassSpin: { enabledLeft: true, enabledRight: true, colorLeft: "#ffffff", colorRight: "#ffffff", mode: "LINES" },
  DotGrid: { colors: ["#ffffff"], spacing: 8 },
  Interferences: { numberOfLayers: 2, distance: 5, alpha: 128, speed: 1, blendMode: "REPLACE" },
  Movement: { code: "r=r+0.1", coordinates: "POLAR" },
  MscopesGlitch: { constant: 1 },
  // Shows the first of its buffers, one frame late.
  MultiDelay: { config: config(2, 0, 0, 1) },
  OnBeatClear: { color: "#ff0000", clearBeats: 1, blendMode: "REPLACE" },
  OscilliscopeStar: { colors: ["#ffffff"], size: 8, rotation: 3, audioChannel: "LEFT", positionX: "CENTER" },
  Picture: { file: "avsres_texer_circle_edgeonly_19x19.bmp", blendMode: "REPLACE" },
  PictureII: { image: "avsres_texer_circle_edgeonly_19x19.bmp", output: "REPLACE", onBeatOutput: "REPLACE" },
  Ring: { colors: ["#ffffff"], size: 8, audioSource: "WAVEFORM", audioChannel: "LEFT", positionX: "CENTER" },
  RotatingStars: { colors: ["#ffffff"] },
  Simple: { colors: ["#ffffff"], renderType: "LINES", audioSource: "WAVEFORM", audioChannel: "LEFT", positionY: "TOP" },
  SVP: { library: "test.svp" },
  TexerII: { code: { init: "n=3", perPoint: "x=i*2-1; y=0.15" } },
  TexerV1: { config: config(0, 0, 0, 0, "avsres_texer_circle_edgeonly_19x19.bmp", 0, 10) },
  Text: { text: "AVS", color: "#ffffff", blendMode: "REPLACE", verticalAlign: "CENTER", horizontalAlign: "CENTER" },
  Triangle: { code: { init: "n=1", perPoint: "x1=-1; y1=-1; x2=1; y2=-1; x3=0; y3=1" } }
};
/** They draw nothing: what they are for is tested below. */
const SILENT = new Set(["AVSTransAutomation", "Comment", "CustomBPM", "FramerateLimiter", "GlobalVariables", "SetRenderMode"]);

beforeEach(() => {
  page.__avsSynchronousTables = true;
  page.__avsTexerGpu = undefined;
  registerVendorPorts({
    apes: [{ id: "test: paints", name: "paints", create: () => ({ render: (_: unknown, frame: Uint32Array) => { frame.fill(0x123456); return 0; } }) }],
    svps: [{ file: "test.svp", create: () => ({ render: (frame: Int32Array) => { frame.fill(0x123456); } }) }]
  } as never);
});

test("every effect works in a preset, and keeps what it prepared at its start", async (t) => {
  const { engine, counted, frames, load } = await openEngine();
  engine.getAnalyser().isBeat = () => true;
  const analyze = MscopesAnalyzer.prototype.analyze;
  t.after(() => { MscopesAnalyzer.prototype.analyze = analyze; });
  MscopesAnalyzer.prototype.analyze = function beating(...args) { return Object.assign(analyze.apply(this, args), { beat: true, bass: 1 }); };
  const work = (): number => counted.draws() + counted.uploads() + counted.reads;
  const measured = async (components: Effect[]): Promise<number> => {
    load(components, { clearFrame: true });
    // Pictures and tables arrive between the frames.
    for (let turn = 0; turn < 3; turn += 1) {
      frames(1);
      await settled();
    }
    const before = work();
    frames(6);
    return work() - before;
  };
  const alone = await measured([scope()]);
  const classes = Object.entries((engine as unknown as { componentRegistry: { components: Record<string, { prototype: Component }> } }).componentRegistry.components);
  assert.ok(classes.length > 90);
  const wrong: string[] = [];
  for (const [type, { prototype }] of classes) {
    const prepared: [Component, Record<string, unknown>][] = [];
    const own = Object.getOwnPropertyDescriptor(prototype, "init");
    const init = prototype.init;
    prototype.init = function kept(this: Component) {
      init.call(this);
      prepared.push([this, { ...this }]);
    };
    try {
      load([{ type, ...SETTINGS[type] }]);
      for (const [made, fields] of prepared) {
        for (const [field, value] of Object.entries(fields)) if (value !== undefined && !Object.is(made[field], value)) wrong.push(`${type} loses ${field}`);
      }
      if (!prepared.length) wrong.push(`${type} never started`);
      const extra = (await measured([scope(), { type, ...SETTINGS[type] }])) - alone;
      if (extra <= 0 !== SILENT.has(type)) wrong.push(`${type} did ${extra} more than nothing`);
    } catch (error) {
      wrong.push(`${type}: ${(error as Error).message}`);
    }
    if (own) Object.defineProperty(prototype, "init", own);
    else delete (prototype as Partial<Component>).init;
  }
  assert.deepEqual(wrong, []);
});

test("the project's own presets say whose they are, and are written as AVS reads them", async () => {
  assert.deepEqual([starter.author, starter.license], ["TryHackX", "MIT"]);
  const { engine } = await openEngine();
  const { components: known } = (engine as unknown as { componentRegistry: { components: Record<string, unknown> } }).componentRegistry;
  for (const [name, { category, components }] of Object.entries(starter.presets)) {
    assert.ok(category, name);
    for (const { type, code = {} } of components as unknown as (Effect & { code?: Record<string, string> })[]) {
      assert.ok(known[type as string], `${name}: ${String(type)}`);
      const sections = Object.keys(code);
      const { compiled } = compileExpr({ ...code, _dialect: "ns-eel" }, sections) as unknown as { compiled: Record<string, boolean> };
      assert.deepEqual(sections.filter((section) => code[section]!.trim() && !compiled[section]), [], `${name}: ${String(type)}`);
    }
  }
});

test("the presets of the repository play, and give back everything they took", async () => {
  const { play, everything } = await openEngine();
  const presets = Object.values({ ...mscopes, ...starter.presets } as unknown as Record<string, { components: Effect[] }>);
  assert.equal(presets.length, 17 + 24);
  const round = (): number => {
    for (const { components } of presets) play(components, 4);
    play([]);
    return everything();
  };
  const first = round();
  assert.equal(round(), first);
});

/** The rows (or columns) of a picture where something is written, first and last. */
const span = (picture: Picture, down: boolean): [number, number] => {
  const at = [...picture.keys()].filter((index) => picture[index]! >= 0).map((index) => (down ? Math.floor(index / picture.width) : index % picture.width));
  return [at.reduce((a, b) => Math.min(a, b), Infinity), at.reduce((a, b) => Math.max(a, b), -Infinity)];
};
const amount = (picture: Picture): number => picture.reduce((sum, colour) => sum + (colour >= 0 ? 1 : 0), 0);

test("a scope joins its points with lines or leaves them dots, as wide as Set Render Mode says", async () => {
  const { load, frames, written } = await openEngine();
  const drawn = (...components: Effect[]): Picture => {
    load(components);
    written.length = 0;
    frames(1);
    return written.at(-1) as Picture;
  };
  const line = drawn(scope());
  // AVS leaves out a line's last pixel.
  assert.deepEqual([...span(line, true), ...span(line, false)], [180, 180, 0, 638]);
  assert.equal(amount(line), 639);
  assert.equal(amount(drawn(scope("x=i-0.5; y=0", { drawMode: "DOTS" }))), 2);
  const wide = drawn({ type: "SetRenderMode", blend: "REPLACE", lineSize: 5 }, scope());
  assert.equal(span(wide, true)[1] - span(wide, true)[0] + 1, 5);
});

test("Simple's wave is as tall as in Winamp: the loudest sound reaches over half the window", async () => {
  const { load, frames, written } = await openEngine();
  for (const [renderType, positionY, middle] of [["LINES", "TOP", 90], ["DOTS", "TOP", 90], ["LINES", "BOTTOM", 270], ["DOTS", "CENTER", 180]] as const) {
    load([{ ...SETTINGS.Simple, type: "Simple", renderType, positionY }]);
    written.length = 0;
    frames(20);
    const [top, bottom] = (written as Picture[]).map((picture) => span(picture, true)).reduce(([a, b], [c, d]) => [Math.min(a, c), Math.max(b, d)]);
    // The tone swings by 90 of 128 either way, and 128 is a quarter of the window.
    assert.ok(Math.abs((top + bottom) / 2 - middle) <= 2 && Math.abs(bottom - top - 126) <= 4, `${renderType} ${positionY}: rows ${top} to ${bottom}`);
  }
});

test("of two triangles with a depth the nearer one is seen, whichever is drawn first", async () => {
  const { load, frames, written } = await openEngine();
  const triangle = { init: "n=2", perPoint: "x1=-1; y1=-1; x2=1; y2=-1; x3=0; y3=1; zbuf=1; zbclear=1; red1=i; green1=0; blue1=1-i; z1=if(near, i, 1-i)*0.3+0.1" };
  for (const [near, colour] of [[1, 0xff0000], [0, 0x0000ff]] as const) {
    load([{ type: "Triangle", code: { ...triangle, perFrame: `near=${near}; zbclear=1` } }]);
    written.length = 0;
    frames(1);
    const picture = written.at(-1) as Picture;
    assert.equal(picture[180 * picture.width + 320], colour, `the ${near ? "second" : "first"} is nearer`);
  }
});

test("Texer II turns its bitmap over, and wraps it round the edges only when told to", async (t) => {
  page.__avsTexerGpu = false;
  // A bitmap of 32 × 32 that is brighter to the right in red, and downwards in green.
  const create = document.createElement;
  t.after(() => { document.createElement = create; });
  document.createElement = ((tag: string) => {
    const made = create.call(document, tag);
    if (tag === "canvas") {
      const flat = made.getContext("2d") as unknown as { getImageData: unknown };
      flat.getImageData = (_x: number, _y: number, width: number, height: number) => ({
        width, height, data: Uint8ClampedArray.from({ length: width * height * 4 }, (_, at) => [40 + 6 * ((at >> 2) % width), 40 + 6 * Math.floor((at >> 2) / width), 0, 255][at & 3]!)
      });
    }
    return made;
  }) as typeof create;
  const { load, frames, returned } = await openEngine();
  const drawn = async (perPoint: string, more: Effect = {}) => {
    load([{ type: "TexerII", resizing: true, colorFiltering: false, code: { init: "n=1", perPoint }, ...more }], { clearFrame: true });
    await settled();
    returned.length = 0;
    frames(1);
    const frame = returned.at(-1) as Uint8Array & { width: number };
    return (x: number, y: number): number[] => [...frame.subarray((y * frame.width + x) * 4, (y * frame.width + x) * 4 + 2)];
  };
  const grows = (before: number, after: number): string => (after > before + 30 ? "up" : before > after + 30 ? "down" : "same");
  for (const [sizes, across, down] of [["sizex=1; sizey=1", "up", "up"], ["sizex=-1; sizey=1", "down", "up"], ["sizex=1; sizey=-1", "up", "down"], ["sizex=-1; sizey=-1", "down", "down"]] as const) {
    const at = await drawn(`x=0; y=0; ${sizes}`);
    assert.deepEqual([grows(at(310, 180)[0]!, at(330, 180)[0]!), grows(at(320, 170)[1]!, at(320, 190)[1]!)], [across, down], sizes);
  }
  const [inside, beyond] = [[630, 180], [6, 180]] as const;
  const kept = await drawn("x=1; y=0");
  const wrapped = await drawn("x=1; y=0", { wrapAround: true });
  assert.ok(kept(...inside)[0] !== 200 && wrapped(...inside)[0] !== 200, "it is drawn at the edge");
  assert.equal(kept(...beyond)[0], 200, "and stays there");
  assert.notEqual(wrapped(...beyond)[0], 200, "or goes round");
});

test("the effects that draw nothing change what the others do", async () => {
  const { engine, load, frames, written } = await openEngine();
  const row = (...components: Effect[]): number => {
    load(components);
    written.length = 0;
    // A steady tone has a beat at its start only.
    frames(20);
    return span(written.at(-1) as Picture, true)[0];
  };
  assert.equal(row({ type: "GlobalVariables", code: { perFrame: "reg05=0.5" } }, scope("x=i*2-1; y=reg05")), 270);
  const beat = scope("x=i*2-1; y=b*0.5");
  assert.equal(row(beat), 180);
  assert.equal(row({ type: "CustomBPM", mode: "ARBITRARY", arbitraryValue: 1 }, beat), 270);
  load([{ type: "FramerateLimiter", limit: 20 }]);
  frames(1);
  assert.equal((engine as unknown as { avsFrameInterval: number }).avsFrameInterval, 50);
});

test("Normalise stretches a dull picture to the whole range, and leaves a full one alone", () => {
  const effect = apePort("Trans: Normalise")!.create(Uint8Array.of(1, 0, 0, 0))!;
  const dull = Int32Array.of(0x404040, 0x808080, 0xc0c0c0);
  assert.equal(effect.render({} as never, dull as never, undefined as never, 3, 1), 0);
  assert.deepEqual([...dull].map((colour) => colour.toString(16)), ["0", "7f7f7f", "ffffff"]);
  assert.equal(effect.render({} as never, Int32Array.of(0, WHITE) as never, undefined as never, 2, 1), -1);
  assert.equal(apePort("Trans: Normalise")!.create(Uint8Array.of(0, 0, 0, 0)), null);
});
