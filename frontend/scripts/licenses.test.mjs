import assert from "node:assert/strict";
import { join } from "node:path";
import { test } from "node:test";

import { licenses } from "./licenses.mjs";

test("a build takes along the licence of every borrowed part", () => {
  const plugin = licenses();
  plugin.configResolved({ root: join(import.meta.dirname, "..") });
  const files = new Map();
  plugin.generateBundle.call({ emitFile: ({ fileName, source }) => files.set(fileName, source) });
  for (const name of ["LICENSE-geiss.txt", "LICENSE-vis_avs.txt", "LICENSE-webvsc.txt", "NOTICE-voltviz.txt", "LICENSE-fontawesome-free.txt"]) {
    assert.ok(files.get(`licenses/${name}`)?.length > 200, name);
  }
});
