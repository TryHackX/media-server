/** The AVS engine itself on the fake graphics card, for tests of its effects. */
import { card, fakeAnalyser, forget, network } from "./test-fakes.mjs";
import { stub } from "./test-hooks.mjs";

const from = (path) => new URL(`../src/shared/visualizations/${path}`, import.meta.url).href;
/** The pictures of a build without packs: webvs's own. */
const IMAGES = ["avsres_texer_circle_edgeonly_19x19.bmp", "avsres_texer_circle_heavyblur_21x21.bmp"];
stub(from("../toast.ts"), { showToast: () => undefined });
stub("virtual:avs-presets", { default: { index: "/avs/index.json", packs: [{ id: "P", name: "P", count: 1, categories: [] }] }, resources: "/avs/r/", images: IMAGES.map((name) => [name, "1"]) });
globalThis.__avsExpose = true;

let time = 1000;

/** The engine of a visualizer in a window of 640 × 360 that plays an empty preset. */
export async function openEngine() {
  const { createAvs } = await import(from("avs/index.ts"));
  const { avsPlotter } = await import(from("avs/webvs/avsDraw.ts"));
  const { cpuFrameRun } = await import(from("avs/webvs/cpuFrameRun.ts"));
  forget();
  card.refuse = () => false;
  network.files.clear();
  network.files.set("/avs/index.json", { packs: { P: { chunks: ["one.json"], groups: [{ category: "", group: "", folder: "", presets: [["one", 0]] }] } } });
  network.files.set("/avs/one.json", { one: { components: [] } });
  const avs = await createAvs(fakeAnalyser(), { preset: "one — P" });
  avs.resize(640, 360);
  const engine = globalThis.__avsMain;
  const gl = engine.canvas.gl;
  const counted = { programs: 0, uploads: () => gl.state.uploads, draws: () => gl.state.draws, reads: 0 };
  const { createProgram, readPixels } = gl;
  gl.createProgram = () => { counted.programs += 1; return createProgram(); };
  gl.readPixels = (...args) => { counted.reads += 1; return readPixels(...args); };

  /** What scopes, triangles and their like write, before the card gets it: a picture of 0xRRGGBB, −1 where nothing was written. */
  const written = [];
  const plotter = avsPlotter(engine);
  const flush = plotter.flush;
  plotter.flush = function kept(...args) {
    const { width, height, rects, rect16, rect32 } = this;
    const picture = Object.assign(new Int32Array(width * height).fill(-1), { width, height });
    for (let index = 0; index < rects; index += 1) {
      const [x, y, w, h] = rect16.subarray(index * 6, index * 6 + 4);
      for (let row = y; row < y + h; row += 1) picture.fill(rect32[index * 3 + 2], row * width + x, row * width + x + w);
    }
    if (rects) written.push(picture);
    return flush.apply(this, args);
  };
  /** The frames the processor drew on, as they go back to the card: RGBA bytes, the top row first. */
  const returned = [];
  const run = cpuFrameRun(engine);
  const giveBack = run.flush;
  run.flush = function kept(...args) {
    if (this.pending) returned.push(Object.assign(this.pixels.slice(0, this.width * this.height * 4), { width: this.width, height: this.height }));
    return giveBack.apply(this, args);
  };

  const frames = (count) => { for (let frame = 0; frame < count; frame += 1) globalThis.__avsStep((time += 17)); };
  const load = (components, more = {}) => {
    engine.stop();
    engine.loadPreset({ components, ...more });
    engine.start();
  };
  return {
    engine, counted, frames, load, written, returned,
    /** How many textures there are. */
    textures: () => [...gl.state.live.values()].filter((kind) => kind === "Texture").length,
    everything: () => gl.state.live.size,
    play(components, count = 3) {
      load(components);
      frames(count);
    }
  };
}
