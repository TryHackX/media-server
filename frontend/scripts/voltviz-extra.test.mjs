import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import test from "node:test";

import { EXTRA_VISUALIZATIONS, voltvizExtra } from "./voltviz-extra.mjs";

const IMPL = "/site/voltviz/visualizers/impl";

function plugin(directory) {
  const made = voltvizExtra({ directory, impl: IMPL });
  made.configResolved({ root: "/site", logger: { info() {} } });
  return made;
}

/** What the list module offers: id, name, the file each entry loads, and whether it moves by the frame. */
function offered(made) {
  const code = made.load("\0virtual:voltviz-extra");
  return [...code.matchAll(/\{ id: ("[^"]*"), name: ("[^"]*"), load: \(\) => import\(("[^"]*")\)(, perFrame: true)? \}/g)]
    .map(([, ...parts]) => [...parts.slice(0, 3).map((text) => JSON.parse(text)), parts[3] !== undefined]);
}

test("the owner's files are offered under the ids favourites and remembered choices know, and nothing else is", () => {
  const folder = mkdtempSync(join(tmpdir(), "voltviz-extra-"));
  try {
    for (const file of ["MossBall.ts", "Flame.ts", "AuroraWaves.ts", "GlowSphere.ts", "ParticlesStream.ts", "InsideQuantum.ts", "Other.ts"]) {
      writeFileSync(join(folder, file), "export default () => ({});");
    }
    const list = offered(plugin(folder));
    assert.deepEqual(new Map(list.map(([id, name]) => [id, name])), new Map([
      ["mossball", "Moss Ball (ledhieu)"], ["flame", "Flame (kuvkar)"], ["aurorawaves", "Aurora Waves"],
      ["glowsphere", "Glow Sphere"], ["particlesstream", "Particles Stream"], ["insidequantum", "Inside Quantum"]
    ]));
    assert.ok(list.every(([, , file]) => file.startsWith(folder.replaceAll("\\", "/"))));
    assert.deepEqual(list.filter(([, , , perFrame]) => perFrame).map(([id]) => id).sort(), ["aurorawaves", "insidequantum", "particlesstream"]);
    rmSync(join(folder, "GlowSphere.ts"));
    assert.ok(!offered(plugin(folder)).some(([id]) => id === "glowsphere"));
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
  assert.equal(plugin(folder).load("\0virtual:voltviz-extra"), "export default [];");
});

test("the owner's files import from the vendored voltviz, other files as they always did", async () => {
  const folder = mkdtempSync(join(tmpdir(), "voltviz-extra-"));
  try {
    const made = plugin(folder);
    const asked = [];
    const context = { resolve: async (source, importer) => void asked.push([source, dirname(importer).replaceAll("\\", "/")]) };
    await made.resolveId.call(context, "../lib/three", join(folder, "AuroraWaves.ts"));
    await made.resolveId.call(context, "../lib/three", "/site/voltviz/visualizers/impl/HexGlobe.ts");
    await made.resolveId.call(context, "three", join(folder, "AuroraWaves.ts"));
    assert.deepEqual(asked, [["../lib/three", IMPL]]);
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
});

test("no visualization is both in the repository and among the owner's", () => {
  const catalog = readFileSync(new URL("../src/shared/visualizations/voltviz/catalog.ts", import.meta.url), "utf8");
  const ids = new Set([...catalog.matchAll(/\bid:\s*"([a-z0-9]+)"/g)].map((match) => match[1]));
  assert.ok(ids.size > 40);
  for (const { id } of Object.values(EXTRA_VISUALIZATIONS)) assert.ok(!ids.has(id), id);
});
