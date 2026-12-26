import assert from "node:assert/strict";
import { test } from "node:test";

import { NewFrames } from "./new-frames.ts";

function video(tells: boolean) {
  const waiting: (() => void)[] = [];
  const element = {
    readyState: 4, videoWidth: 640, currentTime: 0,
    ...(tells ? { requestVideoFrameCallback: (run: () => void) => waiting.push(run) } : {})
  };
  return { element, frame: () => { for (const run of waiting.splice(0)) run(); } };
}

test("each frame of a video is taken once, whatever the screen's speed", () => {
  const { element, frame } = video(true);
  const frames = new NewFrames(element as never);
  const taken = (times: number): number => Array.from({ length: times }, () => frames.take()).filter(Boolean).length;
  assert.equal(taken(6), 1, "the one it starts with");
  frame();
  element.currentTime = 0.04;
  assert.equal(taken(6), 1);
  frame();
  frame();
  assert.equal(taken(6), 1);
});

test("a browser that does not tell of frames goes by the position; a video still loading has none", () => {
  const { element } = video(false);
  const frames = new NewFrames(element as never);
  assert.deepEqual([frames.take(), frames.take()], [true, false]);
  element.currentTime = 1;
  assert.deepEqual([frames.take(), frames.take()], [true, false]);
  element.currentTime = 2;
  element.readyState = 1;
  assert.equal(frames.take(), false);
  element.readyState = 4;
  assert.equal(frames.take(), true);
});
