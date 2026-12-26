import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { card, clock, FakeCanvas, fakeAnalyser, forget, network, play, setOnline, storage } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalOptions, ExternalVisualizer } from "./types";

const said: string[] = [];
stub(new URL("../toast.ts", import.meta.url), { showToast: (text: string) => { said.push(text); } });
/** The videos the page plays. */
const videos: { paused: boolean }[] = [];
const createElement = document.createElement;
document.createElement = ((tag: string) => {
  const made = createElement(tag);
  if (tag !== "video") return made;
  const video = Object.assign(made, { paused: false, readyState: 0, currentTime: 0, pause() { video.paused = true; }, play: async () => undefined, load: () => undefined });
  videos.push(video);
  return video;
}) as never;

const { failedPresets } = await import("./failed-presets.ts");
const { createShaders } = await import("./shaders/index.ts");

const entry = (id: string, more: object = {}) => ({
  id, source: "volts", kind: "viz", group: "volts-audio", name: id, file: id, authors: [], byline: "", description: "", audio: true, url: `/s/${id}.json`, multipass: false, ...more
});
const program = (id: string, more: object = {}) => ({
  passes: [{ draw: 0, inputs: [], vertex: "void main(){}", fragment: `/*${id}*/ void main(){}` }], buffers: 1, previous: [], output: 0, swap: "frame", limit: 0,
  uniforms: {}, textures: [], audio: [], ...more
});
const picture = (file: string, video = false) => ({ textures: [{ uniform: "input0", files: [file], clamp: false, cube: false, video }] });

function files(presets: [entry: ReturnType<typeof entry>, program: object][]): void {
  network.files.clear();
  network.files.set("/index.json", { presets: presets.map(([each]) => each), crossfades: null, images: { "own.jpg": "/own.jpg", "film.mp4": "/film.mp4" } });
  network.files.set("/own.jpg", "a picture");
  for (const [each, made] of presets) network.files.set(each.url, made);
}

beforeEach(() => {
  forget();
  failedPresets("shaders").clear();
  said.length = videos.length = 0;
  files([..."ABC"].map((id) => [entry(id), program(id)]));
});

async function open(preset?: string, options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  const shaders = await createShaders(fakeAnalyser() as never, { ...options, ...(preset ? { preset } : {}) }, { index: "/index.json", count: 3, sources: ["volts"] });
  shaders.resize(1000, 500);
  await play(shaders, 500);
  return shaders;
}

test("a picture that did not come sets its shaders aside, and they play once it can be had", async () => {
  files([[entry("A"), program("A")], ...["T1", "T2", "T3"].map((id) => [entry(id), program(id, picture("own.jpg"))] as [ReturnType<typeof entry>, object])]);
  const shaders = await open("A");
  setOnline(false);
  shaders.choose("T1");
  await play(shaders, 2000);
  assert.deepEqual([failedPresets("shaders").size, shaders.presets().length], [0, 4]);
  setOnline(true);
  await play(shaders, 1000);
  assert.equal(shaders.current(), "T1");
  shaders.choose("T2");
  await play(shaders, 1000);
  assert.equal(shaders.current(), "T2");
});

test("a shader the graphics card refuses is out of the list, on the next visit too", async () => {
  card.refuse = (source: string) => source.includes("/*B*/");
  const shaders = await open("A");
  shaders.choose("B");
  await play(shaders, 1000);
  assert.deepEqual([...shaders.presets()], ["A", "C"]);
  assert.ok([...storage.values()].some((kept) => String(kept).includes('"B"')));
});

test("going back to the shader on screen calls off the one still compiling", async () => {
  const shaders = await open("A");
  card.slow = (source: string) => source.includes("/*B*/");
  shaders.choose("B");
  await play(shaders, 500);
  shaders.choose("A");
  await play(shaders, 500);
  card.slow = () => false;
  assert.deepEqual(await play(shaders, 5000), ["A"]);
  assert.equal(shaders.chosen(), "A");
});

test("favourites come back to Auto with the source that has them", async () => {
  files(["A", "B", "C"].map((id) => [entry(id), program(id)] as [ReturnType<typeof entry>, object])
    .concat(["M1", "M2", "M3"].map((id) => [entry(id, { source: "mv", group: "mv" }), program(id)])));
  const shaders = await open(undefined, { autoFilter: ["A", "B", "M1"] });
  assert.deepEqual(new Set(await play(shaders, 300_000, 500)), new Set(["A", "B", "M1"]));
  shaders.choosePool!("mv");
  assert.deepEqual(new Set((await play(shaders, 400_000, 500)).slice(1)), new Set(["M1", "M2", "M3"]), "one favourite there: the whole source");
  shaders.choosePool!("all");
  assert.deepEqual(new Set((await play(shaders, 400_000, 500)).slice(1)), new Set(["A", "B", "M1"]));
});

