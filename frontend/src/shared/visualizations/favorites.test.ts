import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { clock, fakeAnalyser, FakeNode, forget, play, setOnline, settled, storage } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { VisualizerPlugin } from "./types";

type Favourite = { id: string; label: string };
/** The account as the server keeps it. */
const account = {
  stored: true,
  lists: {} as Record<string, Favourite[]>,
  reads: 0,
  unreadable: false,
  /** Milliseconds each save takes, in the order they are sent; and those the server refuses. */
  delays: [] as number[],
  refuse: false
};
stub(new URL("../api.ts", import.meta.url), {
  async getVisualizerFavorites() {
    account.reads += 1;
    if (account.unreadable) throw new TypeError("Failed to fetch");
    return { stored: account.stored, favorites: structuredClone(account.lists) };
  },
  async saveVisualizerFavorites(visualizer: string, presets: (Favourite & { favorite: boolean })[]) {
    const refused = account.refuse;
    const delay = account.delays.shift() ?? 0;
    let answer: Favourite[] = [];
    if (!refused) {
      const others = (account.lists[visualizer] ?? []).filter((kept) => !presets.some((preset) => preset.id === kept.id));
      answer = account.lists[visualizer] = [...others, ...presets.filter((preset) => preset.favorite).map(({ id, label }) => ({ id, label }))];
    }
    answer = structuredClone(answer);
    if (delay) await new Promise((resolve) => setTimeout(resolve, delay));
    if (refused) throw new Error("HTTP 500");
    return answer;
  }
});
const said: string[] = [];
stub(new URL("../toast.ts", import.meta.url), { showToast: (text: string) => { said.push(text); } });
const { PresetChoice } = await import("./choice.ts");
const { failedPresets } = await import("./failed-presets.ts");

type Favourites = typeof import("./favorites");
type FavouritesVisualizer = typeof import("./favorites-visualizer");
let favourites: Favourites;
let createFavorites: FavouritesVisualizer["createFavorites"];
let visit = 0;
beforeEach(async () => {
  forget();
  failedPresets("favorites").clear();
  Object.assign(account, { stored: true, lists: {}, reads: 0, unreadable: false, delays: [], refuse: false });
  said.length = 0;
  // Each test opens the page anew: the account's list is read once a page.
  favourites = await import(`./favorites.ts?visit=${visit += 1}`) as Favourites;
  stub(new URL("./favorites.ts", import.meta.url), { ...favourites });
  createFavorites = (await import(`./favorites-visualizer.ts?visit=${visit}`) as FavouritesVisualizer).createFavorites;
});
const list = (...ids: string[]): Favourite[] => ids.map((id) => ({ id, label: id.toUpperCase() }));

test("favourites that could not be read are asked for again, and nothing is said to be missing meanwhile", async () => {
  account.lists = { one: list("a") };
  account.unreadable = true;
  await favourites.loadFavorites();
  await favourites.loadFavorites();
  assert.deepEqual([favourites.favoritesUnread(), account.reads], [true, 2]);
  account.unreadable = false;
  setOnline(true);
  await settled(10);
  assert.deepEqual([favourites.favoritesUnread(), favourites.favoritePresets("one")], [false, ["a"]]);
  const { reads } = account;
  await clock.pass(60_000, 1000);
  await favourites.loadFavorites();
  assert.equal(account.reads, reads, "once read, never asked again");
});

test("without anybody's help the account is asked again after a while", async () => {
  account.unreadable = true;
  await favourites.loadFavorites();
  await clock.pass(6000, 100);
  assert.equal(account.reads, 2);
  account.unreadable = false;
  await clock.pass(31_000, 100);
  assert.deepEqual([account.reads, favourites.favoritesUnread()], [3, false]);
});

test("a guest has no account to ask", async () => {
  account.stored = false;
  await favourites.loadFavorites();
  await clock.pass(60_000, 1000);
  assert.deepEqual([account.reads, favourites.favoritesUnread()], [1, false]);
  await favourites.toggleFavoritePreset("one", "a", "A");
  assert.deepEqual(favourites.favoritePresets("one"), ["a"]);
  assert.equal(storage.get("media-visualizer-favorites:one"), '["a"]');
});

