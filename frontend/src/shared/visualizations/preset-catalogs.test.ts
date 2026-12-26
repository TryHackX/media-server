import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { clock, forget, network } from "../../../scripts/test-fakes.mjs";
import { failedPresets } from "./failed-presets.ts";
import { PresetSearch } from "./preset-catalogs.ts";
import type { VisualizerPlugin } from "./types.ts";

let round = 0;
beforeEach(() => { forget(); round += 1; });

/** A visualizer whose catalog is two files; it lists what came of them. */
const plugin = (id: string): VisualizerPlugin => ({
  id, label: id, render: () => undefined, external: async () => { throw new Error("not in this test"); },
  catalog: async (fetchJson) => {
    const files = await Promise.allSettled([`/${id}-1.json`, `/${id}-2.json`].map(fetchJson));
    return [{ label: "", presets: files.flatMap((file) => (file.status === "fulfilled" ? file.value as string[] : [])).map((name) => ({ id: name, label: name })) }];
  }
});

/** What a search for `query` finds in the other visualizers, once everything asked for has come. */
async function find(search: PresetSearch, query: string, plugins: VisualizerPlugin[]): Promise<string[]> {
  search.rows(query, plugins, "");
  await clock.pass(200);
  return search.rows(query, plugins, "")!.rows.flatMap((row) => (row.kind === "option" ? [row.label] : []));
}

test("a catalog that came in part lists what came, and is asked for again by the next search", async () => {
  const milkdrop = plugin(`milkdrop-${round}`);
  network.files.set(`/${milkdrop.id}-1.json`, ["sun one"]);
  const search = new PresetSearch(() => undefined);
  assert.deepEqual(await find(search, "sun", [milkdrop]), ["sun one"]);
  network.files.set(`/${milkdrop.id}-2.json`, ["sun two"]);
  assert.deepEqual(await find(search, "sun", [milkdrop]), ["sun one"], "not while the list is open");
  search.end();
  assert.deepEqual(await find(search, "sun", [milkdrop]), ["sun one", "sun two"]);
  const { length } = network.asked;
  search.end();
  await find(search, "sun", [milkdrop]);
  assert.equal(network.asked.length, length, "a whole catalog is kept");
});

test("presets that failed here are not found until they are brought back", async () => {
  const avs = plugin(`avs-${round}`);
  network.files.set(`/${avs.id}-1.json`, ["sun one", "sun two"]);
  network.files.set(`/${avs.id}-2.json`, []);
  const search = new PresetSearch(() => undefined);
  failedPresets(avs.id).add("sun one");
  assert.deepEqual(await find(search, "sun", [avs]), ["sun two"]);
  failedPresets(avs.id).clear();
  assert.deepEqual(await find(search, "sun", [avs]), ["sun one", "sun two"]);
});
