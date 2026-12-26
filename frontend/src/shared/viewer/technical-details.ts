import { el } from "../dom";
import { formatBytes, formatClock } from "../format";
import { icon } from "../icons";
import { t, tn } from "../i18n";
import { resolutionBadge } from "../library-labels";
import { containerLabel } from "../media-labels";
import type { MediaItem, MediaProbeDetails, MediaProbeTrack } from "../types";
import { channelLayout, kilobits, languageName } from "./tracks";

/** Languages a Polish household picks from first; the rest fold away. */
const PRIMARY_LANGUAGES = ["pol", "pl", "eng", "en"];

type Fact = string | null | undefined | false;

function row(label: string, facts: Fact[], className = "viewer__technical-row"): HTMLElement | null {
  const known = facts.filter(Boolean);
  return known.length === 0 ? null : el("div", { className }, el("dt", { text: label }), el("dd", { text: known.join(" · ") }));
}

const trackCount = (count: number): string => tn(count, { one: "{count} ścieżka", few: "{count} ścieżki", many: "{count} ścieżek" });
const channelCount = (count: number): string => tn(count, { one: "{count} kanał", few: "{count} kanały", many: "{count} kanałów" });
const megabits = (bits?: number): Fact => typeof bits === "number" && bits > 0 && `${(bits / 1_000_000).toFixed(1)} Mb/s`;
const languages = (tracks: MediaProbeTrack[]): string[] => [...new Set(tracks.flatMap(({ language }) => language ? [languageName(language)] : []))];

/** What the catalogue knows about the file, from the ffprobe pass. */
export function technicalDetails(item: MediaItem): HTMLElement | null {
  const probe = item.probe;
  if (!probe) return null;
  const seconds = (item.duration_ms ?? 0) / 1000;
  const sound = splitTracks(probe.audio_tracks, soundFallback(probe), t("Dźwięk"), true);
  const subtitles = splitTracks(probe.subtitle_tracks, subtitleFallback(probe), t("Napisy"), false);
  const open = [
    row(t("Plik"), [
      containerLabel(probe.container, item.file_extension),
      item.size_bytes ? formatBytes(item.size_bytes) : null,
      seconds > 0 ? formatClock(seconds) : null,
      // The declared bitrate when the file carries one, otherwise the honest average from size and length.
      megabits(probe.bitrate) || averageBitrate(item.size_bytes, seconds),
      item.mime_type
    ]),
    row(t("Obraz"), [
      item.video_width && item.video_height ? `${item.video_width}×${item.video_height}` : null,
      resolutionBadge(item),
      aspectRatio(item),
      probe.video_codec?.toUpperCase(),
      probe.video_profile,
      probe.bit_depth ? `${probe.bit_depth} bit` : null,
      probe.pixel_format,
      probe.color_space,
      item.is_hdr ? `HDR${probe.color_transfer ? ` (${probe.color_transfer})` : ""}` : null,
      probe.frame_rate ? `${probe.frame_rate} ${t("kl/s")}` : null,
      // The picture's own rate; the file's total is on the row above.
      megabits(probe.video_bitrate)
    ]),
    ...sound.open,
    ...subtitles.open
  ];
  const rest = [
    ...sound.rest,
    ...subtitles.rest,
    row(t("Opis"), [item.artist, item.album, item.year, item.genre]),
    // The full path, given the whole width so it does not wrap into four lines.
    row(t("Ścieżka"), [item.relative_path], "viewer__technical-row viewer__technical-row--path")
  ].filter((node) => node !== null);
  return el(
    "section",
    { className: "viewer__technical", attrs: { "aria-label": t("Szczegóły techniczne") } },
    el("h3", { className: "viewer__technical-heading" }, icon("info"), el("span", { text: t("Szczegóły techniczne") })),
    el("dl", { className: "viewer__technical-grid" }, ...open),
    // A disc rip carries a dozen dubs and twenty subtitle tracks: listed by default they would bury the four lines anyone reads.
    rest.length > 0 && el(
      "details",
      { className: "viewer__technical-more" },
      el("summary", { text: t("Pozostałe szczegóły ({count})", { count: rest.length }) }),
      el("dl", { className: "viewer__technical-grid" }, ...rest)
    )
  );
}

