import assert from "node:assert/strict";
import { test } from "node:test";

import { clock, fakeAnalyser } from "../../../scripts/test-fakes.mjs";

const { RetroAudioFeed } = await import("./retro/audio.ts");
const { retroPresets } = await import("./retro/catalog.ts");

/** The player's sound, with samples that are no numbers while `damaged`. */
function player() {
  const node = fakeAnalyser();
  const state = { node, damaged: false };
  const { context } = node;
  const make = context.createAnalyser;
  context.createAnalyser = () => {
    const made = make();
    const read = made.getFloatTimeDomainData;
    made.getFloatTimeDomainData = (out: Float32Array) => {
      read(out);
      if (state.damaged) for (let at = 0; at < out.length; at += 1) out[at] = at % 3 ? Number.NaN : Number.NEGATIVE_INFINITY;
    };
    return made;
  };
  return state;
}

test("a damaged file neither hangs nor deafens any retro preset", async () => {
  for (const preset of retroPresets()) {
    const scene = await (await preset.load())();
    const source = player();
    const feed = new RetroAudioFeed(source.node as never);
    scene.resize?.(400, 300);
    const image = { width: 0, height: 0, data: new Uint8ClampedArray(0) };
    for (let frame = 0; frame < 24; frame += 1) {
      source.damaged = frame >= 8 && frame < 12;
      await clock.step(1000 / 60);
      feed.update(1 / 60);
      if (image.width !== scene.width || image.height !== scene.height) {
        Object.assign(image, { width: scene.width, height: scene.height, data: new Uint8ClampedArray(scene.width * scene.height * 4) });
      }
      scene.render({ audio: feed.analysis, track: { title: "Test", name: "Test", artist: "", position: frame / 60, duration: 180 }, time: frame / 60, dt: 1 / 60 } as never, image);
    }
    assert.ok(feed.analysis.spectrum.every(Number.isFinite) && Math.max(...feed.analysis.spectrum) > 0, `${preset.id} hears again`);
    scene.dispose?.();
  }
});
