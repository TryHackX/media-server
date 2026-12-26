import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { card, clock, FakeCanvas, fakeAnalyser, FakeNode, forget, storage } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { PresetState } from "./engine";
import type { ExternalOptions, VisualizerPlugin } from "./types";

const starred: string[] = [];
stub(new URL("../api.ts", import.meta.url), {
  getVisualizerFavorites: async () => ({ stored: false, favorites: {} }),
  saveVisualizerFavorites: async () => []
});
stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });
const { AUTO, NothingToPlay, PresetChoice } = await import("./choice.ts");
const { VisualizerEngine } = await import("./engine.ts");
const { failedPresets } = await import("./failed-presets.ts");
const { favoritePresets, onFavoritesChange } = await import("./favorites.ts");
onFavoritesChange(() => { starred.push(...favoritePresets("fake")); });

let round = 0;
beforeEach(() => { forget(); starred.length = 0; round += 1; });

interface Fake {
  plugin: VisualizerPlugin;
  mounts: ExternalOptions[];
  playing(): { choice: InstanceType<typeof PresetChoice>; canvas: FakeNode } | null;
  /** The next mounts fail with these, one each. */
  refusals: unknown[];
  /** Taken away whenever one of these is drawn. */
  deadly: Set<string>;
  lost: boolean;
}

/** A visualizer that shows what its choice asks for `load` ms later. */
function fake(id: string, presets: string[], { load = 0, packs, badDestroy = false }: { load?: number; packs?: Record<string, string[]>; badDestroy?: boolean } = {}): Fake {
  const made: Fake = { mounts: [], refusals: [], deadly: new Set(), lost: false, playing: () => playing, plugin: null as never };
  let playing: ReturnType<Fake["playing"]> = null;
  let pack = packs ? Object.keys(packs)[0]! : "";
  const list = (): string[] => packs?.[pack] ?? presets;
  made.plugin = {
    id,
    label: id,
    render: () => undefined,
    external: async (_analyser, options = {}) => {
      made.mounts.push(options);
      if (made.refusals.length) throw made.refusals.shift();
      let listener: (() => void) | null = null;
      let due: { id: string; at: number } | null = null;
      made.lost = false;
      const choice = new PresetChoice({
        visualizer: id, key: `media-visualizer-preset:${id}`, options, seconds: 30, members: list, lost: () => made.lost, changed: () => listener?.()
      });
      const canvas = new FakeNode("canvas");
      playing = { choice, canvas };
      return {
        canvas: canvas as never,
        presets: () => choice.list(),
        chosen: () => choice.chosen,
        current: () => choice.current,
        choose(wanted) {
          const home = Object.entries(packs ?? {}).find(([, members]) => members.includes(wanted));
          if (home) pack = home[0];
          choice.choose(wanted);
        },
        next: () => choice.next(),
        pools: () => Object.keys(packs ?? {}).map((name) => ({ id: name, label: name })),
        pool: () => pack,
        choosePool(name) { pack = name; choice.relist(); },
        setListener(next) { listener = next; },
        setAutoFilter: (ids) => choice.setFavorites(ids),
        lost: () => made.lost,
        announce: () => undefined,
        resize: () => undefined,
        render(time) {
          const next = choice.due(time);
          if (next !== null) due = { id: next, at: time + load };
          if (due && !choice.wants(due.id)) due = null;
          if (due && time >= due.at) { choice.shown(due.id); due = null; }
          if (made.deadly.has(choice.current)) made.lost = true;
        },
        destroy() {
          choice.dispose();
          canvas.remove();
          playing = null;
          if (badDestroy) throw new TypeError("Cannot read properties of null (reading 'loseContext')");
        }
      };
    }
  };
  return made;
}

