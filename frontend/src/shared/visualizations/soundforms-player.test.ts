import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { card, fakeAnalyser, FakeCanvas, forget, loseCard, play } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalOptions, ExternalVisualizer } from "./types";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });
const { failedPresets } = await import("./failed-presets.ts");
const { createSoundForms } = await import("./soundforms/index.ts");

beforeEach(() => {
  forget();
  failedPresets("soundforms").clear();
});

async function open(options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  const forms = await createSoundForms(fakeAnalyser() as never, options);
  forms.resize(800, 400);
  await play(forms, 200);
  return forms;
}

test("every preset plays when it is chosen, and the graphics card holds no more after a round of them", async () => {
  const forms = await open();
  const { live } = (forms.canvas as unknown as FakeCanvas).gl!.state;
  const all = [...forms.presets()];
  const round = async (): Promise<number> => {
    for (const id of all) {
      forms.choose(id);
      await play(forms, 1600, 40);
      assert.equal(forms.current(), id);
    }
    return live.size;
  };
  assert.equal(await round(), await round());
  assert.equal(failedPresets("soundforms").size, 0);
});

test("a preset whose shader the graphics card refuses is passed over", async () => {
  const forms = await open();
  const [first, ...others] = [...forms.presets()];
  forms.choose(first!);
  await play(forms, 2000);
  card.refuse = () => true;
  forms.choose(others.at(-1)!);
  await play(forms, 100);
  card.refuse = () => false;
  await play(forms, 5000);
  assert.ok(!forms.presets().includes(others.at(-1)!));
  assert.ok(forms.current());
});

test("a lost graphics card blames no preset and closes without a word", async () => {
  const forms = await open();
  const count = forms.presets().length;
  loseCard(forms.canvas as unknown as FakeCanvas);
  await play(forms, 60_000, 200);
  assert.ok(forms.lost!());
  assert.equal(forms.presets().length, count);
  forms.destroy();
});

test("a trail fades as fast on every screen", async () => {
  const left = async (rate: number): Promise<number> => {
    const forms = await open({ preset: "dots-planet" });
    const { numbers } = (forms.canvas as unknown as FakeCanvas).gl!.state;
    let light = 1;
    for (let frame = 0; frame < rate / 2; frame += 1) {
      await play(forms, 1000 / rate, 1000 / rate);
      light *= numbers.get("uTrails")!;
    }
    forms.destroy();
    return light;
  };
  const [slow, fast] = [await left(60), await left(144)];
  assert.ok(slow > 0 && slow < 0.2, `half a second later ${slow} of it is left`);
  assert.ok(Math.abs(fast / slow - 1) < 0.1, `${fast} at 144 Hz, ${slow} at 60`);
});

/** The sizes a preset is drawn at from now on: of the picture, before it is laid on the canvas. */
function drawnSizes(forms: ExternalVisualizer): number[] {
  const { gl, width } = forms.canvas as unknown as FakeCanvas;
  const sizes: number[] = [];
  gl!.viewport = (_x: number, _y: number, wide: number) => { if (wide > width / 3) sizes.push(wide); };
  return sizes;
}

test("on a machine that cannot keep up the picture is drawn smaller, in the same place, and grows back", async () => {
  const forms = await open();
  forms.choose([...forms.presets()][3]!);
  await play(forms, 4000);
  const sizes = drawnSizes(forms);
  await play(forms, 15_000, 50);
  assert.equal(Math.min(...sizes), 400);
  assert.ok([...new Set(sizes)].every((size) => [400, 560, 680, 800].includes(size)), `${[...new Set(sizes)]}`);
  assert.equal((forms.canvas as unknown as FakeCanvas).width, 800);
  await play(forms, 40_000);
  sizes.length = 0;
  await play(forms, 1000);
  assert.deepEqual([...new Set(sizes)], [800]);
  forms.destroy();
});

test("a new preset's shaders are compiled while the one on screen plays on", async () => {
  const forms = await open();
  const [first, ...others] = [...forms.presets()];
  forms.choose(first!);
  await play(forms, 1800);
  const gl = (forms.canvas as unknown as FakeCanvas).gl!;
  card.slow = () => true;
  let asked = 0;
  const { getProgramParameter } = gl;
  gl.getProgramParameter = (program: never, what: number) => {
    if (what === gl.LINK_STATUS) asked += 1;
    return getProgramParameter(program, what);
  };
  const next = others.at(-1)!;
  forms.choose(next);
  const { draws } = gl.state;
  await play(forms, 1500);
  assert.deepEqual([asked, forms.current()], [0, first]);
  assert.ok(gl.state.draws > draws + 80);
  card.slow = () => false;
  await play(forms, 1500);
  assert.equal(forms.current(), next);
  forms.destroy();
});
