import assert from "node:assert/strict";
import { test } from "node:test";

import "../../scripts/test-fakes.mjs";
import type { Box, Way } from "./spatial-nav.ts";

const { nearest } = await import("./spatial-nav.ts");

const box = (left: number, top: number, width: number, height: number): Box => ({ left, top, right: left + width, bottom: top + height });
/** A page as a television shows it: two buttons over a grid of five cards, four to a row, and a button under them. */
const page: Record<string, Box> = {
  sort: box(900, 60, 200, 40), play: box(1110, 60, 150, 40),
  a: box(240, 130, 240, 300), b: box(500, 130, 240, 300), c: box(760, 130, 240, 300), d: box(1020, 130, 240, 300),
  e: box(240, 450, 240, 300), more: box(700, 940, 60, 60)
};
const from = (name: string, way: Way): string | undefined => {
  const others = Object.entries(page).filter(([other]) => other !== name);
  return others[nearest(page[name]!, others.map(([, place]) => place), way)]?.[0];
};
/** The names met on the way, arrow after arrow. */
const walk = (start: string, ...ways: Way[]): (string | undefined)[] => {
  let here: string | undefined = start;
  return ways.map((way) => (here = here && from(here, way)));
};

test("arrows walk a row, and end with it", () => {
  assert.deepEqual(walk("a", "right", "right", "right", "right"), ["b", "c", "d", undefined]);
  assert.deepEqual(walk("d", "left", "left", "left"), ["c", "b", "a"]);
});

test("up and down keep the column, and a shorter row is reached from every place above it", () => {
  assert.deepEqual(walk("a", "down", "up"), ["e", "a"]);
  assert.equal(from("d", "down"), "e");
  assert.equal(from("d", "up"), "play");
  assert.equal(from("c", "up"), "sort");
});

test("to the left there is the menu, also from a row below its last entry", () => {
  assert.equal(nearest(page.e!, [box(10, 100, 200, 40), box(10, 160, 200, 40)], "left"), 1);
});

test("under the last row there is what stands lower, however far aside, and then nothing", () => {
  assert.deepEqual(walk("e", "down", "down"), ["more", undefined]);
  assert.equal(from("a", "left"), undefined);
});
