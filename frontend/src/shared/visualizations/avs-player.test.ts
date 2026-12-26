import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { canvases, card, clock, fakeAnalyser, FakeCanvas, forget, loseCard, network, play, setOnline, storage } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalOptions, ExternalVisualizer } from "./types";

const said: string[] = [];
stub(new URL("../toast.ts", import.meta.url), { showToast: (text: string) => { said.push(text); } });
const pack = (id: string, count: number) => ({ id, name: id, count, categories: [] });
stub("virtual:avs-presets", { default: { index: "/avs/index.json", packs: [pack("P", 30), pack("Q", 30)] }, resources: "/avs/r/", images: [] });
const { failedPresets, heavyPresets } = await import("./failed-presets.ts");
const { createAvs } = await import("./avs/index.ts");
const POOL = "media-visualizer-pack:avs";
const PRESET = "media-visualizer-preset:avs";
const names = Array.from({ length: 30 }, (_, index) => `n${index}`);
const id = (name: string, from = "P"): string => `${name} — ${from}`;

const scope = (more: object = {}) => ({
  clearFrame: true,
  components: [{ type: "SuperScope", source: "WAVEFORM", code: { init: "n=32", perPoint: "x=i*2-1;y=v" }, colors: ["#ffffff"] }],
  ...more
});

/** Two packs of thirty presets, each in a chunk of its own; `odd` replaces what a preset holds. */
function packs(odd: Record<string, object> = {}): void {
  network.files.clear();
  const list = (from: string) => ({ chunks: names.map((name) => `${from}-${name}.json`), groups: [{ category: "", group: "", folder: "", presets: names.map((name, at) => [name, at]) }] });
  network.files.set("/avs/index.json", { packs: { P: list("P"), Q: list("Q") } });
  for (const from of ["P", "Q"]) for (const name of names) network.files.set(`/avs/${from}-${name}.json`, { [name]: odd[`${from}:${name}`] ?? scope() });
}

beforeEach(() => {
  forget();
  failedPresets("avs").clear();
  packs();
  said.length = 0;
});

async function open(options: ExternalOptions = {}, saved: Record<string, string> = {}, node = fakeAnalyser()): Promise<ExternalVisualizer> {
  for (const [key, value] of Object.entries(saved)) storage.set(key, value);
  const avs = await createAvs(node as never, options);
  avs.resize(640, 360);
  return avs;
}
const canvasOf = (avs: ExternalVisualizer): FakeCanvas => avs.canvas as unknown as FakeCanvas;
const draws = (avs: ExternalVisualizer): number => canvasOf(avs).gl!.state.draws;

test("losing the graphics card takes no preset off the list, whatever is chosen meanwhile", async () => {
  const avs = await open();
  await play(avs, 2000);
  loseCard(canvasOf(avs));
  avs.next();
  avs.choose(id("n5"));
  await play(avs, 60_000, 100);
  assert.ok(avs.lost!());
  assert.deepEqual([failedPresets("avs").size, avs.presets().length], [0, 60]);
  avs.destroy();
});

test("closing AVS while a preset is on its way blames none and forgets no choice", async () => {
  const avs = await open({}, { [PRESET]: id("n1") });
  await play(avs, 500);
  network.delay = () => 300;
  avs.choose(id("n7"));
  await play(avs, 100);
  avs.destroy();
  await clock.pass(5000);
  assert.equal(failedPresets("avs").size, 0);
  assert.equal(storage.get(PRESET), id("n7"));
});

test("on a slow network the picture stays until the next preset is there, and a later choice does not wait", async () => {
  const avs = await open({ preset: id("n1") });
  await play(avs, 500);
  avs.choose(id("n2"));
  await play(avs, 1000);
  network.delay = (url: string) => (url.includes("n9") ? 6000 : 0);
  avs.choose(id("n9"));
  let dark = 0;
  for (let step = 0; step < 100; step += 1) {
    await play(avs, 20);
    if (canvasOf(avs).style.opacity === "0") dark += 20;
  }
  assert.equal(dark, 0, "still fetching");
  avs.choose(id("n1"));
  await play(avs, 600);
  assert.equal(avs.current(), id("n1"));
  await play(avs, 8000);
  assert.equal(avs.current(), id("n1"), "the one that came too late is let go");
  assert.equal(canvasOf(avs).style.opacity, "1");
});

