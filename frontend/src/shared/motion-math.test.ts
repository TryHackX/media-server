import assert from "node:assert/strict";
import test from "node:test";

import { flipInvert, flipTransform, sheetOffset, sheetShouldClose } from "./motion-math.ts";

test("FLIP inverts a move", () => {
  const delta = flipInvert({ left: 10, top: 200, width: 64, height: 64 }, { left: 110, top: 20, width: 64, height: 64 });
  assert.deepEqual(delta, { x: -100, y: 180, scaleX: 1, scaleY: 1 });
  assert.equal(flipTransform(delta!), "translate(-100px, 180px)");
});

test("FLIP inverts a change of size from the top left corner", () => {
  // A 56 px cover in the mini-player that became a 280 px cover in the open player.
  const delta = flipInvert({ left: 12, top: 780, width: 56, height: 56 }, { left: 55, top: 120, width: 280, height: 280 });
  assert.deepEqual(delta, { x: -43, y: 660, scaleX: 0.2, scaleY: 0.2 });
  assert.equal(flipTransform(delta!), "translate(-43px, 660px) scale(0.2, 0.2)");
});

test("FLIP has nothing to do for an element that stayed put, or that is not on screen", () => {
  const box = { left: 10, top: 10, width: 100, height: 40 };
  assert.equal(flipInvert(box, { ...box }), null);
  assert.equal(flipInvert(box, { ...box, left: 10.3 }), null);
  assert.equal(flipInvert(box, { ...box, width: 0 }), null);
  assert.equal(flipInvert({ ...box, height: 0 }, box), null);
});

test("a dragged sheet follows the finger down and resists it up", () => {
  assert.equal(sheetOffset(0), 0);
  assert.equal(sheetOffset(180), 180);
  assert.equal(sheetOffset(-50), -10);
  assert.equal(sheetOffset(-500), -24);
  assert.equal(sheetOffset(Number.NaN), 0);
});

test("a sheet closes when dragged a third of the way, or flicked down", () => {
  assert.equal(sheetShouldClose(250, 600, 0), true);
  assert.equal(sheetShouldClose(150, 600, 0), false);
  assert.equal(sheetShouldClose(60, 600, 0.9), true);
  // A tap that moved a few pixels quickly is not a flick.
  assert.equal(sheetShouldClose(10, 600, 2), false);
  // Upwards never closes it.
  assert.equal(sheetShouldClose(-200, 600, 2), false);
  assert.equal(sheetShouldClose(100, 0, 1), false);
});

