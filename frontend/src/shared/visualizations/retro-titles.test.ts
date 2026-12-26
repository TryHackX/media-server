import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { clock, fakeAnalyser, forget } from "../../../scripts/test-fakes.mjs";
import type { RetroScene, RetroTrack } from "./retro/types";

const { RetroAudioFeed } = await import("./retro/audio.ts");
const { retroPresets } = await import("./retro/catalog.ts");
const { createCredits } = await import("./retro/credits.ts");
const { createCthugha4Winamp } = await import("./retro/cthugha4winamp/scene.ts");

beforeEach(() => { forget(); });

const trackers = retroPresets().filter((preset) => preset.group === "trackers");
/** These two programs had no place for a song's name. */
const NAMELESS = ["tracker-sidmon1", "tracker-jch"];

const track = (name: string, artist = "", position = 1): RetroTrack => ({ title: [name, artist].filter(Boolean).join(" — "), name, artist, position, duration: 200 });

/** A scene's picture after `seconds` of the same music with that track. */
async function picture(scene: RetroScene, playing: RetroTrack, seconds = 0.2): Promise<string> {
  const feed = new RetroAudioFeed(fakeAnalyser() as never);
  scene.resize?.(400, 300);
  let image = { width: 0, height: 0, data: new Uint8ClampedArray(0) };
  for (let time = 0; time < seconds; time += 1 / 30) {
    await clock.step(1000 / 30);
    feed.update(1 / 30);
    if (image.width !== scene.width || image.height !== scene.height) image = { width: scene.width, height: scene.height, data: new Uint8ClampedArray(scene.width * scene.height * 4) };
    scene.render({ audio: feed.analysis, track: { ...playing, position: playing.position + time }, time, dt: 1 / 30 }, image);
  }
  return Buffer.from(image.data.buffer).toString("latin1");
}

/** What a tracker screen looks like with a track, always from the same moment. */
async function screen(id: string, playing: RetroTrack): Promise<string> {
  forget();
  clock.now = 1000;
  const scene = await (await trackers.find((preset) => preset.id === id)!.load())();
  return picture(scene, playing);
}

test("every tracker shows the name of the track, in whatever alphabet it is", async () => {
  for (const { id } of trackers) {
    const nothing = await screen(id, track(""));
    assert.equal(await screen(id, track("")), nothing, `${id}: the same track, the same screen`);
    for (const name of ["Metallica - One", "Кино", "東京"]) {
      const shows = (await screen(id, track(name))) !== nothing;
      assert.equal(shows, !NAMELESS.includes(id), `${id}: ${name}`);
    }
  }
});

test("a dash inside the title is no end of it", async () => {
  for (const id of ["tracker-soundmonitor", "tracker-arkos"]) {
    const whole = trackers.find((preset) => preset.id.startsWith(id))!.id;
    assert.notEqual(await screen(whole, track("Metallica - One")), await screen(whole, track("Metallica")), whole);
  }
});

const intro = (scene: { describe(): string }): boolean => scene.describe().includes("(intro)");

test("Cthugha-4-Winamp spells the title when a track begins, not when it is opened in the middle of one", async () => {
  const middle = createCthugha4Winamp({ seed: 5 } as never);
  await picture(middle, track("Long Evening Song", "Somebody", 150), 0.5);
  assert.equal(intro(middle), false);
  const beginning = createCthugha4Winamp({ seed: 5 } as never);
  await picture(beginning, track("Long Evening Song", "Somebody", 0), 0.5);
  assert.equal(intro(beginning), true);
  await picture(beginning, track("Long Evening Song", "Somebody", 0), 8.2);
  assert.equal(intro(beginning), false, "and is done in eight seconds");
});

test("a title without a letter to turn leaves none of the last one's", async () => {
  const scene = createCthugha4Winamp({ seed: 5 } as never);
  await picture(scene, track("Ab", "", 0), 0.5);
  assert.equal(intro(scene), true);
  await picture(scene, track("東京", "", 0), 0.2);
  assert.equal(intro(scene), false);
});

test("the credits go on where they stopped, so that everybody is seen in Auto too", async () => {
  const first = createCredits();
  const top = await picture(createCredits(), track(""), 0.05);
  await picture(first, track(""), 30);
  const next = await picture(createCredits(), track(""), 0.05);
  assert.notEqual(next, top);
});
