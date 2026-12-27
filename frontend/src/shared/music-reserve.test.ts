import assert from "node:assert/strict";
import { test } from "node:test";

import { loadedAhead, loadedToEnd } from "./loaded.ts";
import { MOST_RESERVE_MB, MusicReserve, RESERVE_MINUTES, chosenReserve, reserveMegabytes, reserveMinutes } from "./music-reserve.ts";

Object.assign(globalThis, { window: globalThis });

const media = (currentTime: number, duration: number, ...ranges: [number, number][]) => ({
  currentTime, duration, paused: false,
  buffered: { length: ranges.length, start: (at: number) => ranges[at]![0], end: (at: number) => ranges[at]![1] }
}) as unknown as HTMLMediaElement;
const connection = (facts: { type?: string; saveData?: boolean }) => Object.assign(new EventTarget(), facts);

test("the account's choice holds, three minutes for whoever made none, and one on a mobile network", () => {
  for (const minutes of RESERVE_MINUTES) assert.equal(chosenReserve({ music_reserve: minutes }), minutes);
  for (const unknown of [undefined, 7, -1]) assert.equal(chosenReserve({ music_reserve: unknown }), 3);
  assert.equal(chosenReserve(undefined), 3);
  assert.equal(reserveMinutes({ music_reserve: 10 }, connection({ type: "wifi", saveData: false })), 10);
  assert.equal(reserveMinutes({ music_reserve: 10 }, connection({})), 10);
  for (const saving of [{ type: "cellular" }, { saveData: true }, { type: "wifi", saveData: true }]) {
    for (const minutes of RESERVE_MINUTES) assert.equal(reserveMinutes({ music_reserve: minutes }, connection(saving)), 1);
  }
});

test("what the minutes come to is said in megabytes, and never above the ceiling", () => {
  assert.deepEqual(RESERVE_MINUTES.map(reserveMegabytes), [{ mp3: 2, flac: 7 }, { mp3: 7, flac: 20 }, { mp3: 24, flac: MOST_RESERVE_MB }, { mp3: 0, flac: 0 }]);
});

test("the address says how long the recording is, also when nobody has measured it", () => {
  const reserve = new MusicReserve(media(0, 0), () => 3);
  const open = (item: object, playing = true): string => reserve.open("/t/v1/files/x", item as never, playing);
  assert.equal(open({ duration_ms: 10_801_486 }), "/t/v1/files/x?reserve=180&length=10801.5&playing=1");
  assert.equal(open({ duration_ms: 1000 }, false), "/t/v1/files/x?reserve=180&length=1.0&playing=0");
  assert.equal(open({ duration_ms: null, size_bytes: 1_000_000, bitrate: 80_000 }), "/t/v1/files/x?reserve=180&length=100.0&playing=1");
  assert.equal(open({ duration_ms: null, size_bytes: 4_000_000, bitrate: null }), "/t/v1/files/x?reserve=180&length=100.0&playing=1");
  assert.equal(open({ duration_ms: null, size_bytes: null, bitrate: null }), "/t/v1/files/x");
  assert.equal(new MusicReserve(media(0, 0), () => 0).open("/t/v1/files/x", { duration_ms: 1000 } as never, true), "/t/v1/files/x");
});

test("what is loaded in front of the playhead, whatever else is loaded elsewhere", () => {
  assert.equal(loadedAhead(media(10, 600)), null);
  assert.equal(loadedAhead(media(10, 600, [0, 75])), 65);
  assert.equal(loadedAhead(media(300, 600, [0, 75], [299, 330])), 30);
  assert.equal(loadedAhead(media(200, 600, [0, 75], [299, 330])), 0);
  assert.equal(loadedToEnd(media(590, 600, [0, 75], [500, 599.5])), true);
  assert.equal(loadedToEnd(media(10, 600, [0, 75], [500, 600])), false);
  assert.equal(loadedToEnd(media(590, 600)), false);
});