test("two stars in a row both stay lit, whichever answer comes first", async () => {
  account.lists = { one: list("a", "b") };
  await favourites.loadFavorites();
  account.delays = [800, 50];
  const seen: string[][] = [];
  favourites.onFavoritesChange(() => { seen.push(favourites.favoritePresets("one")); });
  void favourites.toggleFavoritePreset("one", "c", "C");
  await clock.pass(10);
  void favourites.toggleFavoritePreset("one", "d", "D");
  await clock.pass(2000);
  assert.deepEqual(favourites.favoritePresets("one"), ["a", "b", "c", "d"]);
  assert.ok(seen.slice(1).every((ids) => ids.includes("c") && ids.includes("d")), "neither goes out on the way");
  assert.deepEqual(account.lists.one!.map((kept) => kept.id), ["a", "b", "c", "d"]);
});

test("a star the server refuses goes out and says why, and the next one is still saved", async () => {
  await favourites.loadFavorites();
  account.refuse = true;
  await favourites.toggleFavoritePreset("one", "a", "A");
  await clock.pass(100);
  assert.deepEqual([favourites.favoritePresets("one"), said.length], [[], 1]);
  account.refuse = false;
  await favourites.toggleFavoritePreset("one", "b", "B");
  await clock.pass(100);
  assert.deepEqual([favourites.favoritePresets("one"), account.lists.one], [["b"], list("b")]);
});

test("a full list says so", async () => {
  account.lists = { one: Array.from({ length: 500 }, (_, index) => ({ id: `p${index}`, label: "" })) };
  await favourites.loadFavorites();
  await favourites.toggleFavoritePreset("one", "one more", "");
  assert.deepEqual([favourites.favoritePresets("one").length, said.length], [500, 1]);
});

test("a star pressed while the account could not be read is saved there, not in the browser", async () => {
  account.lists = { one: list("a") };
  account.unreadable = true;
  await favourites.loadFavorites();
  account.unreadable = false;
  await favourites.toggleFavoritePreset("one", "b", "B");
  await clock.pass(100);
  assert.deepEqual(account.lists.one!.map((kept) => kept.id), ["a", "b"]);
  assert.equal([...storage.keys()].filter((key) => key.startsWith("media-visualizer-favorites:")).length, 0);
});

/** A visualizer with presets of its own; `opens` says how its opening goes. */
function source(id: string, presets: string[], opens: () => Promise<void> = async () => undefined) {
  const made = { opened: 0, closed: 0, frames: 0, playing: "", plugin: null as never as VisualizerPlugin };
  made.plugin = {
    id, label: id.toUpperCase(), render: () => undefined,
    external: async (_node, options = {}) => {
      made.opened += 1;
      await opens();
      let listener: (() => void) | null = null;
      const choice = new PresetChoice({ visualizer: `source-${id}`, key: "unused", options, seconds: 5, members: () => presets, changed: () => listener?.() });
      return {
        canvas: new FakeNode("canvas") as never,
        presets: () => choice.list(), chosen: () => choice.chosen, current: () => choice.current,
        choose: (preset) => choice.choose(preset), next: () => choice.next(), announce: () => undefined, resize: () => undefined,
        setListener(next) { listener = next; },
        render(time) {
          made.frames += 1;
          const next = choice.due(time);
          if (next !== null) choice.shown(next);
          made.playing = choice.current;
        },
        destroy() { made.closed += 1; made.playing = ""; choice.dispose(); }
      };
    }
  };
  return made;
}

async function open(...sources: ReturnType<typeof source>[]) {
  await favourites.loadFavorites();
  const visualizer = await createFavorites(fakeAnalyser() as never, { sources: sources.map((each) => each.plugin) });
  visualizer.resize(800, 400);
  const onScreen = () => (visualizer.canvas as unknown as FakeNode).textContent;
  return { visualizer, onScreen, name: () => { const at = visualizer.favoriteOf!(visualizer.current()); return at ? `${at.visualizer}:${at.preset}` : ""; } };
}