test("a shader of another source takes the list to every source", async () => {
  files([[entry("A"), program("A")], [entry("M1", { source: "mv", group: "mv" }), program("M1")]]);
  const shaders = await open("A");
  shaders.choosePool!("mv");
  await play(shaders, 3000);
  shaders.choose("A");
  await play(shaders, 3000);
  assert.deepEqual([shaders.pool!(), shaders.current(), shaders.chosen()], ["all", "A", "A"]);
});

test("an effect comes in over another visualization when the first will not come or compile", async () => {
  const effect = () => [entry("fx", { kind: "fx", group: "volts-fx", audio: false }), program("fx", { passes: [{ draw: 0, inputs: [], primary: true }, ...program("fx").passes] })] as [ReturnType<typeof entry>, object];
  for (const trouble of ["refused", "missing"]) {
    failedPresets("shaders").clear();
    files([effect(), ...["A", "B", "C"].map((id) => [entry(id), program(id)] as [ReturnType<typeof entry>, object])]);
    card.refuse = (source: string) => trouble === "refused" && /\/\*[AB]\*\//.test(source);
    if (trouble === "missing") for (const id of ["A", "B"]) network.files.delete(`/s/${id}.json`);
    for (let round = 0; round < 6; round += 1) {
      const shaders = await open("fx");
      await play(shaders, 3000);
      assert.deepEqual([shaders.current(), shaders.chosen()], ["fx", "fx"], trouble);
      shaders.destroy();
    }
    assert.ok(!failedPresets("shaders").has("fx"));
  }
});

test("a film stops with the shader that shows it, and when the visualizer is closed", async () => {
  files([[entry("A"), program("A")], [entry("film"), program("film", picture("film.mp4", true))]]);
  const shaders = await open("film");
  assert.deepEqual(videos.map((video) => video.paused), [false]);
  shaders.choose("A");
  await play(shaders, 4000);
  assert.deepEqual(videos.map((video) => video.paused), [true]);
  shaders.choose("film");
  await play(shaders, 4000);
  shaders.destroy();
  assert.deepEqual(videos.map((video) => video.paused), [true, true]);
});

test("without the graphics card nothing is dealt or blamed, and the engine is told", async () => {
  const shaders = await open();
  (shaders.canvas as any).gl.state.lost = true;
  await play(shaders, 60_000, 200);
  assert.ok(shaders.lost!());
  assert.deepEqual([failedPresets("shaders").size, shaders.presets().length], [0, 3]);
  shaders.destroy();
});

test("a faster screen does not play the shaders faster", async () => {
  files([[entry("A"), program("A")]]);
  for (const rate of [60, 75, 100, 144]) {
    const shaders = await open("A");
    await play(shaders, 500, 1000 / rate);
    const { state } = (shaders.canvas as unknown as FakeCanvas).gl!;
    const before = state.draws;
    let shown = 0;
    for (let frame = 0; frame < 2 * rate; frame += 1) {
      await clock.step(1000 / rate);
      if (shaders.render(clock.now) !== false) shown += 1;
    }
    assert.ok(Math.abs(shown / 2 - 60) <= 2, `${rate} Hz: ${shown / 2}`);
    assert.equal((state.draws - before) % shown, 0, "and draws nothing in between");
    shaders.destroy();
  }
});

test("a picture made here in place of one of Shadertoy's is a small one: it is worked out while the page waits", async () => {
  const names = ["Shadertoy Blue Noise 1024x1024.png", "Shadertoy Rusty Metal 512x512.jpg", "Shadertoy Stars.jpg", "Shadertoy RGBA Noise 256x256.png"];
  files([[entry("A"), program("A")], ...names.map((file, at): [ReturnType<typeof entry>, object] => [entry(`N${at}`), program(`N${at}`, picture(file))])]);
  const shaders = await open("A");
  const { gl } = shaders.canvas as unknown as FakeCanvas;
  const sizes: number[] = [];
  gl!.texImage2D = (...upload: unknown[]) => { if (upload.at(-1) instanceof Uint8Array) sizes.push((upload.at(-1) as Uint8Array).length / 4); };
  for (const [at] of names.entries()) {
    shaders.choose(`N${at}`);
    await play(shaders, 4000);
    assert.equal(shaders.current(), `N${at}`);
  }
  assert.ok(sizes.length >= names.length && Math.max(...sizes) <= 256 * 256, `${sizes} pixels`);
  shaders.destroy();
});
