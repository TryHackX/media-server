import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { forget } from "../../../scripts/test-fakes.mjs";

const { fetchJson, Unavailable } = await import("./fetching.ts");
const asked: string[] = [];
let signedIn = true;
let pass = false;

beforeEach(() => {
  forget();
  asked.length = 0;
  signedIn = true;
  pass = false;
  Object.assign(globalThis, {
    fetch: async (url: string) => {
      asked.push(url);
      if (url.includes("action=session")) {
        pass = signedIn;
        return new Response("{}", { status: signedIn ? 200 : 401 });
      }
      return pass ? Response.json({ preset: 1 }) : new Response("", { status: 403 });
    }
  });
});

test("a page without the pass to the owner's packs gets one from the bridge and asks again, once", async () => {
  assert.deepEqual(await fetchJson("/assets/avs/one.json"), { preset: 1 });
  assert.deepEqual(asked, ["/assets/avs/one.json", "/media-next-api?action=session", "/assets/avs/one.json"]);
  assert.deepEqual(await fetchJson("/assets/avs/two.json"), { preset: 1 });
  assert.equal(asked.length, 4);
  signedIn = pass = false;
  asked.length = 0;
  await assert.rejects(fetchJson("/assets/avs/three.json"), Unavailable);
  assert.equal(asked.length, 3);
});
