import assert from "node:assert/strict";
import test from "node:test";

import { positionState, SystemMedia } from "./media-session.ts";

test("a track that has a length reports where it is, at its own speed", () => {
  assert.deepEqual(positionState({ duration: 240, playbackRate: 1, currentTime: 61.5 }), { duration: 240, playbackRate: 1, position: 61.5 });
  assert.deepEqual(positionState({ duration: 240, playbackRate: 1.25, currentTime: 0 }), { duration: 240, playbackRate: 1.25, position: 0 });
});

test("nothing is reported before the length is known", () => {
  assert.equal(positionState({ duration: Number.NaN, playbackRate: 1, currentTime: 3 }), null);
  assert.equal(positionState({ duration: 0, playbackRate: 1, currentTime: 0 }), null);
  assert.equal(positionState({ duration: Number.POSITIVE_INFINITY, playbackRate: 1, currentTime: 9 }), null);
});

test("a position past the end, before the start or unknown is brought inside the track", () => {
  assert.equal(positionState({ duration: 100, playbackRate: 1, currentTime: 100.4 })?.position, 100);
  assert.equal(positionState({ duration: 100, playbackRate: 1, currentTime: -2 })?.position, 0);
  assert.equal(positionState({ duration: 100, playbackRate: 1, currentTime: Number.NaN })?.position, 0);
});

test("a speed the system would refuse is told as normal speed", () => {
  assert.equal(positionState({ duration: 100, playbackRate: 0, currentTime: 5 })?.playbackRate, 1);
  assert.equal(positionState({ duration: 100, playbackRate: Number.NaN, currentTime: 5 })?.playbackRate, 1);
});

test("the system's buttons reach the film while it is open, and the music again after it", () => {
  const handlers = new Map<string, ((details: object) => void) | null>();
  const session = {
    metadata: null as { title: string } | null,
    playbackState: "none",
    position: undefined as { position: number } | undefined,
    setActionHandler: (action: string, handler: ((details: object) => void) | null) => { handlers.set(action, handler); },
    setPositionState: (state?: { position: number }) => { session.position = state; }
  };
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { mediaSession: session } });
  (globalThis as { MediaMetadata?: unknown }).MediaMetadata = class { constructor(data: object) { Object.assign(this, data); } };
  const heard: string[] = [];
  const controls = (name: string) => ({
    play: () => heard.push(`${name} play`),
    pause: () => heard.push(`${name} pause`),
    seekTo: (seconds: number) => heard.push(`${name} to ${seconds}`)
  });
  const music = new SystemMedia({ ...controls("music"), previous: () => heard.push("previous"), next: () => heard.push("next") });
  music.describe({ title: "Utwór" }, "/okladka");
  music.setPlaying(false);
  music.setPosition({ duration: 200, playbackRate: 1, currentTime: 50 });
  assert.deepEqual([session.metadata?.title, session.playbackState, session.position?.position], ["Utwór", "paused", 50]);

  const film = new SystemMedia({ ...controls("film"), seekBy: (seconds: number) => heard.push(`film by ${seconds}`) });
  assert.deepEqual([session.metadata, session.playbackState, session.position], [null, "none", undefined]);
  film.describe({ title: "Film" }, "/kadr");
  film.setPlaying(true);
  music.setPlaying(false);
  music.describe({ title: "Następny" }, "/okladka");
  assert.deepEqual([session.metadata?.title, session.playbackState], ["Film", "playing"]);
  handlers.get("pause")!({});
  handlers.get("seekbackward")!({});
  handlers.get("seekto")!({ seekTime: 90 });
  assert.equal(handlers.get("nexttrack"), null);
  assert.deepEqual(heard.splice(0), ["film pause", "film by -10", "film to 90"]);

  film.release();
  film.setPlaying(false);
  assert.deepEqual([session.metadata?.title, session.playbackState, session.position?.position], ["Następny", "paused", 50]);
  handlers.get("play")!({});
  handlers.get("nexttrack")!({});
  assert.equal(handlers.get("seekbackward"), null);
  assert.deepEqual(heard, ["music play", "next"]);
});
