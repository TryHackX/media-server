import assert from "node:assert/strict";
import test from "node:test";

import { filmAction } from "./film-keys.ts";

test("a film answers its keys, and leaves the rest to what they were pressed on", () => {
  assert.deepEqual([" ", "k", "K", "f", "M", "n"].map((key) => filmAction(key, "film")), ["toggle", "toggle", "toggle", "fullscreen", "mute", "next"]);
  assert.deepEqual(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].map((key) => filmAction(key, "button")), ["back", "forward", "louder", "quieter"]);
  // A button is pressed by the space bar and a list walked by the arrows: once is enough.
  assert.equal(filmAction(" ", "button"), null);
  assert.equal(filmAction("ArrowRight", "slider"), null);
  assert.equal(filmAction(" ", "slider"), "toggle");
  for (const key of [" ", "f", "ArrowDown"]) assert.equal(filmAction(key, "field"), null);
  assert.deepEqual([" ", "ArrowUp", "ArrowRight", "m"].map((key) => filmAction(key, "native player")), [null, null, "forward", "mute"]);
  assert.equal(filmAction("Enter", "film"), null);
  assert.equal(filmAction("Tab", "film"), null);
});
