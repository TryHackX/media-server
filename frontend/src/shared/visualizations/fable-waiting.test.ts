// A file of its own: whether the browser compiles in the background is asked once a page.
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { canvases, card, type FakeCanvas, fakeAnalyser, forget, play, settled, storage } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalVisualizer } from "./types";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });
const { createInternal } = await import("./internal.ts");
const HEAVY = "crystal-cathedral--";

beforeEach(() => { forget(); });

async function open(preset: string): Promise<ExternalVisualizer> {
  const internal = await createInternal(fakeAnalyser() as never, { preset });
  internal.resize(800, 400);
  await play(internal, 200);
  await settled(40);
  await play(internal, 1500);
  return internal;
}

const change = async (internal: ExternalVisualizer, preset: string, ms = 1500): Promise<void> => {
  internal.choose(preset);
  await play(internal, 100);
  await settled(20);
  await play(internal, ms);
  assert.equal(internal.current(), preset);
};

test("where the page itself must compile, Auto leaves the slowest out, and the listener is told before the page stands still", async () => {
  card.missing = ["KHR_parallel_shader_compile"];
  storage.set("media-visualizer-calm", "0");
  const internal = await open("auto");
  const dealt = new Set<string>();
  for (let index = 0; index < 400; index += 1) {
    internal.next();
    await play(internal, 50);
    dealt.add(internal.current());
  }
  assert.ok(dealt.size > 20 && ![...dealt].some((id) => id.startsWith(HEAVY)), `${dealt.size} dealt`);
  const told: boolean[] = [];
  internal.setListener!(() => { told.push(internal.preparing!()); });
  let waited = 0;
  internal.choose(`${HEAVY}ice`);
  const gl = (canvases.filter((canvas) => canvas.gl && !canvas.gl.state.lost) as FakeCanvas[]).at(-1)!.gl!;
  const { getProgramParameter } = gl;
  gl.getProgramParameter = (...asked: [never, number]) => {
    if (internal.preparing!()) waited += 1;
    return getProgramParameter(...asked);
  };
  await play(internal, 100);
  await settled(20);
  await play(internal, 1500);
  assert.equal(internal.current(), `${HEAVY}ice`);
  assert.deepEqual(told.filter((state, at) => state !== told[at - 1]).slice(-2), [true, false]);
  assert.ok(waited > 0, "compiled while the words were on the screen");
  // The second time there is nothing to wait for, and nothing is said.
  told.length = 0;
  await change(internal, `${HEAVY}amber`);
  assert.ok(!told.includes(true));
  internal.destroy();
});
