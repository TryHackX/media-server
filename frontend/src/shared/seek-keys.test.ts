import assert from "node:assert/strict";
import test from "node:test";

import { seekByKey } from "./seek-keys.ts";

test("arrows and pages move by seconds, Home and End to the ends, and never past them", () => {
  const press = (key: string, position = 100): number | null => seekByKey(key, position, 240, 5, 30);
  assert.deepEqual(["ArrowRight", "ArrowUp", "ArrowLeft", "ArrowDown"].map((key) => press(key)), [105, 105, 95, 95]);
  assert.deepEqual(["PageUp", "PageDown", "Home", "End"].map((key) => press(key)), [130, 70, 0, 240]);
  assert.equal(press("ArrowRight", 238), 240);
  assert.equal(press("PageDown", 12), 0);
  assert.equal(press("a"), null);
});