test("the name shown is always the preset that plays, also with a favourite nobody has any more", async () => {
  account.lists = { one: list("a", "b", "gone"), two: list("x") };
  const one = source("one", ["a", "b", "c", "d"]);
  const two = source("two", ["x", "y"]);
  const { visualizer, name } = await open(one, two);
  for (let step = 0; step < 1200; step += 1) {
    await play(visualizer, 500, 500);
    const playing = [one, two].filter((each) => each.playing).map((each) => `${each.plugin.id}:${each.playing}`);
    if (name()) assert.ok(playing.includes(name()), `${name()} is named, ${playing} plays`);
    assert.notEqual(name(), "one:gone");
  }
  assert.equal(visualizer.presets().length, 3);
});

test("a few seconds without the network cost no visualizer its favourites", async () => {
  account.lists = { one: list("a", "b"), two: list("x"), three: list("p") };
  let away = false;
  const opens = async (): Promise<void> => { if (away) throw new TypeError("Failed to fetch"); };
  const { visualizer } = await open(source("one", ["a", "b"], opens), source("two", ["x"], opens), source("three", ["p"], opens));
  await play(visualizer, 2000, 50);
  away = true;
  for (let press = 0; press < 5; press += 1) {
    visualizer.next();
    await play(visualizer, 1000, 50);
  }
  away = false;
  setOnline(true);
  assert.equal(visualizer.presets().length, 4);
  assert.equal(new Set(await play(visualizer, 300_000, 200)).size, 4);
});

test("a visualizer that never opens is passed over, and closed if it opens after all", async () => {
  account.lists = { one: list("a"), two: list("x"), three: list("p") };
  let arrive: (() => void) | null = null;
  const slow = source("two", ["x"], () => new Promise((resolve) => { arrive = resolve; }));
  const { visualizer } = await open(source("one", ["a"]), slow, source("three", ["p"]));
  const seen = new Set(await play(visualizer, 200_000, 100));
  assert.equal(seen.size, 2);
  arrive!();
  await settled(5);
  assert.equal(slow.opened - slow.closed <= 1, true);
});

test("three presses of › in Auto show three more favourites", async () => {
  account.lists = Object.fromEntries("stuvwz".split("").map((id) => [id, list(`${id}1`)]));
  const { visualizer } = await open(..."stuvwz".split("").map((id) => source(id, [`${id}1`])));
  const seen = await play(visualizer, 2000);
  for (let press = 0; press < 3; press += 1) {
    visualizer.next();
    seen.push(...await play(visualizer, 400));
  }
  assert.equal(new Set(seen).size, 4, String(seen));
});

test("after the last star goes out nothing is left frozen on the screen", async () => {
  account.lists = { one: list("a") };
  const one = source("one", ["a"]);
  const { visualizer, onScreen } = await open(one);
  await play(visualizer, 2000);
  assert.equal(one.playing, "a");
  await favourites.toggleFavoritePreset("one", "a");
  await play(visualizer, 500);
  assert.deepEqual([one.closed, visualizer.current(), (visualizer.canvas as unknown as FakeNode).querySelectorAll(".fading-stage__layer").length], [1, "", 0]);
  assert.match(onScreen(), /Brak ulubionych/);
  await favourites.toggleFavoritePreset("one", "a", "A");
  await play(visualizer, 500);
  assert.equal(one.playing, "a");
});

test("an account that could not be read is not called empty", async () => {
  account.unreadable = true;
  const { visualizer, onScreen } = await open(source("one", ["a"]));
  await play(visualizer, 500);
  assert.match(onScreen(), /Nie udało się wczytać ulubionych/);
  account.unreadable = false;
  account.lists = { one: list("a") };
  (visualizer.canvas as unknown as FakeNode).querySelector("button")!.click();
  await settled(10);
  await play(visualizer, 500);
  assert.equal(visualizer.presets().length, 1);
  assert.ok(visualizer.current());
});

test("a favourite chosen and taken back leaves the first one playing", async () => {
  account.lists = { one: list("a", "b") };
  const one = source("one", ["a", "b"]);
  const { visualizer, name } = await open(one);
  const [a, b] = visualizer.presets();
  visualizer.choose(a!);
  await play(visualizer, 2000);
  visualizer.choose(b!);
  visualizer.choose(a!);
  await play(visualizer, 5000);
  assert.deepEqual([name(), one.playing, one.opened], ["one:a", "a", 1]);
});
