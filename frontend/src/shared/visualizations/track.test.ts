import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { FakeNode, forget } from "../../../scripts/test-fakes.mjs";

const { trackCover } = await import("./track.ts");

const query = document.querySelector;
let image: FakeNode | null = null;
/** The dock's picture of a track: its address, whether it has come, and how wide it is. */
const dock = (src: string, complete: boolean, naturalWidth: number): void => { image = Object.assign(new FakeNode("img"), { src, complete, naturalWidth }); };
beforeEach(() => {
  forget();
  image = null;
  document.querySelector = ((selector: string) => (selector.includes("audio-dock__artwork") ? image : null)) as never;
});
process.on("exit", () => { document.querySelector = query; });

test("a track's cover is the dock's picture once it has come, and none when the server had none", () => {
  dock("/preview?id=1", true, 300);
  assert.equal(trackCover(), "/preview?id=1");
  dock("/preview?id=2", true, 0);
  assert.equal(trackCover(), null);
  dock("/preview?id=3", false, 0);
  assert.equal(trackCover(), undefined, "not known yet");
});

test("without a dock the media session's cover will do", () => {
  const session = { artwork: [{ src: "/session.png" }] };
  Object.assign(navigator, { mediaSession: { metadata: session } });
  assert.equal(trackCover(), "/session.png");
  Object.assign(navigator, { mediaSession: { metadata: null } });
  assert.equal(trackCover(), null);
  delete (navigator as { mediaSession?: unknown }).mediaSession;
});
