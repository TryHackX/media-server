import assert from "node:assert/strict";
import test from "node:test";

import { FakeTab } from "../../scripts/test-history.mjs";

const stored = new Map<string, string>();
Object.assign(globalThis, {
  sessionStorage: { getItem: (key: string) => stored.get(key) ?? null, setItem: (key: string, value: string) => { stored.set(key, value); } }
});

let loads = 0;
/** The module as a page load makes it: on the entry the tab stands on, with what the last page left in the session. */
async function load(tab: FakeTab): Promise<typeof import("./places.ts")> {
  (globalThis as { window?: unknown }).window = tab;
  loads += 1;
  return await import(new URL(`./places.ts#${loads}`, import.meta.url).href) as typeof import("./places.ts");
}

test("Back and Forward find the scroll each place was left at, and a new place has none", async () => {
  const tab = new FakeTab();
  const places = await load(tab);
  assert.equal(places.keptScroll(), undefined);
  tab.scrollY = 900;
  places.goTo(new URL("https://example.test/music/"));
  assert.equal(tab.location.pathname, "/music/");
  assert.equal(places.keptScroll(), undefined);
  tab.scrollY = 300;
  tab.travel(-1);
  assert.equal(places.keptScroll(), 900);
  tab.scrollY = 950;
  tab.travel(1);
  assert.equal(places.keptScroll(), 300);
  tab.travel(-1);
  assert.equal(places.keptScroll(), 950);
});

test("a filter or a search renames the place and leaves it what it was", async () => {
  const tab = new FakeTab();
  const places = await load(tab);
  places.goTo(new URL("https://example.test/music/"));
  places.renamePlace("/music/?q=echo");
  tab.scrollY = 120;
  places.goTo(new URL("https://example.test/movies/"));
  tab.travel(-1);
  assert.equal(tab.location.href, "https://example.test/music/?q=echo");
  assert.equal(places.keptScroll(), 120);
  assert.equal(tab.entries.length, 3);
});

test("a reloaded page still knows where it and its neighbours were left", async () => {
  const tab = new FakeTab();
  const before = await load(tab);
  tab.scrollY = 700;
  before.goTo(new URL("https://example.test/account/"));
  tab.scrollY = 40;
  tab.dispatchEvent(new Event("pagehide"));
  const after = await load(tab);
  assert.equal(after.keptScroll(), 40);
  tab.travel(-1);
  assert.equal(after.keptScroll(), 700);
});

/** What is open over the page, by name; closing takes it out of the list, unless it is told to stay. */
function opener(places: typeof import("./places.ts")) {
  const shown: string[] = [];
  const staying = new Set<string>();
  const open = (name: string): (() => void) => {
    shown.push(name);
    const leave = places.openLayer(() => { if (!staying.has(name)) close(); });
    const close = (): void => {
      if (!shown.includes(name)) return;
      shown.splice(shown.indexOf(name), 1);
      leave();
    };
    return close;
  };
  return { shown, staying, open };
}
const settled = (wait = 30): Promise<void> => new Promise((resolve) => { setTimeout(resolve, wait); });
const at = (tab: FakeTab): string => `${tab.location.pathname}${tab.location.search} ${tab.at}/${tab.entries.length - 1}`;
/** The history moves when it gets to it, however busy the machine is. */
async function arrives(tab: FakeTab, where: string): Promise<void> {
  for (let turn = 0; turn < 300 && at(tab) !== where; turn += 1) await settled(10);
  assert.equal(at(tab), where);
}

test("Back closes what is on top, one thing at a time, and only then leaves the place", async () => {
  const tab = new FakeTab();
  const places = await load(tab);
  void places.goTo(new URL("https://example.test/movies/?directory=3"));
  let left = 0;
  tab.addEventListener("popstate", () => { left += 1; });
  const { shown, open } = opener(places);
  open("film");
  open("question");
  tab.travel(-1);
  assert.deepEqual(shown, ["film"]);
  tab.travel(-1);
  assert.deepEqual(shown, []);
  assert.equal(left, 0);
  await arrives(tab, "/movies/?directory=3 1/3");
  tab.travel(-1);
  assert.equal(left, 1);
  assert.equal(tab.location.pathname, "/");
});

test("closed by its own button, a layer takes its entry with it", async () => {
  const tab = new FakeTab();
  const places = await load(tab);
  void places.goTo(new URL("https://example.test/movies/"));
  const { open } = opener(places);
  let left = 0;
  tab.addEventListener("popstate", () => { left += 1; });
  for (let time = 0; time < 3; time += 1) {
    const close = open("film");
    assert.equal(tab.at, 2);
    close();
    await arrives(tab, "/movies/ 1/2");
  }
  assert.equal(left, 0);
  // One film after another keeps the entry it has.
  const first = open("film");
  first();
  open("next episode");
  await settled();
  assert.equal(at(tab), "/movies/ 2/2");
});

test("a link followed from a layer takes its place, so that Back returns to the page and not to the layer", async () => {
  const tab = new FakeTab();
  const places = await load(tab);
  void places.goTo(new URL("https://example.test/music/"));
  const { shown, open } = opener(places);
  tab.scrollY = 640;
  open("queue");
  await places.goTo(new URL("https://example.test/account/"));
  assert.deepEqual(shown, []);
  await settled();
  await arrives(tab, "/account/ 2/2");
  tab.travel(-1);
  assert.equal(tab.location.pathname, "/music/");
  assert.equal(places.keptScroll(), 640);
});

test("a place asked for just as a layer closes is still the last entry", async () => {
  const tab = new FakeTab();
  const places = await load(tab);
  const { open } = opener(places);
  const close = open("menu");
  close();
  await new Promise((resolve) => { setTimeout(resolve); });
  await places.goTo(new URL("https://example.test/music/"));
  await settled();
  await arrives(tab, "/music/ 1/1");
});

test("a window that asks first stays, and Back asks again", async () => {
  const tab = new FakeTab();
  const places = await load(tab);
  void places.goTo(new URL("https://example.test/music/"));
  const { shown, staying, open } = opener(places);
  staying.add("editor");
  open("editor");
  tab.travel(-1);
  assert.deepEqual(shown, ["editor"]);
  await arrives(tab, "/music/ 2/2");
  staying.clear();
  tab.travel(-1);
  assert.deepEqual(shown, []);
  assert.equal(at(tab), "/music/ 1/2");
});

test("Forward onto a layer that was closed changes nothing", async () => {
  const tab = new FakeTab();
  const places = await load(tab);
  const { shown, open } = opener(places);
  open("film");
  tab.travel(-1);
  await settled();
  let left = 0;
  tab.addEventListener("popstate", () => { left += 1; });
  tab.travel(1);
  await arrives(tab, "/ 0/1");
  assert.deepEqual([shown.length, left], [0, 0]);
});

test("a page reloaded with a film open stands on the page itself", async () => {
  const tab = new FakeTab();
  const before = await load(tab);
  void before.goTo(new URL("https://example.test/movies/"));
  opener(before).open("film");
  assert.equal(tab.at, 2);
  const after = new FakeTab();
  Object.assign(after, { entries: tab.entries, at: tab.at });
  await load(after);
  after.dispatchEvent(new Event("load"));
  await arrives(after, "/movies/ 1/2");
});
