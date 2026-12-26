import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { canvases, card, type FakeCanvas, fakeAnalyser, forget, play, settled } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalVisualizer } from "./types";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });
const { fablePresetIds } = await import("./fable/catalog.ts");
const { Kit } = await import("./fable/core/kit.ts");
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

test("a preset that comes back compiles nothing, and the presets of a visualization share their programs", async () => {
  const internal = await open(`${HEAVY}amethyst`);
  const gl = (canvases.filter((canvas) => canvas.gl) as FakeCanvas[]).at(-1)!.gl!;
  let made = 0;
  const { createProgram } = gl;
  gl.createProgram = () => { made += 1; return createProgram(); };
  await change(internal, `${HEAVY}ice`);
  await change(internal, `${HEAVY}amethyst`);
  assert.equal(made, 0);
  await change(internal, "nebula--galaxy");
  assert.ok(made > 0);
  made = 0;
  await change(internal, `${HEAVY}amber`);
  await change(internal, "nebula--galaxy");
  assert.equal(made, 0);
  internal.destroy();
});

test("a draw gives its program every value: what is left in it is another preset's", async () => {
  type Loose = { apply(program: { slots: Map<string, { type: number }> }, uniforms: Record<string, unknown>): void };
  const kit = Kit.prototype as unknown as Loose;
  const { apply } = kit;
  card.uniforms = true;
  const forgotten = new Set<string>();
  let drawn = 0;
  let playing = "";
  kit.apply = function (program, uniforms) {
    apply.call(this, program, uniforms);
    drawn += 1;
    // Three-dimensional textures have units of their own, which never change.
    for (const [name, { type }] of program.slots) if (uniforms[name] === undefined && type !== WebGL2RenderingContext.SAMPLER_3D) forgotten.add(`${playing}: ${name}`);
  };
  try {
    playing = "liquid-silk--oil";
    const internal = await open(playing);
    for (const preset of fablePresetIds()) {
      playing = preset;
      await change(internal, preset, 600);
    }
    internal.destroy();
  } finally {
    kit.apply = apply;
  }
  assert.ok(drawn > 1000);
  assert.deepEqual([...forgotten], []);
});
