import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { canvases, clock, fakeAnalyser, FakeCanvas, forget, play, settled } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalVisualizer } from "./types";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });
const { createRetro } = await import("./retro/index.ts");
const { STEP, Steps } = await import("./retro/cthughalike/steps.ts");

beforeEach(() => { forget(); });

/** Retro on one preset, with a count of the pictures laid on its canvases. */
async function open(preset: string): Promise<{ retro: ExternalVisualizer; shown(): number }> {
  const retro = await createRetro(fakeAnalyser() as never, { preset });
  retro.resize(640, 400);
  await play(retro, 200);
  await settled(40);
  await play(retro, 1500);
  assert.equal(retro.current(), preset);
  let count = 0;
  for (const canvas of canvases as FakeCanvas[]) {
    const context = canvas.getContext("2d") as unknown as Record<string, unknown> | null;
    if (context && canvas.width) context.putImageData = () => { count += 1; };
  }
  return { retro, shown: () => count };
}

test("a picture that is on the screen already is not laid there again", async () => {
  const { retro, shown } = await open("tracker-soundmonitor");
  await play(retro, 4000);
  const pattern = shown();
  assert.ok(pattern > 0 && pattern < 120, `${pattern} pictures in 240 frames`);
  retro.destroy();
  forget();
  const { retro: cthugha, shown: steps } = await open("c98-auto");
  await play(cthugha, 4000);
  assert.ok(steps() >= 110 && steps() <= 125, `${steps()} pictures in 4 s of thirty steps a second`);
  cthugha.destroy();
});

test("another size of the window shows the picture again at once", async () => {
  const { retro, shown } = await open("tracker-soundmonitor");
  for (let index = 0; index < 20; index += 1) {
    const before = shown();
    retro.resize(700 + index * 10, 400);
    await play(retro, 17, 17);
    assert.equal(shown(), before + 1);
  }
  retro.destroy();
});

test("a closed scene gives back the memory of every canvas, the largest too", async () => {
  const { retro } = await open("tracker-soundmonitor");
  // Those of 300 pixels were never given a size.
  const used = (canvases as FakeCanvas[]).filter(({ width }) => width > 0 && width !== 300);
  assert.ok(used.some(({ width }) => width >= 640));
  retro.destroy();
  assert.deepEqual(used.filter(({ width, height }) => width || height).map(({ width, height }) => `${width} × ${height}`), []);
});

test("a machine that a step is too much for does one a frame, and catches up again once it can", () => {
  const steps = new Steps();
  let cost = 36;
  let made = 0;
  /** Seconds of frames, each as long as its steps and the 8 ms of showing it; the most steps in a frame, and the frames. */
  const run = (seconds: number): { most: number; frames: number } => {
    let [most, frames] = [0, 0];
    let last = clock.now;
    for (const end = clock.now + seconds * 1000; clock.now < end;) {
      const now = clock.now;
      clock.now += 8;
      const before = made;
      steps.run(Math.min(0.1, (now - last) / 1000), () => { made += 1; clock.now += cost; }, () => undefined);
      last = now;
      most = Math.max(most, made - before);
      frames += 1;
    }
    return { most, frames };
  };
  run(6);
  const { most, frames } = run(5);
  assert.ok(steps.slow && most === 1 && frames > 100, `${frames} frames in 5 s, ${most} steps in one`);
  cost = 4;
  run(5);
  assert.ok(!steps.slow);
  made = 0;
  const started = clock.now;
  run(4);
  assert.ok(Math.abs(made / ((clock.now - started) / 1000) - 1 / STEP) < 2, `${made} steps in 4 s`);
});
