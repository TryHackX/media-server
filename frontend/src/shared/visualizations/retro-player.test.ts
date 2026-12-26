import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { clock, fakeAnalyser, forget, network, play, setOnline, settled, storage, warnings } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalOptions, ExternalVisualizer } from "./types";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });

/** Scenes of the test's own, handed in where a build hands in the ports of Cthugha. */
const scenes = {
  delay: 0,
  broken: new Set<string>(),
  made: [] as string[],
  closed: [] as string[]
};
const ids = ["one", "two", "three", "four", "five"];
stub("virtual:retro-cthugha", {
  default: {
    presets: ["cthugha", "cthugha98", "c4w", "avm", "trackers", "vsg", "credits"].map((group, at) => ({ id: at < ids.length ? ids[at] : `more-${group}`, name: group, group })),
    async load() {
      if (scenes.delay) await new Promise((resolve) => setTimeout(resolve, scenes.delay));
      if (!network.online) throw new TypeError("Failed to fetch dynamically imported module");
      return {
        createCthughaScene(id: string) {
          scenes.made.push(id);
          return {
            width: 320, height: 200, aspect: 1.6,
            render() { if (scenes.broken.has(id)) throw new TypeError("Cannot read properties of null"); },
            dispose() { scenes.closed.push(id); }
          };
        }
      };
    }
  }
});
const { failedPresets } = await import("./failed-presets.ts");
const { createRetro } = await import("./retro/index.ts");
const PRESET = "media-visualizer-preset:retro";

beforeEach(() => {
  forget();
  failedPresets("retro").clear();
  Object.assign(scenes, { delay: 0, broken: new Set(), made: [], closed: [] });
});

async function open(options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  const retro = await createRetro(fakeAnalyser() as never, options);
  retro.resize(800, 400);
  return retro;
}

test("a scene whose code does not come keeps its place in the list and in the listener's choice", async () => {
  storage.set(PRESET, "three");
  network.online = false;
  const retro = await open();
  await play(retro, 6000, 100);
  assert.deepEqual([retro.presets().length, retro.chosen(), storage.get(PRESET)], [7, "three", "three"]);
  setOnline(true);
  await play(retro, 3000, 100);
  assert.equal(retro.current(), "three");
});

test("a scene that throws is made once, and Auto takes over", async () => {
  const retro = await open({ preset: "one" });
  await play(retro, 3000);
  let told = 0;
  retro.setListener(() => { told += 1; });
  scenes.broken.add("two");
  retro.choose("two");
  await play(retro, 5000);
  assert.equal(scenes.made.filter((id) => id === "two").length, 1);
  assert.deepEqual([retro.presets().includes("two"), retro.chosen(), told > 0], [false, "auto", true]);
  assert.ok(warnings.length < 5, `${warnings.length} warnings`);
});

test("a choice taken back while the scene is on its way leaves the first one playing", async () => {
  const retro = await open({ preset: "one" });
  await play(retro, 3000);
  scenes.delay = 500;
  retro.choose("two");
  await play(retro, 200);
  retro.choose("one");
  assert.deepEqual(await play(retro, 4000), ["one"]);
  assert.deepEqual(scenes.made.filter((id) => id === "one").length, 1, "and it does not start again");
  await clock.pass(1000);
  assert.deepEqual(scenes.closed, scenes.made.filter((id) => id === "two"), "what came too late is closed");
});

test("two presses of › in Auto show two more presets, one after the other", async () => {
  scenes.delay = 500;
  const retro = await open();
  const first = (await play(retro, 3000)).at(-1);
  retro.next();
  await play(retro, 300);
  retro.next();
  const seen = await play(retro, 6000);
  assert.equal(new Set([first, ...seen]).size, 3, `${first} then ${seen}`);
});

test("closing it lets go of the scenes and the sound", async () => {
  const node = fakeAnalyser();
  const retro = await createRetro(node as never, { preset: "one" });
  retro.resize(800, 400);
  await play(retro, 2000);
  retro.choose("two");
  await play(retro, 200);
  retro.destroy();
  await settled();
  assert.deepEqual([...scenes.closed].sort(), ["one", "two"]);
  assert.equal(node.connected, 0);
});
