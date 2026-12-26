import assert from "node:assert/strict";
import { test } from "node:test";

import "../../../scripts/test-fakes.mjs";
import type { MediaItem, MediaProbeDetails } from "../types.ts";

const { technicalDetails } = await import("./technical-details.ts");
const { compatibleTrackLabel, subtitleNote } = await import("./tracks.ts");

/** The rows as they are read: the label, then what stands beside it; those behind "the rest" on their own. */
function rows(probe: Partial<MediaProbeDetails>, item: Partial<MediaItem> = {}): { open: Record<string, string>; rest: Record<string, string> } {
  const panel = technicalDetails({ probe, relative_path: "Filmy/plik.mkv", ...item } as MediaItem)!;
  const read = (grid: Element | null): Record<string, string> =>
    Object.fromEntries([...grid?.children ?? []].map(({ children: [label, facts] }) => [label!.textContent, facts!.textContent]));
  const more = panel.querySelector("details");
  return { open: read([...panel.children].find(({ tagName }) => tagName === "DL") ?? null), rest: read(more?.querySelector("dl") ?? null) };
}

test("a file nobody has read yet has no details, and one that was says what the picture is", () => {
  assert.equal(technicalDetails({ probe: null } as unknown as MediaItem), null);
  const { open } = rows({ video_codec: "hevc", bit_depth: 10, frame_rate: 24 }, { video_width: 3840, video_height: 1600, duration_ms: 3_600_000, size_bytes: 4_500_000_000 });
  assert.equal(open["Obraz"], "3840×1600 · 4K · 2.39:1 · HEVC · 10 bit · 24 kl/s");
  assert.match(open["Plik"]!, /~10\.0 Mb\/s/);
});

test("of a dozen dubs the household's languages stand open, and the others are counted and folded away", () => {
  const { open, rest } = rows({ audio_tracks: [
    { language: "ger", codec: "ac3", channels: 6 }, { language: "pol", codec: "ac3", channels: 6 }, { language: "fre", codec: "aac", channels: 2 }
  ] });
  assert.equal(open["Dźwięk 2"], "Polski · AC3 · 5.1 · 6 kanałów");
  assert.equal(open["Dźwięk — pozostałe"], "2 ścieżki · Niemiecki · Francuski");
  assert.deepEqual([rest["Dźwięk 1"], rest["Dźwięk 3"]], ["Niemiecki · AC3 · 5.1 · 6 kanałów", "Francuski · AAC · stereo · 2 kanały"]);
});

test("subtitles are one line: how many, and each language once", () => {
  const { open, rest } = rows({ subtitle_tracks: [{ language: "pol" }, { language: "pol", forced: true }, { language: "eng" }, { language: "rus" }, { language: "xyz" }] });
  assert.equal(open["Napisy"], "5 ścieżek · Polski · Angielski · Rosyjski · XYZ");
  assert.equal(rest["Napisy 2"], "Polski · wymuszone");
});

test("a track in the list of choices starts with its language, and an unrecognised one with what its name said", () => {
  const track = { index: 0, stream_index: 0, language: "pol", codec: "eac3", channel_layout: "5.1", bitrate_kbps: 640, default: true };
  assert.equal(compatibleTrackLabel(track, "Ścieżka 1"), "Polski · EAC3 5.1 · 640 kb/s · domyślna");
  assert.equal(compatibleTrackLabel({ index: 1, stream_index: 1, language: "und", codec: "", title: "komentarz" }, "Napisy 2"), "Nieznany język · komentarz");
  assert.equal(compatibleTrackLabel({ index: 1, stream_index: 1, language: "und", codec: "" }, "Napisy 2"), "Napisy 2");
});

test("the note under the lists says only what is true of this film", () => {
  const plain = { index: 0, stream_index: 0, language: "pol", codec: "srt" };
  assert.doesNotMatch(subtitleNote([plain]), /srt|PGS/);
  assert.match(subtitleNote([{ ...plain, source: "external" }]), /\.srt/);
  assert.match(subtitleNote([{ ...plain, image: true }]), /PGS/);
});
