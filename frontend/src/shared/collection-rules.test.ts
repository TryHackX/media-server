import assert from "node:assert/strict";
import { test } from "node:test";

import { isAboutItsAuthor } from "./collection-rules.ts";
import type { CollectionRules } from "./types.ts";

/** What the form sends when nothing in it was touched. */
const UNTOUCHED: CollectionRules = {
  query: null, favorite: "any", rating_status: "all", play_scope: "total", date_scope: "any", played_from: null, played_to: null, rating_scope: "both",
  min_plays: 0, max_plays: 0, min_rating: 0, max_rating: 0, min_user_rating: 0, max_user_rating: 0, min_rating_count: 0, max_rating_count: 0,
  min_year: 0, max_year: 0, genres: []
};

test("only rules that go by the author's own ratings, hearts and plays tell others about the author", () => {
  const cases: [Partial<CollectionRules> | null, boolean][] = [
    [null, false], [{}, false], [{ query: "rock", min_year: 1980, genres: [3] }, false], [{ min_rating: 4 }, false], [{ min_plays: 5 }, false],
    [{ play_scope: "others", min_plays: 5 }, false], [{ date_scope: "total", played_from: "2026-01-01" }, false], [{ play_scope: "own" }, false],
    [{ date_scope: "own" }, false], [{ rating_scope: "community", min_user_rating: 4 }, false],
    [{ favorite: "yes" }, true], [{ favorite: "no" }, true], [{ rating_status: "rated" }, true], [{ min_user_rating: 4 }, true], [{ max_user_rating: 2 }, true],
    [{ play_scope: "own", min_plays: 1 }, true], [{ play_scope: "unplayed" }, true], [{ date_scope: "own", played_to: "2026-01-01" }, true]
  ];
  for (const [rules, told] of cases) assert.equal(isAboutItsAuthor(rules && { ...UNTOUCHED, ...rules }), told, JSON.stringify(rules));
});
