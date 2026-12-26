import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { forget, setOnline, storage } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";

const said: string[] = [];
stub(new URL("../toast.ts", import.meta.url), { showToast: (text: string) => { said.push(text); } });
const { AUTO, PresetChoice } = await import("./choice.ts");
const { failedPresets } = await import("./failed-presets.ts");

const KEY = "media-visualizer-preset:test";
let visualizers = 0;
let visualizer = "";
beforeEach(() => {
  forget();
  said.length = 0;
  visualizer = `test-${visualizers += 1}`;
});

/** A small generator, so a run is the same every time. */
function dice(seed = 7): () => number {
  let state = seed;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 2 ** 32;
  };
}

/** A visualizer that shows each preset `load` ms after it was asked to, drawing ten frames a second. */
function listener(members: string[], setup: Record<string, unknown> = {}, load = 0) {
  let changes = 0;
  const choice = new PresetChoice({
    visualizer, key: KEY, options: {}, seconds: 30, members: () => members, random: dice(), changed: () => { changes += 1; }, ...setup
  });
  let now = 1000;
  let coming: { id: string; at: number } | null = null;
  const unreachable = new Set<string>();
  const broken = new Set<string>();
  const run = (seconds: number): string[] => {
    const seen: string[] = [];
    for (const until = now + seconds * 1000; now < until; now += 100) {
      const next = choice.due(now);
      if (coming && !choice.wants(coming.id)) coming = null;
      if (next !== null) coming = { id: next, at: now + load };
      if (coming && now >= coming.at) {
        const { id } = coming;
        coming = null;
        if (unreachable.has(id)) choice.miss(id);
        else if (broken.has(id)) choice.fail(id);
        else choice.shown(id);
      }
      if (choice.current && choice.current !== seen.at(-1)) seen.push(choice.current);
    }
    return seen;
  };
  return { choice, run, unreachable, broken, changes: () => changes };
}

test("Auto shows every preset once before any comes back, a new one every 30 seconds", () => {
  const { run } = listener(["a", "b", "c", "d", "e"]);
  const seen = run(300);
  assert.equal(seen.length, 10);
  assert.equal(new Set(seen.slice(0, 5)).size, 5);
  assert.equal(new Set(seen.slice(5)).size, 5);
  assert.notEqual(seen[4], seen[5]);
});

test("a pinned preset stays, is remembered, and is there on the next visit", () => {
  const { choice, run } = listener(["a", "b", "c"]);
  run(5);
  choice.choose("b");
  assert.deepEqual(run(100).at(-1), "b");
  assert.equal(storage.get(KEY), "b");
  assert.equal(listener(["a", "b", "c"]).choice.chosen, "b");
  assert.equal(listener(["a", "c"]).choice.chosen, AUTO, "a list without it plays Auto");
  assert.equal(storage.get(KEY), "b", "and the choice is not forgotten");
});

test("a way back while the next preset is on its way keeps what is on screen", () => {
  const { choice, run } = listener(["a", "b", "c"], {}, 1000);
  choice.choose("a");
  run(3);
  choice.choose("b");
  run(0.3);
  choice.choose("a");
  assert.deepEqual(run(60), ["a"]);
});

test("the lock pressed while Auto brings the next preset keeps the one on screen", () => {
  const { choice, run } = listener(["a", "b", "c"], {}, 1000);
  run(31.5);
  const playing = choice.current;
  assert.ok(!choice.wants(playing), "the next one is on its way");
  choice.choose(playing);
  assert.deepEqual(run(60), [playing]);
});

test("every press of › in Auto brings another preset, also while one is on its way", () => {
  const { choice, run } = listener(["a", "b", "c", "d", "e", "f"], {}, 500);
  run(2);
  const first = choice.current;
  choice.next();
  run(0.3);
  choice.next();
  const seen = run(3);
  assert.equal(new Set([first, ...seen]).size, 3, `${first}, then ${seen}`);
});

test("› from a pinned preset pins the one after it, round the end of the list", () => {
  const { choice, run } = listener(["a", "b", "c"]);
  choice.choose("b");
  run(1);
  choice.next();
  assert.equal(choice.chosen, "c");
  choice.next();
  assert.equal(choice.chosen, "a");
});

test("Auto deals favourites when the list has two of them, and all of it otherwise", () => {
  const packs: Record<string, string[]> = { A: ["a1", "a2", "a3", "a4", "a5"], B: ["b1", "b2", "b3", "b4"] };
  let pack = "A";
  const { choice, run } = listener([], { members: () => packs[pack]!, options: { autoFilter: ["a1", "a2", "a3", "b4"] } });
  assert.deepEqual(new Set(run(300)), new Set(["a1", "a2", "a3"]));
  pack = "B";
  choice.relist();
  assert.deepEqual(new Set(run(300)), new Set(["b1", "b2", "b3", "b4"]));
  pack = "A";
  choice.relist();
  assert.deepEqual(new Set(run(300).slice(1)), new Set(["a1", "a2", "a3"]));
});

