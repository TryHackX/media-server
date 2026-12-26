import assert from "node:assert/strict";
import { readdirSync } from "node:fs";
import test from "node:test";

import "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import { EXTRA_VISUALIZATIONS } from "../../../scripts/voltviz-extra.mjs";
import type { VisualizerPlugin } from "./types";

// A build with everything in it: the plug-ins for packs are there only with their packs.
stub("virtual:avs-presets", { default: { index: "/avs.json", packs: [] }, resources: "", images: [] });
stub("virtual:shader-visualizers", { default: { index: "/shaders.json", count: 1, sources: ["volts"] } });
const { canonicalVisualizerId, INTERNAL_ORDER } = await import("./internal-plugin.ts");
const { defaultVisualizerOrder, orderedVisualizerPlugins } = await import("./registry.ts");
const { classicVisualizers } = await import("./classic.ts");
const { voltvizCatalog } = await import("./voltviz/catalog.ts");
const own: VisualizerPlugin[] = (await Promise.all([
  import("./spectrum.ts"), import("./radial.ts"), import("./fields.ts"), import("./classic.ts"), import("./psychedelic.ts"), import("./showcase.ts")
])).flatMap((module) => Object.values(module).filter(Array.isArray).flat() as VisualizerPlugin[]);

test("every registered visualizer is reachable through the default order", () => {
  assert.equal(new Set(defaultVisualizerOrder).size, defaultVisualizerOrder.length, "default order has duplicates");
  assert.deepEqual(orderedVisualizerPlugins().map((plugin) => plugin.id), defaultVisualizerOrder);
  for (const plugin of orderedVisualizerPlugins()) assert.ok(plugin.label && plugin.external, plugin.id);
});

test("the owner's order and choice are kept, whatever is missing from them goes last", () => {
  assert.deepEqual(orderedVisualizerPlugins(["avs", "unknown", "milkdrop"]).map((plugin) => plugin.id).slice(0, 2), ["avs", "milkdrop"]);
  assert.deepEqual(orderedVisualizerPlugins(["avs", "poweramp"], ["snow-spectrum", "avs"]).map((plugin) => plugin.id), ["avs", "internal"]);
});

test("Internal holds every one of the player's own visualizations, once, the curated four first", () => {
  assert.equal(new Set(INTERNAL_ORDER).size, INTERNAL_ORDER.length, "Internal lists one twice");
  assert.deepEqual([...INTERNAL_ORDER].sort(), own.map((plugin) => plugin.id).sort());
  assert.deepEqual(INTERNAL_ORDER.slice(0, 4), ["snow-spectrum", "poweramp", "solar-flare", "flow-field"]);
  assert.equal(defaultVisualizerOrder[0], "internal");
});

test("a setting that still names one of them means Internal; anything else is left alone", () => {
  for (const id of INTERNAL_ORDER) assert.equal(canonicalVisualizerId(id), "internal");
  for (const id of ["internal", "milkdrop", "avs", "voltviz", "unknown"]) assert.equal(canonicalVisualizerId(id), id);
});

test("the classic visualizers read the music as they were tuned to", () => {
  const fft = Object.fromEntries(classicVisualizers.map((plugin) => [plugin.id, plugin.fftSize]));
  assert.deepEqual([fft["poweramp"], fft["solar-flare"], fft["flow-field"]], [16_384, 16_384, 2048]);
});

test("VoltViz offers every vendored voltviz visualization, each one once", () => {
  const modules = voltvizCatalog.map((entry) => /impl\/([A-Za-z0-9]+)"/.exec(String(entry.load))?.[1]);
  const vendored = readdirSync(new URL("./voltviz/visualizers/impl/", import.meta.url))
    .filter((name) => name.endsWith(".ts"))
    .map((name) => name.slice(0, -3));
  assert.equal(new Set(voltvizCatalog.map((entry) => entry.id)).size, voltvizCatalog.length, "VoltViz ids collide");
  // Your Logo is offered by the adapter instead, once per logo in vendor/voltviz-logos.
  assert.deepEqual([...new Set([...modules, "YourLogo"])].sort(), [...vendored].sort());
  assert.ok(!modules.includes("YourLogo"));
  // Not MIT or of unknown origin, or the player has its own MilkDrop: never vendored.
  for (const left of [...Object.keys(EXTRA_VISUALIZATIONS), "MilkDrop", "MilkDropWarp"]) assert.ok(!vendored.includes(left), left);
});