function panel(...fakes: Fake[]) {
  const box = new FakeNode();
  Object.assign(box, { clientWidth: 800, clientHeight: 400 });
  const canvas = new FakeCanvas();
  box.append(canvas);
  storage.set("media-visualizer-mode", fakes[0]!.plugin.id);
  const engine = new VisualizerEngine(canvas as never, fakeAnalyser() as never, fakes.map((each) => each.plugin));
  let state: PresetState | null = null;
  engine.onPresets((next) => { state = next; });
  engine.start();
  return { engine, box, canvas, state: () => state! };
}

const names = (count: number, prefix = "P"): string[] => Array.from({ length: count }, (_, index) => `${prefix}${index}`);

test("a visualizer that cannot be closed does not stand in the way of the next one", async () => {
  const first = fake(`stuck-${round}`, names(4), { badDestroy: true });
  const second = fake(`next-${round}`, names(4, "N"));
  const { engine, box, state } = panel(first, second);
  await clock.pass(500);
  engine.select(second.plugin.id);
  await clock.pass(500);
  assert.equal(state().pluginId, second.plugin.id);
  assert.match(state().current, /^N/);
  assert.equal(box.children.length, 2, "only the new picture beside the engine's own canvas");
});

test("after a lost graphics card the picture comes back by itself, on the preset it showed", async () => {
  for (const pinned of [AUTO, "P3"]) {
    const visualizer = fake(`lost-${round}-${pinned}`, names(20));
    const { engine, state } = panel(visualizer);
    await clock.pass(300);
    engine.choosePreset(pinned);
    await clock.pass(300);
    const before = state().current;
    visualizer.lost = true;
    await clock.pass(500);
    assert.deepEqual([state().loading, state().problem], [true, null]);
    await clock.pass(1500);
    assert.deepEqual([state().current, state().chosen, state().skipped, state().presets.length], [before, pinned, 0, 20]);
    assert.equal(visualizer.mounts.length, 2);
  }
});

test("a graphics card that keeps going away is tried three times, then the listener is asked", async () => {
  const visualizer = fake(`gone-${round}`, names(20));
  for (const id of names(20)) visualizer.deadly.add(id);
  const { engine, state } = panel(visualizer);
  await clock.pass(50_000);
  assert.equal(state().problem, "lost");
  assert.equal(visualizer.mounts.length, 4);
  assert.equal(state().skipped, 0, "no preset pays for it");
  visualizer.deadly.clear();
  engine.retry();
  await clock.pass(500);
  assert.equal(state().problem, null);
  assert.ok(state().current);
});

test("a pinned preset that takes the graphics card away every time is left out", async () => {
  const visualizer = fake(`deadly-${round}`, names(20));
  const { engine, state } = panel(visualizer);
  await clock.pass(300);
  visualizer.deadly.add("P7");
  engine.choosePreset("P7");
  await clock.pass(40_000);
  assert.deepEqual([state().problem, state().skipped, state().presets.includes("P7"), state().chosen], [null, 1, false, AUTO]);
  assert.ok(state().current);
});

test("a visualizer that could not be fetched says so and starts on the button, or when the panel is opened again", async () => {
  const visualizer = fake(`offline-${round}`, names(5));
  visualizer.refusals = Array.from({ length: 3 }, () => new TypeError("Failed to fetch dynamically imported module"));
  const { engine, state } = panel(visualizer);
  await clock.pass(5000);
  assert.deepEqual([state().problem, state().loading, visualizer.mounts.length], ["load", false, 1]);
  engine.retry();
  await clock.pass(100);
  assert.equal(state().problem, "reload", "the second time in a row a new version of the site is likelier");
  engine.stop();
  engine.start();
  await clock.pass(100);
  assert.equal(visualizer.mounts.length, 3);
  engine.stop();
  engine.start();
  await clock.pass(100);
  assert.deepEqual([state().problem, state().presets.length], [null, 5]);
});