test("a preset that fails leaves the list, and the choice made before is not overwritten", () => {
  storage.set(KEY, "b");
  const { choice, run, broken } = listener(["a", "b", "c"]);
  broken.add("b");
  const seen = run(120);
  assert.ok(seen.length > 2 && !seen.includes("b"), String(seen));
  assert.deepEqual(choice.list(), ["a", "c"]);
  assert.equal(storage.get(KEY), "b");
  failedPresets(visualizer).clear();
  assert.equal(listener(["a", "b", "c"]).choice.chosen, "b");
});

test("without the graphics card nothing fails and nothing is dealt", () => {
  let lost = false;
  const { choice, run, broken } = listener(["a", "b", "c", "d"], { lost: () => lost });
  run(5);
  lost = true;
  for (const id of ["a", "b", "c", "d"]) broken.add(id);
  choice.fail(choice.current);
  run(300);
  assert.equal(failedPresets(visualizer).size, 0);
  assert.equal(choice.list().length, 4);
});

test("after a row of failures Auto waits instead of burning through the list", () => {
  const members = Array.from({ length: 40 }, (_, index) => `p${index}`);
  const { choice, run, broken } = listener(members);
  for (const id of members) broken.add(id);
  run(5);
  assert.ok(choice.list().length >= 28, `${choice.list().length} left`);
});

test("a pinned preset that cannot be fetched is asked for again, then the one before comes back", () => {
  const { choice, run, unreachable } = listener(["a", "b", "c"]);
  choice.choose("a");
  run(2);
  unreachable.add("b");
  choice.choose("b");
  run(6);
  assert.equal(choice.chosen, "b", "still trying");
  run(12);
  assert.equal(choice.chosen, "a");
  assert.equal(choice.current, "a");
  assert.equal(said.length, 1);
  assert.equal(storage.get(KEY), "b", "the next visit tries it again");
  assert.deepEqual(choice.list(), ["a", "b", "c"], "the network's fault leaves the list whole");
});

test("a pinned preset plays as soon as the network is back", () => {
  const { choice, run, unreachable } = listener(["a", "b", "c"]);
  choice.choose("a");
  run(2);
  unreachable.add("b");
  choice.choose("b");
  run(1);
  unreachable.clear();
  setOnline(true);
  assert.deepEqual(run(1), ["b"]);
});

test("a few seconds without the network cost Auto no preset", () => {
  const members = Array.from({ length: 12 }, (_, index) => `p${index}`);
  const { choice, run, unreachable } = listener(members);
  run(5);
  for (const id of members) unreachable.add(id);
  run(60);
  unreachable.clear();
  assert.equal(choice.list().length, 12);
  assert.deepEqual(new Set(run(12 * 30 + 120)), new Set(members));
});

test("a preset that never arrives does not hold up the others", () => {
  let hangs = "";
  const members = ["a", "b", "c"];
  const { choice } = listener(members);
  const seen: string[] = [];
  let coming = "";
  for (let now = 1000; now < 200_000; now += 100) {
    const next = choice.due(now);
    if (next !== null) {
      coming = next;
      if (!hangs && seen.length === 1) hangs = next;
    }
    if (coming && coming !== hangs) {
      choice.shown(coming);
      if (seen.at(-1) !== coming) seen.push(coming);
      coming = "";
    }
  }
  assert.ok(seen.length > 3, String(seen));
  assert.ok(choice.offers(hangs));
});

test("a preset whose graphics context is taken away comes back, but not a third time within a minute", () => {
  const { choice, run } = listener(["a", "b", "c", "d"]);
  choice.choose("a");
  run(2);
  choice.gone(["a"]);
  assert.equal(choice.current, "");
  assert.deepEqual(run(3), ["a"]);
  choice.gone(["a"]);
  assert.deepEqual(run(3), ["a"]);
  choice.gone(["a"], ["a", "b"]);
  assert.deepEqual(choice.list(), ["c", "d"]);
  assert.ok(["c", "d"].includes(run(3).at(-1)!));
});

test("Auto goes on with the preset it had when the visualizer had to start again", () => {
  for (const id of ["a", "b", "c", "d"]) assert.equal(listener(["a", "b", "c", "d"], { options: { resume: id } }).run(1)[0], id);
});

test("a card of several presets comes up as one, with any of them", () => {
  const members = ["a", "b", "logo-1", "logo-2", "logo-3", "logo-4"];
  const { run } = listener(members, { card: (id: string) => id.split("-")[0]! });
  const seen = run(30 * 60);
  assert.equal(seen.filter((id) => id.startsWith("logo")).length, 20);
  assert.equal(new Set(seen).size, 6);
});

test("only what may be dealt is dealt, unless the listener's favourites say otherwise", () => {
  const members = ["a", "b", "quiet"];
  const dealt = (id: string): boolean => id !== "quiet";
  assert.ok(!listener(members, { dealt }).run(300).includes("quiet"));
  assert.ok(listener(members, { dealt, options: { autoFilter: ["a", "quiet"] } }).run(300).includes("quiet"));
});
