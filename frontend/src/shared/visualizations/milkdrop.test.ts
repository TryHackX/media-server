import assert from "node:assert/strict";
import test from "node:test";

import "../../../scripts/test-fakes.mjs";
import { builtinPresets, milkdropVisualizers, packLabel } from "./milkdrop.ts";

test("MilkDrop and Geiss are WebGL visualizers the engine mounts", () => {
  assert.deepEqual(milkdropVisualizers.map((plugin) => plugin.id), ["milkdrop", "geiss"]);
  assert.ok(milkdropVisualizers.every((plugin) => typeof plugin.external === "function"));
});

test("butterchurn's presets are listed by name, all of them or only Geiss's", () => {
  const names = ["Zylot - Shiny", "Geiss - Eggs", "Flexi - Geiss tribute", "Geiss - Spiral Artifact"];
  assert.deepEqual(builtinPresets(names, () => true), ["Flexi - Geiss tribute", "Geiss - Eggs", "Geiss - Spiral Artifact", "Zylot - Shiny"]);
  assert.deepEqual(builtinPresets(names, (name) => name.startsWith("Geiss")), ["Geiss - Eggs", "Geiss - Spiral Artifact"]);
});

test("the packs the interface knows get readable names; any other keeps its folder's", () => {
  const t = (text: string): string => `«${text}»`;
  const label = (id: string): string => packLabel({ id, name: id }, t);
  assert.equal(label("cream-of-the-crop"), "«projectM — Cream of the Crop»");
  assert.equal(label("presets-milkdrop-original"), "«Oryginalny MilkDrop 2 (klasyka)»");
  assert.equal(label("projectm-classic"), "«projectM — klasyczne presety»");
  assert.equal(label("presets-projectm-classic"), "«projectM — klasyczne presety»");
  assert.equal(label("en-d"), "projectM — En D");
  assert.equal(label("presets-en-d"), "projectM — En D");
  assert.equal(label("beatdrop"), "BeatDrop");
  assert.equal(label("moje"), "moje");
});