test("a browser without WebGL 2 is told so, and is not asked over and over", async () => {
  const visualizer = fake(`old-${round}`, names(5));
  visualizer.refusals = [new Error("WebGL 2 is not available")];
  card.contexts = ["2d"];
  const { engine, state } = panel(visualizer);
  await clock.pass(100);
  assert.equal(state().problem, "unsupported");
  engine.stop();
  engine.start();
  await clock.pass(100);
  assert.equal(visualizer.mounts.length, 1);
});

test("a list left empty by failures is filled again with one button", async () => {
  const id = `empty-${round}`;
  const visualizer = fake(id, names(3));
  const { engine, state } = panel(visualizer);
  await clock.pass(100);
  for (const preset of names(3)) visualizer.playing()!.choice.fail(preset);
  await clock.pass(100);
  assert.deepEqual([state().problem, state().skipped, state().presets.length], ["empty", 3, 0]);
  engine.restoreSkipped();
  await clock.pass(100);
  assert.deepEqual([state().problem, state().skipped, state().presets.length], [null, 0, 3]);
  visualizer.refusals = [new NothingToPlay("nothing")];
  engine.retry();
  await clock.pass(100);
  assert.equal(state().problem, "empty");
});

test("‹ and › go back and forth across packs, to the very presets that were shown", async () => {
  const visualizer = fake(`packs-${round}`, [], { packs: { A: names(30, "A"), B: names(30, "B") } });
  const { engine, state } = panel(visualizer);
  await clock.pass(100);
  engine.choosePreset("A3");
  await clock.pass(100);
  engine.choosePreset("A7");
  await clock.pass(100);
  engine.select(visualizer.plugin.id, "B9");
  await clock.pass(100);
  assert.deepEqual([state().pool, state().current], ["B", "B9"]);
  const went: string[] = [];
  const go = async (step: () => void): Promise<void> => {
    step();
    await clock.pass(100);
    went.push(`${state().pool}:${state().current}:${state().chosen}`);
  };
  await go(() => engine.previousPreset());
  await go(() => engine.previousPreset());
  await go(() => engine.stepPresetForward());
  await go(() => engine.stepPresetForward());
  assert.deepEqual(went, ["A:A7:A7", "A:A3:A3", "A:A7:A7", "B:B9:B9"]);
  assert.equal(visualizer.mounts.length, 1, "without starting the visualizer again");
});

test("‹ passes over a preset that has failed since", async () => {
  const visualizer = fake(`past-${round}`, names(10));
  const { engine, state } = panel(visualizer);
  await clock.pass(100);
  for (const id of ["P1", "P2", "P3"]) {
    engine.choosePreset(id);
    await clock.pass(100);
  }
  visualizer.playing()!.choice.fail("P2");
  engine.previousPreset();
  await clock.pass(100);
  assert.equal(state().current, "P1");
});

test("› after ‹ in Auto turns Auto on again, but not once the listener has picked a preset", async () => {
  const visualizer = fake(`auto-${round}`, names(20));
  const { engine, state } = panel(visualizer);
  await clock.pass(100);
  engine.stepPresetForward();
  await clock.pass(100);
  engine.previousPreset();
  await clock.pass(100);
  engine.stepPresetForward();
  engine.stepPresetForward();
  await clock.pass(100);
  assert.equal(state().chosen, AUTO);
  engine.previousPreset();
  await clock.pass(100);
  engine.choosePreset("P5");
  await clock.pass(100);
  engine.stepPresetForward();
  await clock.pass(100);
  assert.deepEqual([state().chosen, state().current], ["P6", "P6"]);
});

test("the lock and the star take the preset on screen, not the one on its way", async () => {
  const visualizer = fake("fake", names(20), { load: 400 });
  const { engine, state } = panel(visualizer);
  await clock.pass(1000);
  const playing = state().current;
  engine.stepPresetForward();
  await clock.pass(100);
  engine.toggleFavoritePreset();
  engine.keepCurrentPreset();
  await clock.pass(3000);
  assert.deepEqual([state().current, state().chosen], [playing, playing]);
  assert.deepEqual(starred, [playing]);
  failedPresets("fake").clear();
});
