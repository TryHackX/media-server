import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { clock, FakeNode, forget, settled } from "../../../scripts/test-fakes.mjs";
import type { CompatibleTrack } from "./tracks.ts";

const { FilmSubtitles } = await import("./subtitles.ts");

const TEXT = "WEBVTT\n\n00:01.000 --> 00:02.000\nHej";
const tracks: CompatibleTrack[] = [
  { index: 0, stream_index: 2, language: "pol", codec: "srt" },
  { index: 1, stream_index: 3, language: "eng", codec: "pgs", image: true }
];
const answered = (body: unknown, status = 200): Response =>
  ({ ok: status === 200, status, text: async () => String(body), json: async () => body }) as unknown as Response;

let frame: FakeNode, video: HTMLVideoElement, second = 0, said: string[] = [], asked: string[] = [], renewed = 0;
let ask: (address: string) => Promise<Response> = async () => answered(TEXT);
const shown = (): string[] => [...(video as unknown as FakeNode).children].map((track) => (track as unknown as HTMLTrackElement).label);

function subtitles(): InstanceType<typeof FilmSubtitles> {
  return new FilmSubtitles({
    frame: () => frame as unknown as HTMLElement,
    track: (index) => tracks.find((track) => track.index === index),
    source: () => `/v1/stereo/film?ticket=${renewed}`,
    offset: () => 60,
    position: () => second,
    ask: async (address) => {
      const url = address("https://example.test/v1/stereo/film?ticket=1");
      asked.push(url);
      return ask(url);
    },
    renew: async () => { renewed += 1; },
    say: (state, message) => { said.push(`${state}: ${message}`); },
    ready: () => { said.push("ready"); }
  });
}

beforeEach(() => {
  forget();
  Object.assign(window, { location: new URL("https://example.test/movies/") });
  frame = new FakeNode();
  video = Object.assign(new FakeNode("video"), { textTracks: [] }) as unknown as HTMLVideoElement;
  [second, said, asked, renewed, ask] = [0, [], [], 0, async () => answered(TEXT)];
});

test("the chosen track is asked for from the second the stream begins at, and is taken down with the choice", async () => {
  const film = subtitles();
  film.chosen = 0;
  await film.show(video);
  assert.match(asked[0]!, /\/v1\/subtitles\/film\?subtitle_track=0&start_seconds=60\.000$/);
  assert.deepEqual(shown(), ["Polski · SRT"]);
  film.chosen = -1;
  await film.show(video);
  assert.deepEqual([shown(), asked.length], [[], 1]);
});

test("subtitles that come after another choice are not shown any more", async () => {
  let come = (_: Response): void => undefined;
  ask = () => new Promise((resolve) => { come = resolve; });
  const film = subtitles();
  film.chosen = 0;
  const first = film.show(video);
  await settled();
  film.chosen = -1;
  await film.show(video);
  come(answered(TEXT));
  await first;
  assert.deepEqual([shown(), said.filter((word) => word.startsWith("error"))], [[], []]);
});

test("an answer that is not subtitles is said to have failed", async () => {
  ask = async () => answered("<html>");
  const film = subtitles();
  film.chosen = 0;
  await film.show(video);
  assert.deepEqual([shown(), said.at(-1)], [[], "error: Nie udało się wczytać wybranych napisów."]);
});

test("pictures still being made are asked for again, then shown at their time and taken down after it", async () => {
  ask = async () => asked.length === 1 ? answered({}, 202) : answered({ cues: [{ start: 10, end: 12, frame: "a" }, { start: 15, end: 16, frame: "b" }] });
  const film = subtitles();
  film.chosen = 1;
  await film.show(video);
  assert.equal(frame.children.length, 0);
  await clock.step(4000);
  const picture = frame.children[0] as unknown as HTMLImageElement;
  assert.equal(picture.classList.contains("is-visible"), false);
  second = 11;
  await clock.step(200);
  assert.match(picture.src, /subtitle_track=1&frame=a$/);
  assert.equal(picture.classList.contains("is-visible"), true);
  second = 13;
  await clock.step(200);
  assert.equal(picture.classList.contains("is-visible"), false);
  film.clear(video);
  assert.equal(frame.children.length, 0);
});

test("a picture whose ticket ran out is fetched with a new one, and a second fault in a row is said", async () => {
  ask = async () => answered({ cues: [{ start: 0, end: 90, frame: "a" }] });
  const film = subtitles();
  film.chosen = 1;
  await film.show(video);
  const picture = frame.children[0] as unknown as HTMLImageElement;
  picture.dispatchEvent(new Event("error"));
  await settled(5);
  assert.equal(renewed, 1);
  picture.dispatchEvent(new Event("error"));
  await settled(5);
  assert.deepEqual([renewed, said.at(-1)], [1, "error: Nie udało się wczytać wybranych napisów."]);
});
