import assert from "node:assert/strict";
import test from "node:test";

import { savedPlace } from "./saved-place.ts";

const film = { id: 7, duration_ms: 100 * 60 * 1000 };

test("a film left in the middle keeps its place, rounded to a millisecond", () => {
  assert.deepEqual(savedPlace(film, 40 * 60 * 1000 + 0.4), { id: 7, position_ms: 2_400_000, progress: 2_400_000.4 / 6_000_000 });
});

test("a glance, the credits and an unknown length leave no place", () => {
  const none = { id: 7, position_ms: undefined, progress: undefined };
  assert.deepEqual(savedPlace(film, 60 * 1000), none);
  assert.deepEqual(savedPlace(film, 97 * 60 * 1000), none);
  assert.deepEqual(savedPlace(film, 0), none);
  assert.deepEqual(savedPlace({ id: 7, duration_ms: null }, 40 * 60 * 1000), none);
});