test("without the network the picture does not blink", async () => {
  const avs = await open();
  await play(avs, 1000);
  setOnline(false);
  let blinks = 0;
  let before = "1";
  for (let step = 0; step < 1200; step += 1) {
    await play(avs, 50, 50);
    const now = String(canvasOf(avs).style.opacity ?? "1");
    if (now === "0" && before !== "0") blinks += 1;
    before = now;
  }
  assert.equal(blinks, 0);
  assert.equal(avs.presets().length, 60);
});

test("the lock and a way back hold while the next preset is on its way", async () => {
  const avs = await open({ preset: id("n1") });
  await play(avs, 500);
  avs.choose(id("n2"));
  await play(avs, 100);
  avs.choose(id("n1"));
  await play(avs, 2000);
  assert.deepEqual([avs.current(), avs.chosen()], [id("n1"), id("n1")]);
  assert.equal(canvasOf(avs).style.opacity, "1");

  avs.choose("auto");
  await play(avs, 1000);
  await play(avs, 19_100, 20);
  const playing = avs.current();
  avs.choose(playing);
  await play(avs, 3000);
  assert.deepEqual([avs.current(), avs.chosen()], [playing, playing]);
});

test("a preset chosen without the network is tried again and stays the listener's choice", async () => {
  const avs = await open({ preset: id("n1") });
  avs.choose(id("n1"));
  await play(avs, 500);
  setOnline(false);
  avs.choose(id("n3"));
  await play(avs, 3000, 50);
  assert.equal(avs.chosen(), id("n3"));
  setOnline(true);
  await play(avs, 1000, 50);
  assert.equal(avs.current(), id("n3"));
  setOnline(false);
  avs.choose(id("n4"));
  await play(avs, 40_000, 50);
  assert.deepEqual([avs.chosen(), avs.current(), storage.get(PRESET), said.length], [id("n3"), id("n3"), id("n4"), 1]);
});

test("a preset that cannot be built takes only itself off the list", async () => {
  packs({ "P:n5": scope({ components: [{ type: "NoSuchEffect" }, { type: "Invert" }] }) });
  const avs = await open({ preset: id("n1") });
  await play(avs, 500);
  card.refuse = () => true;
  avs.choose(id("n5"));
  await play(avs, 300);
  card.refuse = () => false;
  await play(avs, 3000);
  const failed = [...names.map((name) => id(name)), ...names.map((name) => id(name, "Q"))].filter((each) => failedPresets("avs").has(each));
  assert.ok(failed.includes(id("n5")) && !failed.includes(id("n1")), String(failed));
  assert.ok(avs.current());
  const before = draws(avs);
  avs.choose(id("n1"));
  await play(avs, 2000);
  assert.equal(avs.current(), id("n1"));
  assert.ok(draws(avs) > before, "it draws again after its picture was taken down");
});

test("a preset of another pack takes the list there", async () => {
  const avs = await open({}, { [POOL]: "pack:P" });
  avs.choose(id("n4"));
  await play(avs, 1000);
  avs.choosePool!("pack:Q");
  await play(avs, 1000);
  assert.ok(avs.current().endsWith("Q"));
  avs.choose(id("n4"));
  await play(avs, 1000);
  assert.deepEqual([avs.pool!(), avs.current(), avs.chosen(), storage.get(POOL)], ["pack:P", id("n4"), id("n4"), "pack:P"]);
});

test("a start without WebGL leaves nothing listening to the music", async () => {
  card.contexts = ["2d"];
  const node = fakeAnalyser();
  for (let attempt = 0; attempt < 3; attempt += 1) await assert.rejects(open({}, {}, node));
  assert.equal(node.connected, 0);
  assert.ok(canvases.length);
});

test("opened without the network AVS waits for it instead of giving up", async () => {
  network.delay = () => 0;
  network.files.set("/avs/P-n6.json", new TypeError("Failed to fetch"));
  const avs = await open({}, { [PRESET]: id("n6") });
  assert.equal(avs.current(), "");
  packs();
  await play(avs, 8000, 50);
  assert.equal(avs.current(), id("n6"));
});

test("a preset that asks for few frames a second is not taken for one too heavy", async () => {
  const { components } = scope();
  packs({ "P:n1": scope({ components: [{ type: "FramerateLimiter", limit: 8 }, ...components] }) });
  const drawnBy = async (name: string): Promise<number> => {
    const avs = await open({ preset: id(name) });
    await play(avs, 15_000, 16);
    const count = draws(avs);
    avs.destroy();
    return count;
  };
  assert.ok(await drawnBy("n1") < await drawnBy("n2") / 4, "the limiter works");
  assert.equal(heavyPresets("avs").has(id("n1")), false);
});