/** Split a kind of track into "what the viewer will choose" and "the rest". */
function splitTracks(tracks: MediaProbeTrack[] | undefined, fallback: Fact[], label: string, detailed: boolean): Record<"open" | "rest", (HTMLElement | null)[]> {
  if (!tracks || tracks.length === 0) return { open: [row(label, fallback)], rest: [] };
  const named = (track: MediaProbeTrack): HTMLElement | null =>
    row(tracks.length > 1 ? `${label} ${tracks.indexOf(track) + 1}` : label, trackFacts(track));
  if (!detailed) {
    // One line: how many, and in which languages.
    return { open: [row(label, [trackCount(tracks.length), ...languages(tracks)])], rest: tracks.length > 1 ? tracks.map(named) : [] };
  }
  const primary = tracks.filter((track) => PRIMARY_LANGUAGES.includes((track.language ?? "").toLowerCase()));
  const chosen = primary.length > 0 ? primary : tracks.slice(0, 1);
  const remaining = tracks.filter((track) => !chosen.includes(track));
  return {
    open: [
      ...chosen.map(named),
      remaining.length > 0 ? row(t("{label} — pozostałe", { label }), [trackCount(remaining.length), ...languages(remaining)]) : null
    ],
    rest: remaining.map(named)
  };
}

/** Everything worth saying about one track, in the order a chooser reads it. */
function trackFacts(track: MediaProbeTrack): Fact[] {
  return [
    track.language ? languageName(track.language) : null,
    track.codec?.toUpperCase(),
    track.profile,
    track.channel_layout ?? (track.channels ? channelLayout(track.channels) : null),
    track.channels ? channelCount(track.channels) : null,
    track.sample_rate ? `${Math.round(track.sample_rate / 1000)} kHz` : null,
    track.bitrate ? kilobits(track.bitrate) : null,
    track.title,
    track.default ? t("domyślna") : null,
    track.forced ? t("wymuszone") : null
  ];
}

/** What a file probed before schema 2 can still say about its sound. */
function soundFallback(probe: MediaProbeDetails): Fact[] {
  return [
    probe.audio_codec?.toUpperCase(),
    probe.audio_channels ? channelLayout(probe.audio_channels) : null,
    probe.audio_channels ? channelCount(probe.audio_channels) : null,
    probe.sample_rate ? `${Math.round(probe.sample_rate / 1000)} kHz` : null,
    probe.audio_streams && probe.audio_streams > 1 ? trackCount(probe.audio_streams) : null
  ];
}

function subtitleFallback(probe: MediaProbeDetails): Fact[] {
  return probe.subtitle_streams ? [trackCount(probe.subtitle_streams), ...(probe.subtitle_languages ?? []).map(languageName)] : [];
}

/** "16:9", "2.35:1" — how the picture is shaped, which the pixel count hides. */
function aspectRatio(item: MediaItem): string | null {
  const width = item.video_width ?? 0;
  const height = item.video_height ?? 0;
  if (width <= 0 || height <= 0) return null;
  const ratio = width / height;
  const named: Array<[number, string]> = [
    [4 / 3, "4:3"], [16 / 9, "16:9"], [1.85, "1.85:1"], [2.35, "2.35:1"], [2.39, "2.39:1"]
  ];
  const match = named.find(([value]) => Math.abs(ratio - value) < 0.02);
  return match ? match[1] : `${ratio.toFixed(2)}:1`;
}

function averageBitrate(sizeBytes: number | null, seconds: number): string | null {
  if (!sizeBytes || seconds <= 0) return null;
  return `~${((sizeBytes * 8) / seconds / 1_000_000).toFixed(1)} Mb/s`;
}
