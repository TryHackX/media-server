import assert from "node:assert/strict";
import { test } from "node:test";

import { middleOf, rotation } from "./voltviz/visualizers/lib/rotation.ts";

test("a turn is what voltviz worked out for every point, and a path's depth that of its middle", () => {
  const [rotX, rotY] = [0.83, -2.1];
  const turn = rotation(rotX, rotY);
  const path = Array.from({ length: 200 }, (_, index) => [Math.cos(index), Math.sin(index * 1.7), index / 200]);
  let depth = 0;
  for (const [x, y, z] of path as [number, number, number][]) {
    const deep = y * Math.sin(rotX) + z * Math.cos(rotX);
    const expected = [x * Math.cos(rotY) + deep * Math.sin(rotY), y * Math.cos(rotX) - z * Math.sin(rotX), -x * Math.sin(rotY) + deep * Math.cos(rotY)];
    turn(x, y, z).forEach((value, axis) => assert.ok(Math.abs(value - expected[axis]!) < 1e-12));
    depth += expected[2]! / path.length;
  }
  const [x, y, z] = middleOf(path) as [number, number, number];
  assert.ok(Math.abs(turn(x, y, z)[2] - depth) < 1e-12);
  assert.equal(middleOf(path), middleOf(path));
});
