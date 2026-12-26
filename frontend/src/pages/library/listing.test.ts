import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { clock, forget, network, settled } from "../../../scripts/test-fakes.mjs";
import { FakeTab } from "../../../scripts/test-history.mjs";

Object.assign(window, { history: new FakeTab().history });
const { apiBase } = await import("../../shared/config.ts");
const { Listing } = await import("./listing.ts");
const { readAddress } = await import("./places.ts");

let filters: Record<string, string> = {};
const listing = (): InstanceType<typeof Listing> => new Listing("music", () => filters, async () => undefined);
const action = (url: string): URLSearchParams => new URL(url, "https://example.test").searchParams;
const folder = (id: number, more: object = {}): object => ({
  library: {
    directory: { id, name: `Folder ${id}`, relative_path: `Folder ${id}` }, breadcrumbs: [{ id: 1, name: "" }, { id, name: `Folder ${id}` }],
    directories: [], items: [], page: 1, query: "", has_more: true, found: null, ...more
  }
});
const playlist = (items: number[], more: object = {}): object => ({
  collection: { collection: { id: 7, name: "Lista", media_kind: "music", is_smart: false, is_owned: true, ...more }, items: items.map((id) => ({ id })), total: 4, has_more: items.length > 1 }
});
/** Whatever is asked for is answered by `answers`, which sees the address. */
function answer(answers: (query: URLSearchParams) => object | undefined): void {
  network.files.get = (url: string) => url.startsWith(apiBase) ? answers(action(url)) : undefined;
}

beforeEach(() => {
  forget();
  filters = {};
});

test("an answer to what was asked for before never takes the place of the newer one", async () => {
  answer((query) => folder(Number(query.get("directory_id"))));
  network.delay = (url: string) => action(url).get("directory_id") === "2" ? 500 : 100;
  const list = listing();
  list.directoryId = 2;
  const first = list.load(false);
  list.directoryId = 3;
  const second = list.load(false);
  await clock.step(1000);
  assert.equal((await first).came, "superseded");
  assert.equal((await second).came, "folder");
  assert.deepEqual([list.directory?.id, list.rootId, list.loading], [3, 1, false]);
});

test("a part that did not come is asked for again, not skipped", async () => {
  let broken = false;
  answer((query) => broken ? undefined : folder(2, { page: Number(query.get("page")) }));
  const list = listing();
  await list.load(false);
  broken = true;
  assert.equal((await list.load(true)).came, "failure");
  assert.deepEqual([list.page, list.loading, list.directory?.id], [1, false, 2]);
  broken = false;
  await list.load(true);
  assert.deepEqual(network.asked.map((url) => action(url).get("page")), ["1", "2", "2"]);
  assert.equal(list.page, 2);
});

test("a playlist that changed between two parts names no title twice", async () => {
  answer((query) => playlist(query.get("page") === "1" ? [1, 2] : [2, 3]));
  const list = listing();
  list.openPlaylist(7, null);
  await list.load(false);
  const next = await list.load(true);
  assert.deepEqual(next.came === "playlist" && next.added.map(({ id }) => id), [3]);
  assert.deepEqual([list.items.map(({ id }) => id), list.total, list.about().name], [[1, 2, 3], 4, "Lista"]);
});

test("a list made of rules has no order of its own, also when only its address was known", async () => {
  answer(() => playlist([1], { is_smart: true }));
  const list = listing();
  list.openPlaylist(7, null);
  assert.equal(list.playlistSort, "position");
  await list.load(false);
  assert.deepEqual([list.playlistSort, list.about().is_smart], ["title_asc", true]);
});

test("the view changes with the order and the filters, and with the seed only while the order is random", () => {
  const list = listing();
  const before = list.viewKey();
  list.seed = "another";
  assert.equal(list.viewKey(), before);
  list.sort = "random";
  const random = list.viewKey();
  list.seed = "and another";
  assert.notEqual(list.viewKey(), random);
  list.sort = "path_asc";
  filters = { genre: "Rock" };
  assert.notEqual(list.viewKey(), before);
  assert.equal(list.narrowed(), true);
});

test("leaving the page ends the request it left behind", async () => {
  answer(() => folder(2));
  network.delay = () => Infinity;
  const list = listing();
  const asked = list.load(false);
  await settled();
  list.giveUp();
  assert.equal((await asked).came, "superseded");
  assert.equal(list.directory, null);
});

test("an address names a folder, a playlist, a search or a title, and nothing that is not a number", () => {
  assert.deepEqual(readAddress("?directory=12&q=%20echo%20"), { directory: 12, playlist: null, query: "echo", title: null });
  // A playlist is read whole: a search beside it means nothing.
  assert.deepEqual(readAddress("?collection=3&q=echo&play=9"), { directory: null, playlist: 3, query: "", title: 9 });
  assert.deepEqual(readAddress("?directory=../1&collection=-4&play=x"), { directory: null, playlist: null, query: "", title: null });
});
