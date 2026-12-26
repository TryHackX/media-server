import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { clock, FakeNode, forget, network, settled } from "../../../scripts/test-fakes.mjs";

const { apiBase } = await import("../config.ts");
const { UpNext } = await import("./up-next.ts");

const episode = (id: number): object => ({ item: { id, title: `Odcinek ${id}`, duration_ms: 60_000 }, directory_id: 1 });
let root: FakeNode, content: FakeNode, opened: number[], asks: boolean, panel: InstanceType<typeof UpNext>;

/** An episode runs to its end; the panel is left alone for `seconds`. */
async function ends(id: number, seconds: number): Promise<string> {
  void panel.show({ id } as never, new FakeNode("video") as never, () => true);
  await settled(6);
  const heading = content.querySelector("h3")?.textContent ?? "";
  await clock.step(seconds * 1000);
  return heading;
}

beforeEach(() => {
  forget();
  network.files.get = (url: string) => {
    const query = new URL(url, "https://example.test").searchParams;
    return url.startsWith(apiBase) ? { up_next: { next: episode(Number(query.get("media_item_id")) + 1), suggestions: [] } } : undefined;
  };
  [root, content, opened, asks] = [new FakeNode(), new FakeNode(), [], true];
  root.append(content);
  panel = new UpNext({ root, content, stage: () => null, open: (item: { id: number }) => { opened.push(item.id); }, asks: () => asks } as never);
});

test("episodes follow each other by themselves, until three have gone by without a press", async () => {
  assert.equal(await ends(1, 13), "Za chwilę następny odcinek");
  await ends(2, 13);
  assert.equal(await ends(3, 60), "Czy nadal oglądasz?");
  assert.deepEqual(opened, [2, 3]);
  // The episode is still there to be chosen.
  content.querySelector<HTMLButtonElement>(".is-primary")!.click();
  assert.deepEqual(opened, [2, 3, 4]);
});

test("whoever presses anything during an episode is watching", async () => {
  await ends(1, 13);
  await ends(2, 13);
  root.dispatchEvent(new Event("keydown"));
  await ends(3, 13);
  await ends(4, 13);
  assert.deepEqual(opened, [2, 3, 4, 5]);
});

test("an account that does not want to be asked is not", async () => {
  asks = false;
  for (const id of [1, 2, 3, 4]) await ends(id, 13);
  assert.deepEqual(opened, [2, 3, 4, 5]);
});
