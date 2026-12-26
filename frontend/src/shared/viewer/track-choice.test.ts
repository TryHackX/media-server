import assert from "node:assert/strict";
import { test } from "node:test";

import { shiftedStart } from "./addresses.ts";
import { shiftOf, startingTracks, wordsOf, type RememberedTracks } from "./track-choice.ts";
import type { CompatibleTrack } from "./tracks.ts";

const tracks = (...given: (Partial<CompatibleTrack> | string)[]): CompatibleTrack[] => given.map((track, index) => ({
  index, stream_index: index, codec: "ac3", language: "pol", ...(typeof track === "string" ? { language: track } : track)
}));
const nothing: RememberedTracks = { audio: null, subtitles: null };
const starts = (audio: CompatibleTrack[], subtitles: CompatibleTrack[], remembered: Partial<RememberedTracks> = {}, languages = { audio: "", subtitles: "" }): [number, number] => {
  const chosen = startingTracks({ duration_seconds: 60, audio_tracks: audio, subtitle_tracks: subtitles }, { ...nothing, ...remembered }, languages);
  return [chosen.audio, chosen.subtitles];
};

test("a film nobody chose anything for starts as its file says: the first sound, no subtitles", () => {
  assert.deepEqual(starts(tracks("eng", "pol"), tracks("pol")), [0, -1]);
  assert.deepEqual(starts([], []), [0, -1]);
});

test("the next episode finds the same sound by its words, wherever the file has it", () => {
  const audio = wordsOf(tracks({ title: "Lektor", channel_layout: "stereo" })[0]!);
  assert.deepEqual(starts(tracks("eng", { title: "Dubbing", channel_layout: "5.1" }, { title: "Lektor PL", channel_layout: "5.1" }), [], { audio }), [2, -1]);
  // Written another way, it is still the same language.
  assert.deepEqual(starts(tracks("en", "pl"), [], { audio }), [1, -1]);
  assert.deepEqual(starts(tracks("eng", "ger"), [], { audio }), [0, -1]);
});

test("whole subtitles and those for foreign lines only are never taken for each other", () => {
  const [whole, forced] = tracks({}, { forced: true }).map(wordsOf) as [RememberedTracks["subtitles"], RememberedTracks["subtitles"]];
  assert.deepEqual(starts(tracks("eng"), tracks({ forced: true }, {}), { subtitles: whole }), [0, 1]);
  assert.deepEqual(starts(tracks("eng"), tracks({ forced: true }), { subtitles: whole }), [0, -1]);
  assert.deepEqual(starts(tracks("eng"), tracks({}), { subtitles: forced }), [0, -1]);
});

test("the account's language gives subtitles to a foreign film, and to its own only what is foreign in it", () => {
  const polish = { audio: "", subtitles: "pol" };
  const subtitles = tracks("eng", { image: true }, {}, { forced: true });
  assert.deepEqual(starts(tracks("eng"), subtitles, {}, polish), [0, 2]);
  assert.deepEqual(starts(tracks("pol"), subtitles, {}, polish), [0, 3]);
  assert.deepEqual(starts(tracks("pol"), tracks("pol"), {}, polish), [0, -1]);
  assert.deepEqual(starts(tracks("eng", { title: "Komentarz reżysera" }, { title: "Lektor" }), subtitles, {}, { audio: "pol", subtitles: "pol" }), [2, 3]);
});

test("subtitles turned off in a series stay off, whatever the account's language", () => {
  assert.deepEqual(starts(tracks("eng"), tracks("pol"), { subtitles: { off: true } }, { audio: "", subtitles: "pol" }), [0, -1]);
});

test("subtitles moved in one film are found again by their words, and asked for from the right second", () => {
  const track = { index: 3, language: "pol", codec: "subrip", title: "Forced", forced: true } as CompatibleTrack;
  const shifts = [{ ...wordsOf(track), forced: false, shift_ms: 9000 }, { ...wordsOf(track), shift_ms: -1500 }];
  assert.equal(shiftOf(shifts, track), -1.5);
  assert.equal(shiftOf(shifts, { ...track, language: "eng" }), 0);
  assert.equal(shiftOf(shifts, undefined), 0);
  // A stream from the hundredth second: what is to come two seconds later is asked for from two seconds before.
  assert.deepEqual(shiftedStart(100, 2), { start: 98, late: 0 });
  assert.deepEqual(shiftedStart(100, -2), { start: 102, late: 0 });
  assert.deepEqual(shiftedStart(0, 2), { start: 0, late: 2 });
  assert.deepEqual(shiftedStart(1, 2.5), { start: 0, late: 1.5 });
  assert.deepEqual(shiftedStart(0, -2), { start: 2, late: 0 });
});
