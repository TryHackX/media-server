import assert from "node:assert/strict";
import { test } from "node:test";

import { askForCalm, fakeAnalyser, play } from "../../../scripts/test-fakes.mjs";

const { createRetro } = await import("./retro/index.ts");

test("in the calm mode Auto leaves out what flashes by nature, also when it is switched on over one of those", async () => {
  const flashes = (id: string): boolean => id.startsWith("avm-") || id === "vsg-bars";
  const retro = await createRetro(fakeAnalyser() as never, { resume: "avm-solid" });
  retro.resize(320, 200);
  await play(retro, 500);
  assert.equal(retro.current(), "avm-solid");
  askForCalm(true);
  await play(retro, 1500);
  assert.ok(!flashes(retro.current()), "it goes at once");
  const seen = new Set<string>();
  for (let press = 0; press < retro.presets().length; press += 1) {
    retro.next();
    for (const id of await play(retro, 60, 20)) seen.add(id);
  }
  assert.ok(seen.size > 20, `${seen.size} presets`);
  assert.deepEqual([...seen].filter(flashes), []);
  assert.ok(retro.presets().some(flashes), "who wants them finds them in the list");
});
