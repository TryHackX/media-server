import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { clock, fakeAnalyser, FakeCanvas, FakeNode, forget, play, settled } from "../../../scripts/test-fakes.mjs";
import { stub } from "../../../scripts/test-hooks.mjs";
import type { ExternalVisualizer } from "./types";

stub(new URL("../toast.ts", import.meta.url), { showToast: () => undefined });

/** How long a video takes to come, in the page's milliseconds. */
let slow = 0;
const videos: FakeVideo[] = [];
class FakeVideo extends FakeNode {
  paused = true;
  readyState = 4;
  videoWidth = 640;
  videoHeight = 360;
  currentTime = 0;
  constructor() {
    super("video");
    videos.push(this);
  }
  set src(_url: string) { window.setTimeout(() => this.dispatchEvent(new Event("loadeddata")), slow); }
  async play(): Promise<void> { this.paused = false; }
  pause(): void { this.paused = true; }
  load(): void { /* nothing to free */ }
}
const { createElement } = document;
document.createElement = ((tag: string) => (tag === "video" ? new FakeVideo() : createElement(tag))) as never;
/** The cover in the player's dock. */
let cover: { src: string; currentSrc: string } | null = null;
document.querySelector = (() => cover) as never;

const { fablePreset, fablePresetIds } = await import("./fable/catalog.ts");
const { createInternal } = await import("./internal.ts");
const { VideoTexture } = await import("./shaders/textures.ts");
const PICTURED = fablePresetIds().find((id) => fablePreset(id)?.entry.usesSource)!;

beforeEach(() => {
  forget();
  slow = 0;
  videos.length = 0;
  cover = null;
});

async function open(): Promise<ExternalVisualizer> {
  const internal = await createInternal(fakeAnalyser() as never, { preset: PICTURED });
  internal.resize(800, 400);
  await play(internal, 300);
  await settled(60);
  await play(internal, 2000);
  assert.equal(internal.current(), PICTURED);
  return internal;
}
const within = (internal: ExternalVisualizer, selector: string): FakeNode => (internal.canvas as unknown as FakeNode).querySelector(selector)!;
const says = (internal: ExternalVisualizer): string => within(internal, ".fable-overlay").textContent;
const glOf = (internal: ExternalVisualizer) => ((internal.canvas as unknown as FakeNode).querySelectorAll("canvas") as unknown as FakeCanvas[]).find((canvas) => canvas.gl)!.gl!;

/** Back to the cover, which the next visit would otherwise not start with, and closed. */
function close(internal: ExternalVisualizer): void {
  within(internal, ".fable-overlay__round")?.click();
  internal.destroy();
}

/** Picks a file with the button over the picture. */
function pick(internal: ExternalVisualizer, type: string): void {
  const input = within(internal, "input") as FakeNode & { files: Blob[] };
  input.files = [new Blob(["x"], { type })];
  input.dispatchEvent(new Event("change"));
}

test("the listener's video plays only while it can be seen", async () => {
  const internal = await open();
  pick(internal, "video/mp4");
  await play(internal, 200);
  const [video] = videos;
  assert.equal(video!.paused, false);
  internal.pause!();
  assert.equal(video!.paused, true, "the panel closed or the tab hidden");
  await play(internal, 50);
  assert.equal(video!.paused, false, "open again");
  internal.choose("snow-spectrum");
  await play(internal, 3000);
  assert.deepEqual([internal.current(), video!.paused], ["snow-spectrum", true]);
  internal.choose(PICTURED);
  await play(internal, 3000);
  assert.deepEqual([internal.current(), video!.paused], [PICTURED, false]);
  close(internal);
});

test("a track that changes while a file is on its way does not make the file unreadable", async () => {
  const internal = await open();
  slow = 3000;
  pick(internal, "video/mp4");
  await play(internal, 500);
  cover = { src: "/covers/next.jpg", currentSrc: "/covers/next.jpg" };
  await play(internal, 4000);
  assert.match(says(internal), /Zmień obraz lub wideo/);
  assert.equal(videos[0]!.paused, false);
  close(internal);
});

test("a file picked after another is no failure of the first", async () => {
  const internal = await open();
  slow = 3000;
  pick(internal, "video/mp4");
  await play(internal, 100);
  slow = 0;
  pick(internal, "video/mp4");
  await play(internal, 100);
  assert.match(says(internal), /Zmień obraz lub wideo/);
  await play(internal, 4000);
  assert.match(says(internal), /Zmień obraz lub wideo/);
  assert.deepEqual([videos[0]!.paused, videos[1]!.paused], [true, false]);
  close(internal);
});

test("a picture wider than the card takes is made smaller, and one it still refuses is said to be unreadable", async () => {
  const internal = await open();
  const gl = glOf(internal);
  const limit = 16; // what the test page's card answers
  const sent: number[] = [];
  const errors: number[] = [];
  let refuses = false;
  gl.getError = () => errors.shift() ?? 0;
  gl.texImage2D = (...args: unknown[]) => {
    const picture = args.at(-1) as { width?: number } | null;
    if (picture && typeof picture === "object" && picture.width) sent.push(picture.width);
    if (refuses) errors.push(0x0505);
  };
  const { Image } = globalThis;
  globalThis.Image = class extends (Image as unknown as typeof FakeNode) {
    naturalWidth = 17_000;
    naturalHeight = 400;
    async decode(): Promise<void> { /* at once */ }
  } as never;
  try {
    pick(internal, "image/jpeg");
    await play(internal, 200);
    assert.deepEqual([sent.at(-1), says(internal)], [limit, "Zmień obraz lub wideo"]);
    refuses = true;
    pick(internal, "image/jpeg");
    await play(internal, 200);
    assert.match(says(internal), /Tego pliku nie da się wyświetlić/);
  } finally {
    globalThis.Image = Image;
  }
  close(internal);
});

test("a shader's video rests with the panel, and only its new frames go to the card", async () => {
  const gl = new FakeCanvas().getContext("webgl2") as unknown as WebGL2RenderingContext;
  const texture = new VideoTexture(gl, "/shaders/film.mp4");
  const video = videos.at(-1)!;
  const { state } = gl as unknown as { state: { uploads: number } };
  assert.equal(video.paused, false);
  texture.update();
  const uploads = state.uploads;
  for (let frame = 0; frame < 6; frame += 1) texture.update();
  assert.equal(state.uploads, uploads);
  video.currentTime = 0.04;
  texture.update();
  assert.equal(state.uploads, uploads + 1);
  texture.pause();
  assert.equal(video.paused, true);
  await clock.pass(100);
  texture.update();
  assert.equal(video.paused, false);
  texture.destroy();
});
