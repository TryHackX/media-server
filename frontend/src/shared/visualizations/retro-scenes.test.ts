import assert from "node:assert/strict";
import { test } from "node:test";

import { clock, fakeAnalyser, music } from "../../../scripts/test-fakes.mjs";

const { RetroAudioFeed } = await import("./retro/audio.ts");
const { retroPresets } = await import("./retro/catalog.ts");
const { Surface } = await import("./retro/trackers/raster.ts");

/** Two seconds of a band, then silence. */
const { left: band } = music(4, 120, { parts: ["kick", "snare", "hats", "bass", "lead", "chord"], until: 2 });
const FRAMES = 30;

/** The player's sound from now on, with samples that are no numbers while `damaged`. */
function player() {
  const node = fakeAnalyser();
  const state = { node, damaged: false };
  const { context } = node;
  const make = context.createAnalyser;
  const began = clock.now;
  context.createAnalyser = () => {
    const made = make();
    made.getFloatTimeDomainData = (out: Float32Array) => {
      const newest = Math.round((clock.now - began) * 48) - out.length;
      for (let at = 0; at < out.length; at += 1) out[at] = state.damaged ? (at % 3 ? Number.NaN : Number.NEGATIVE_INFINITY) : band[newest + at] ?? 0;
    };
    return made;
  };
  return state;
}

/** The characters a tracker's screen writes that its font does not have. */
const missing = new Set<string>();
const write = Surface.prototype.text;
Surface.prototype.text = function text(font, x, y, words, ...rest) {
  for (const char of words) if (char !== " " && !font.glyphs.has(char)) missing.add(char);
  return write.call(this, font, x, y, words, ...rest);
};

for (const preset of retroPresets()) {
  test(`${preset.id} draws the music, writes with letters it has, and survives a damaged file`, async () => {
    missing.clear();
    const scene = await (await preset.load())();
    const source = player();
    const feed = new RetroAudioFeed(source.node as never);
    // Cthugha-4-Winamp spells a title before anything else.
    const name = preset.group === "c4w" ? "" : "Zażółć 1/2";
    scene.resize?.(400, 300);
    const image = { width: 0, height: 0, data: new Uint8ClampedArray(0) };
    let shown = Buffer.alloc(0);
    let changes = 0;
    let colours = 0;
    for (let frame = 0; frame < FRAMES; frame += 1) {
      source.damaged = frame >= 8 && frame < 11;
      await clock.step(100);
      feed.update(0.1);
      if (frame === 16) assert.ok(feed.analysis.spectrum.every(Number.isFinite) && Math.max(...feed.analysis.spectrum) > 0, "it hears again");
      if (image.width !== scene.width || image.height !== scene.height) {
        Object.assign(image, { width: scene.width, height: scene.height, data: new Uint8ClampedArray(scene.width * scene.height * 4) });
      }
      scene.render({ audio: feed.analysis, track: { title: name, name, artist: "", position: frame / 10, duration: 180 }, time: frame / 10, dt: 0.1 } as never, image);
      if (!shown.equals(Buffer.from(image.data.buffer))) changes += 1;
      shown = Buffer.from(image.data);
      if (frame === 18) colours = new Set(new Uint32Array(image.data.buffer)).size;
    }
    scene.dispose?.();
    assert.ok(colours >= 2, `a picture of ${colours} colours`);
    assert.ok(changes >= 5, `it changed ${changes} times in ${FRAMES} frames`);
    assert.deepEqual([...missing], []);
  });
}
