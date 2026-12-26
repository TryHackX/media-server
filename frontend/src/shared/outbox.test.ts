import assert from "node:assert/strict";
import { beforeEach, mock, test } from "node:test";

import "../../scripts/test-fakes.mjs";

const { Outbox } = await import("./outbox.ts");

mock.timers.enable({ apis: ["Date"], now: 1_000_000_000 });
let told: { action: string; film?: number; age: number }[] = [];
let network = true;
const outbox = (): InstanceType<typeof Outbox> => new Outbox(() => "kept", async (action, body) => {
  if (!network) return false;
  const { film, age_ms: age } = body as { film?: number; age_ms: number };
  told.push({ action, film, age });
  return true;
});

beforeEach(() => {
  localStorage.removeItem("kept");
  [told, network] = [[], true];
});

test("what could not be told is told in its order, with how long ago it was, also by a page loaded since", async () => {
  network = false;
  const before = outbox();
  before.keep("place", { film: 1 }, "place 1");
  mock.timers.tick(1000);
  before.keep("start", { film: 2 }, "start 2");
  await before.flush();
  assert.deepEqual(told, []);
  mock.timers.tick(5000);
  network = true;
  const after = outbox();
  await after.flush();
  await after.flush();
  assert.deepEqual(told, [{ action: "place", film: 1, age: 6000 }, { action: "start", film: 2, age: 5000 }]);
});

test("of two places in one film only the later is kept", async () => {
  const box = outbox();
  box.keep("place", { film: 1 }, "place 1");
  mock.timers.tick(2000);
  box.keep("place", { film: 1 }, "place 1");
  await box.flush();
  assert.deepEqual(told, [{ action: "place", film: 1, age: 0 }]);
});

test("the network that goes again in the middle leaves the rest for another time", async () => {
  const box = outbox();
  for (const film of [1, 2, 3]) box.keep("place", { film }, `place ${film}`);
  const push = told.push.bind(told);
  told.push = (...entries) => { network = told.length < 1; return push(...entries); };
  await box.flush();
  assert.deepEqual(told.map(({ film }) => film), [1, 2]);
  network = true;
  told = [];
  await box.flush();
  assert.deepEqual(told.map(({ film }) => film), [3]);
});

test("the last two hundred are kept, for a month", async () => {
  const box = outbox();
  for (let film = 0; film < 205; film += 1) box.keep("place", { film }, `place ${film}`);
  await box.flush();
  assert.deepEqual([told.length, told[0]?.film], [200, 5]);
  box.keep("place", { film: 9 }, "place 9");
  mock.timers.tick(31 * 86_400_000);
  told = [];
  await box.flush();
  assert.deepEqual([told, localStorage.getItem("kept")], [[], null]);
});
