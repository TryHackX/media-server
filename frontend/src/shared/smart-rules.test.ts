import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { clock, FakeNode, forget, network, settled } from "../../scripts/test-fakes.mjs";
import type { CollectionRules } from "./types.ts";

const { apiBase } = await import("./config.ts");
const { rulesForm } = await import("./smart-rules.ts");

const FILMS = { favorite: "any", rating_status: "all", play_scope: "total", date_scope: "any", rating_scope: "community", min_rating: 4, min_year: 1990, genres: [7, 3] } as unknown as CollectionRules;
let genres: object[] | null, said: string[], counted: CollectionRules[];

beforeEach(() => {
  forget();
  [genres, said, counted] = [[{ id: 3, name_pl: "Komedia" }, { id: 5, name_pl: "Dramat" }, { id: 7, name_pl: "Akcja" }], [], []];
  network.files.get = (url: string) => {
    if (!url.startsWith(apiBase)) return undefined;
    const action = new URL(url, "https://example.test").searchParams.get("action");
    if (action === "library_filters") return genres ? { filters: { genres } } : undefined;
    return action === "collection_count" ? { count: 2 } : { csrf_token: "x" };
  };
});

const form = (stored: CollectionRules): ReturnType<typeof rulesForm> => rulesForm(() => "movies", (text) => { said.push(text); }, stored);

test("the genres and years of a film list stay, whether or not the catalogue answers", async () => {
  for (const known of [genres, null]) {
    genres = known;
    const rules = form(FILMS);
    rules.sync(true);
    await settled(8);
    const read = rules.read();
    assert.deepEqual([read.genres.sort(), read.min_year, read.min_rating], [[3, 7], 1990, 4]);
    rules.sync(false);
  }
});

test("what is found is counted once somebody stops changing the rules, and not for a list picked by hand", async () => {
  const rules = form(FILMS);
  rules.sync(true);
  const query = (rules.element as unknown as FakeNode).querySelector("input")!;
  for (const text of ["d", "du", "dune"]) {
    query.value = text;
    (rules.element as unknown as FakeNode).dispatchEvent(new Event("input"));
    await clock.step(100);
  }
  assert.deepEqual(said, []);
  await clock.step(500);
  await settled(8);
  assert.deepEqual(said, ["Pasują 2 pozycje."]);
  rules.sync(false);
  await clock.step(500);
  assert.deepEqual(said, ["Pasują 2 pozycje.", ""]);
});
