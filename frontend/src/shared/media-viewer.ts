import { ApiError, createFileTransfer, createStereoTransfer, failureText, getUpNext, previewUrl, recordPlayback, updateRating } from "./api";
import { el } from "./dom";
import { formatBytes, formatDuration } from "./format";
import { fileTitle } from "./home-model";
import { icon } from "./icons";
import { t, tn } from "./i18n";
import { containerLabel } from "./media-labels";
import { openModal } from "./modal";
import { dismiss, pulse } from "./motion";
import { can, canStreamCompat } from "./permissions";
import { storedLevel } from "./player-state";
import { randomId } from "./random-id";
import { ratingPicker } from "./rating";
import { RenewedSource } from "./renewed-source";
import { announcePlace } from "./saved-place";
import { fineScrubLabel, fineScrubSpeed } from "./seek-gesture";
import { StreamBuffer } from "./stream-buffer";
import { StreamRecovery } from "./stream-recovery";
import { showToast } from "./toast";
import type { MediaItem, MediaProbeDetails, MediaProbeTrack, SessionResponse, UpNextEntry } from "./types";

const textExtensions = new Set(["ass", "cue", "nfo", "srt", "txt", "vtt"]);
/** What a browser may play straight from the file; every other film needs compatibility mode. */
const originalExtensions = new Set(["3gp", "m4v", "mov", "mp4", "ogv", "webm"]);

/** How long the credits panel waits before rolling into the next episode. */
const UP_NEXT_SECONDS = 12;
type VideoMode = "original" | "compatible";
/** Dispatched on the video element when a compatibility-mode restart (a seek) failed. */
const SEEK_FAILED_EVENT = "media:compatible-seek-failed";
/** A film whose stream ends this many seconds before its length has not ended: the stream broke. */
const ENDING_SECONDS = 5;
/** A subtitle picture that fails this soon after a new ticket is not there at all. */
const SAME_PICTURE_FAULT_MS = 60_000;
/** What is left to play of an interrupted stream when the next one is asked for, in seconds. */
const REFILL_SECONDS = 5;
/** Watched from the beginning for this long, a resumed film gives up the place it was resumed from. */
const PLACE_KEPT_SECONDS = 120;
/** A film resumed from its first seconds says nothing about it. */
const RESUME_NOTE_FROM_SECONDS = 10;
const RESUME_NOTE_MS = 15_000;

/** The answer to a request for a stream when it was not a stream; null when there was no answer. */
class StreamRefused extends Error {
  public constructor(public readonly status: number | null) {
    super(`stream refused: ${status ?? "no answer"}`);
  }
}

interface RestartRequest {
  item: MediaItem;
  /** Null: wherever the film is by the time its new stream is ready to take over. */
  targetSeconds: number | null;
  /** A new stream even when that second is loaded (another sound track, a broken stream), landing on it exactly. */
  fresh: boolean;
  /** The film still plays meanwhile: nothing is said and nothing is laid over it. */
  quiet: boolean;
  /** Milliseconds to wait before asking. */
  delay: number;
}

type OrientationLock = ScreenOrientation & { lock?: (orientation: string) => Promise<void>; unlock?: () => void };

/**
 * Full screen for the film with its own controls (compatibility mode).
 *
 * The stage goes full screen, so the controls and subtitles go with the picture.
 * Safari before 16.4 only knows the prefixed call, and an iPhone has no element
 * full screen at all — there the video's own player is the way, without our
 * controls but with the picture. A phone turns to landscape for a film, as its
 * own player would; where the browser refuses (a desktop, a locked rotation),
 * nothing changes.
 */
function enterFullscreen(stage: HTMLElement, video: HTMLVideoElement): void {
  const element = stage as HTMLElement & { webkitRequestFullscreen?: () => void };
  const player = video as HTMLVideoElement & { webkitEnterFullscreen?: () => void };
  const turn = (): void => {
    if (!window.matchMedia("(pointer: coarse)").matches) return;
    void (screen.orientation as OrientationLock | undefined)?.lock?.("landscape")?.catch(() => undefined);
  };
  if (typeof element.requestFullscreen === "function") {
    element.requestFullscreen({ navigationUI: "hide" }).then(turn, () => player.webkitEnterFullscreen?.());
  } else if (typeof element.webkitRequestFullscreen === "function") {
    element.webkitRequestFullscreen();
  } else {
    player.webkitEnterFullscreen?.();
  }
}

/** Gives the rotation back when the film leaves full screen. */
function unlockOrientation(): void {
  try {
    (screen.orientation as OrientationLock | undefined)?.unlock?.();
  } catch { /* nie było blokady */ }
}

/**
 * Markup for the centre playback overlay.
 *
 * These are module-level literals with no interpolation of user or media data,
 * and ``el()`` cannot build SVG nodes, so assigning them as HTML is safe here.
 * The flash keyframes run for 700 ms against the 720 ms timer in
 * ``showPlaybackState``; change one and the other has to follow.
 */
const PLAYBACK_STATE_MARKUP: Record<"play" | "pause" | "loading", string> = {
  play:
    '<span class="viewer__playback-state-halo" aria-hidden="true"></span>' +
    '<span class="viewer__playback-state-badge">' +
      '<span class="viewer__playback-state-sheen" aria-hidden="true"></span>' +
      '<svg class="viewer__playback-state-glyph viewer__playback-state-glyph--play" viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
        '<path class="viewer__playback-state-tri" d="M9 6.1 L19.1 12 L9 17.9 Z"></path>' +
      "</svg>" +
    "</span>",
  pause:
    '<span class="viewer__playback-state-halo" aria-hidden="true"></span>' +
    '<span class="viewer__playback-state-badge">' +
      '<span class="viewer__playback-state-sheen" aria-hidden="true"></span>' +
      '<svg class="viewer__playback-state-glyph viewer__playback-state-glyph--pause" viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
        '<rect class="viewer__playback-state-bar viewer__playback-state-bar--a" x="7.9" y="4.8" width="3.3" height="14.4" rx="1.65"></rect>' +
        '<rect class="viewer__playback-state-bar viewer__playback-state-bar--b" x="12.8" y="4.8" width="3.3" height="14.4" rx="1.65"></rect>' +
      "</svg>" +
    "</span>",
  loading:
    '<span class="viewer__playback-state-halo" aria-hidden="true"></span>' +
    '<span class="viewer__playback-state-badge">' +
      '<span class="viewer__playback-state-sheen" aria-hidden="true"></span>' +
      '<svg class="viewer__playback-state-ring" viewBox="0 0 48 48" aria-hidden="true" focusable="false">' +
        '<circle class="viewer__playback-state-track" cx="24" cy="24" r="18" pathLength="100"></circle>' +
        '<circle class="viewer__playback-state-rail" cx="24" cy="24" r="18" pathLength="100"></circle>' +
        '<g class="viewer__playback-state-orbit">' +
          '<circle class="viewer__playback-state-bloom" cx="24" cy="24" r="18" pathLength="100" stroke-dasharray="3 97"></circle>' +
          '<circle class="viewer__playback-state-arc" cx="24" cy="24" r="18" pathLength="100" stroke-dasharray="3 97"></circle>' +
        "</g>" +
      "</svg>" +
    "</span>"
};

/**
 * One selectable track as the transfer service found it.
 *
 * Facts, not a sentence: the service used to send a finished Polish label, which
 * was the one part of the interface the browser could not translate.
 */
interface CompatibleTrack {
  index: number;
  stream_index: number;
  language: string;
  codec: string;
  channel_layout?: string;
  bitrate_kbps?: number;
  default?: boolean;
  forced?: boolean;
  supported?: boolean;
  /** Subtitles only: "external" is a file lying next to the film, not a stream in it. */
  source?: "embedded" | "external";
  /** Subtitles only: whatever the sidecar's name said after the film's own name. */
  title?: string;
  /** Subtitles only: a picture of text (PGS/VobSub) rather than text. */
  image?: boolean;
}

interface CompatibleInfo {
  duration_seconds: number | null;
  video_codec?: string | null;
  video_transcoded?: boolean;
  audio_tracks: CompatibleTrack[];
  subtitle_tracks: CompatibleTrack[];
}

/**
 * What the catalogue knows about the file, from the ffprobe pass.
 *
 * Shown under the player rather than over it: this is reference material a
 * viewer looks up ("is this the 10-bit copy?"), not something to read while
 * watching. Films that have not been probed yet get nothing at all.
 */
function technicalDetails(item: MediaItem): HTMLElement | null {
  const probe = item.probe;
  if (!probe) return null;
  const seconds = (item.duration_ms ?? 0) / 1000;
  const megabits = (bits?: number): string | null =>
    typeof bits === "number" && bits > 0 ? `${(bits / 1_000_000).toFixed(1)} Mb/s` : null;
  // Polish counts in three forms: one, a few (2–4, but not 12–14), and many.
  // The form is chosen by Polish grammar and then translated, so English simply
  // maps two of the three onto its plural and the call sites stay unchanged.
  const plural = (count: number, one: string, few: string, many: string): string => {
    const tens = count % 100;
    const units = count % 10;
    if (count === 1) return `${count} ${t(one)}`;
    return `${count} ${t(units >= 2 && units <= 4 && (tens < 12 || tens > 14) ? few : many)}`;
  };
  const picture = [
    item.video_width && item.video_height ? `${item.video_width}×${item.video_height}` : null,
    resolutionClass(item),
    aspectRatio(item),
    probe.video_codec?.toUpperCase(),
    probe.video_profile,
    probe.bit_depth ? `${probe.bit_depth} bit` : null,
    probe.pixel_format,
    probe.color_space,
    item.is_hdr ? `HDR${probe.color_transfer ? ` (${probe.color_transfer})` : ""}` : null,
    probe.frame_rate ? `${probe.frame_rate} ${t("kl/s")}` : null,
    // The picture's own rate. The file's total is on the "Plik" row; a viewer
    // comparing two rips of the same film wants this one.
    megabits(probe.video_bitrate)
  ].filter(Boolean) as string[];
  const file = [
    containerLabel(probe.container, item.file_extension),
    item.size_bytes ? formatBytes(item.size_bytes) : null,
    seconds > 0 ? clock(seconds) : null,
    // The declared bitrate when the file carries one, otherwise the honest
    // average from size and length — a number that is always available and
    // always means the same thing.
    megabits(probe.bitrate) ?? averageBitrate(item.size_bytes, seconds),
    item.mime_type
  ].filter(Boolean) as string[];
  const tags = [item.artist, item.album, item.year, item.genre].filter(Boolean) as string[];

  const row = (label: string, values: string[]): HTMLElement | null => values.length === 0
    ? null
    : el("div", { className: "viewer__technical-row" },
        el("dt", { text: label }),
        el("dd", { text: values.join(" · ") }));
  const sound = splitTracks(probe.audio_tracks, soundFallback(probe, plural), plural, t("Dźwięk"), true);
  const subtitles = splitTracks(probe.subtitle_tracks, subtitleFallback(probe, plural), plural, t("Napisy"), false);
  const open = [
    row(t("Plik"), file),
    row(t("Obraz"), picture),
    ...sound.open,
    ...subtitles.open
  ].filter(Boolean) as HTMLElement[];
  const rest = [
    ...sound.rest,
    ...subtitles.rest,
    row(t("Opis"), tags),
    pathRow(item.relative_path)
  ].filter(Boolean) as HTMLElement[];
  if (open.length === 0 && rest.length === 0) return null;
  const panel = el(
    "section",
    { className: "viewer__technical", attrs: { "aria-label": t("Szczegóły techniczne") } },
    el("h3", { className: "viewer__technical-heading" }, icon("info"), el("span", { text: t("Szczegóły techniczne") })),
    el("dl", { className: "viewer__technical-grid" }, ...open)
  );
  // What is left over folds away. A disc rip can carry a dozen dubs and twenty
  // subtitle tracks; listing them all by default buries the four lines anyone
  // actually reads — the file, the picture, and the sound and subtitles they
  // are going to pick.
  if (rest.length > 0) {
    panel.append(el(
      "details",
      { className: "viewer__technical-more" },
      el("summary", { text: t("Pozostałe szczegóły ({count})", { count: rest.length }) }),
      el("dl", { className: "viewer__technical-grid" }, ...rest)
    ));
  }
  return panel;
}

/** The full path, given the whole width so it does not wrap into four lines. */
function pathRow(relativePath: string): HTMLElement {
  return el("div", { className: "viewer__technical-row viewer__technical-row--path" },
    el("dt", { text: t("Ścieżka") }),
    el("dd", { text: relativePath }));
}

type Plural = (count: number, one: string, few: string, many: string) => string;

/** Languages a Polish household picks from first; the rest fold away. */
const PRIMARY_LANGUAGES = ["pol", "pl", "eng", "en"];

/**
 * Split a kind of track into "what the viewer will choose" and "the rest".
 *
 * Sound keeps its Polish and English tracks in full, because those are the two
 * anyone here is going to select. Subtitles get one summary line — a rip can
 * carry twenty of them and their per-track detail says nothing a language name
 * does not — with the full list behind the expander.
 */
function splitTracks(
  tracks: MediaProbeTrack[] | undefined,
  fallback: string[],
  plural: Plural,
  label: string,
  detailed: boolean
): { open: Array<HTMLElement | null>; rest: Array<HTMLElement | null> } {
  const row = (heading: string, values: string[]): HTMLElement | null => values.length === 0
    ? null
    : el("div", { className: "viewer__technical-row" },
        el("dt", { text: heading }),
        el("dd", { text: values.join(" · ") }));
  if (!tracks || tracks.length === 0) return { open: [row(label, fallback)], rest: [] };
  const languages = uniqueLanguages(tracks);
  if (!detailed) {
    // One line: how many, and in which languages.
    return {
      open: [row(label, [plural(tracks.length, "ścieżka", "ścieżki", "ścieżek"), ...languages])],
      rest: tracks.length > 1
        ? tracks.map((track, index) => row(`${label} ${index + 1}`, trackFacts(track, plural)))
        : []
    };
  }
  const primary = tracks.filter((track) => PRIMARY_LANGUAGES.includes((track.language ?? "").toLowerCase()));
  const chosen = primary.length > 0 ? primary : tracks.slice(0, 1);
  const remaining = tracks.filter((track) => !chosen.includes(track));
  const heading = (track: MediaProbeTrack): string =>
    tracks.length > 1 ? `${label} ${tracks.indexOf(track) + 1}` : label;
  return {
    open: [
      ...chosen.map((track) => row(heading(track), trackFacts(track, plural))),
      remaining.length > 0
        ? row(t("{label} — pozostałe", { label }), [
            plural(remaining.length, "ścieżka", "ścieżki", "ścieżek"),
            ...uniqueLanguages(remaining)
          ])
        : null
    ],
    rest: remaining.map((track) => row(heading(track), trackFacts(track, plural)))
  };
}

/** @param tracks tracks to name, in the order they appear in the file */
function uniqueLanguages(tracks: MediaProbeTrack[]): string[] {
  const seen = new Set<string>();
  const names: string[] = [];
  for (const track of tracks) {
    const name = track.language ? languageName(track.language) : null;
    if (name && !seen.has(name)) {
      seen.add(name);
      names.push(name);
    }
  }
  return names;
}

/** Everything worth saying about one track, in the order a chooser reads it. */
function trackFacts(track: MediaProbeTrack, plural: Plural): string[] {
  return [
    track.language ? languageName(track.language) : null,
    track.codec?.toUpperCase(),
    track.profile,
    track.channel_layout ?? (track.channels ? channelLayout(track.channels) : null),
    track.channels ? plural(track.channels, "kanał", "kanały", "kanałów") : null,
    track.sample_rate ? `${Math.round(track.sample_rate / 1000)} kHz` : null,
    track.bitrate ? kilobits(track.bitrate) : null,
    track.title,
    track.default ? t("domyślna") : null,
    track.forced ? t("wymuszone") : null
  ].filter(Boolean) as string[];
}

/** What a file probed before schema 2 can still say about its sound. */
function soundFallback(probe: MediaProbeDetails, plural: Plural): string[] {
  return [
    probe.audio_codec?.toUpperCase(),
    probe.audio_channels ? channelLayout(probe.audio_channels) : null,
    probe.audio_channels ? plural(probe.audio_channels, "kanał", "kanały", "kanałów") : null,
    probe.sample_rate ? `${Math.round(probe.sample_rate / 1000)} kHz` : null,
    probe.audio_streams && probe.audio_streams > 1
      ? plural(probe.audio_streams, "ścieżka", "ścieżki", "ścieżek")
      : null
  ].filter(Boolean) as string[];
}

function subtitleFallback(probe: MediaProbeDetails, plural: Plural): string[] {
  if (!probe.subtitle_streams) return [];
  return [
    plural(probe.subtitle_streams, "ścieżka", "ścieżki", "ścieżek"),
    ...(probe.subtitle_languages ?? []).map(languageName)
  ];
}

/**
 * Track rates are hundreds of kb/s, where megabits would read as "0.1".
 *
 * Below a kilobit the figure belongs to a subtitle stream — real containers
 * report tens of bits per second there — and "0 kb/s" tells nobody anything.
 */
function kilobits(bits: number): string | null {
  return bits >= 1000 ? `${Math.round(bits / 1000)} kb/s` : null;
}

/** Resolution class the card shows, by width so 2.35:1 cinema is not demoted. */
function resolutionClass(item: MediaItem): string | null {
  const width = item.video_width ?? 0;
  if (width >= 7000) return "8K";
  if (width >= 3500) return "4K";
  if (width >= 2500) return "2K";
  if (width >= 1800) return "1080p";
  if (width >= 1200) return "720p";
  return null;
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

/** "5.1" reads faster than "6 kanałów" for anyone choosing a track. */
function channelLayout(channels: number): string | null {
  const layouts: Record<number, string> = { 1: "mono", 2: "stereo", 6: "5.1", 8: "7.1" };
  return layouts[channels] ?? null;
}

function averageBitrate(sizeBytes: number | null, seconds: number): string | null {
  if (!sizeBytes || seconds <= 0) return null;
  return `~${((sizeBytes * 8) / seconds / 1_000_000).toFixed(1)} Mb/s`;
}

/**
 * Subtitle language codes spelled out.
 *
 * Mirrors _LANGUAGE_NAMES in src/media_server/stereo.py, which names the audio
 * and subtitle tracks in the selector right above this panel; the two must agree
 * or the same track reads as two different languages.
 */
function languageName(code: string): string {
  const names: Record<string, string> = {
    pol: "Polski", pl: "Polski", eng: "Angielski", en: "Angielski",
    ger: "Niemiecki", deu: "Niemiecki", de: "Niemiecki",
    fre: "Francuski", fra: "Francuski", fr: "Francuski",
    spa: "Hiszpański", es: "Hiszpański", ita: "Włoski", it: "Włoski",
    rus: "Rosyjski", ru: "Rosyjski", ukr: "Ukraiński", uk: "Ukraiński",
    cze: "Czeski", ces: "Czeski", slo: "Słowacki", slk: "Słowacki",
    hun: "Węgierski", jpn: "Japoński", kor: "Koreański",
    chi: "Chiński", zho: "Chiński", dut: "Niderlandzki", nld: "Niderlandzki",
    por: "Portugalski", swe: "Szwedzki", nor: "Norweski", dan: "Duński",
    fin: "Fiński", tur: "Turecki", ara: "Arabski", hin: "Hindi", heb: "Hebrajski"
  };
  // The table is keyed by ISO code and answers in Polish, which the dictionary
  // then turns into English like any other string.
  const name = names[code.toLowerCase()];
  return name === undefined ? code.toUpperCase() : t(name);
}

function clock(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const whole = Math.floor(seconds);
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  const tail = (whole % 60).toString().padStart(2, "0");
  return hours > 0 ? `${hours}:${minutes.toString().padStart(2, "0")}:${tail}` : `${minutes}:${tail}`;
}

function compatibleUrl(source: string, startSeconds: number, audioTrack: number, audioProfile: string, videoProfile: string, streamId: string): string {
  const url = new URL(source, window.location.origin);
  if (startSeconds > 0) url.searchParams.set("start_seconds", startSeconds.toFixed(3));
  else url.searchParams.delete("start_seconds");
  url.searchParams.set("audio_track", String(audioTrack));
  url.searchParams.delete("subtitle_track");
  url.searchParams.set("audio_profile", audioProfile);
  url.searchParams.set("video_profile", videoProfile);
  url.searchParams.set("stream_id", streamId);
  return url.href;
}

function compatibleKeyframeUrl(source: string, startSeconds: number, videoProfile: string): string {
  const url = new URL(source, window.location.origin);
  url.pathname = url.pathname.replace("/v1/stereo/", "/v1/stereo-keyframe/");
  url.search = "";
  url.searchParams.set("start_seconds", startSeconds.toFixed(3));
  url.searchParams.set("video_profile", videoProfile);
  return url.href;
}

function compatibleInfoUrl(source: string): string {
  const url = new URL(source, window.location.origin);
  url.pathname = url.pathname.replace("/v1/stereo/", "/v1/stereo-info/");
  url.search = "";
  return url.href;
}

function compatibleCancelUrl(source: string, streamId: string): string {
  const url = new URL(source, window.location.origin);
  url.search = "";
  url.searchParams.set("stream_id", streamId);
  return url.href;
}

function subtitleUrl(source: string, subtitleTrack: number, startSeconds: number): string {
  const url = new URL(source, window.location.origin);
  url.pathname = url.pathname.replace("/v1/stereo/", "/v1/subtitles/");
  url.search = "";
  url.searchParams.set("subtitle_track", String(subtitleTrack));
  if (startSeconds > 0) url.searchParams.set("start_seconds", startSeconds.toFixed(3));
  return url.href;
}

/** When each cue of a picture subtitle appears, and what to fetch for it. */
function subtitlePicturesUrl(source: string, subtitleTrack: number): string {
  const url = new URL(source, window.location.origin);
  url.pathname = url.pathname.replace("/v1/stereo/", "/v1/subtitle-pictures/");
  url.search = "";
  url.searchParams.set("subtitle_track", String(subtitleTrack));
  return url.href;
}

function subtitlePictureUrl(source: string, subtitleTrack: number, frame: string): string {
  const url = new URL(source, window.location.origin);
  url.pathname = url.pathname.replace("/v1/stereo/", "/v1/subtitle-picture/");
  url.search = "";
  url.searchParams.set("subtitle_track", String(subtitleTrack));
  url.searchParams.set("frame", frame);
  return url.href;
}

interface SubtitlePictureCue {
  start: number;
  end: number;
  frame: string;
}

/** Which cue covers this instant, or -1. Cues are ordered and do not overlap. */
function cueAt(cues: SubtitlePictureCue[], seconds: number): number {
  let low = 0;
  let high = cues.length - 1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    const cue = cues[middle]!;
    if (seconds < cue.start) high = middle - 1;
    else if (seconds >= cue.end) low = middle + 1;
    else return middle;
  }
  return -1;
}

/**
 * The line under the two selectors, which says only what is true of this film.
 *
 * Assembled rather than fixed, because a note about picture subtitles on a film
 * that has none is advice about a problem the viewer does not have.
 */
function subtitleNote(tracks: CompatibleTrack[]): string {
  const parts = [t("Napisy działają niezależnie od języka dźwięku.")];
  if (tracks.some((track) => track.source === "external")) {
    parts.push(t("Pliki .srt/.ass leżące obok filmu są na liście."));
  }
  if (tracks.some((track) => track.image === true)) {
    parts.push(t("Napisy obrazkowe (PGS/VobSub) pokazujemy jako obraz — pierwszy wybór przygotowuje je i chwilę trwa."));
  }
  return parts.join(" ");
}

/**
 * Name one selectable track the way somebody choosing between them reads it:
 * the language first, then how many channels, then how good it is.
 *
 * The transfer service sends the facts; the sentence is written here so it comes
 * out in whatever language the account chose. Anything ffmpeg did not report is
 * left out rather than guessed.
 */
function compatibleTrackLabel(track: CompatibleTrack, fallback: string): string {
  const parts = [
    track.language && track.language !== "und" ? languageName(track.language) : t("Nieznany język"),
    [track.codec?.toUpperCase(), track.channel_layout].filter(Boolean).join(" "),
    track.bitrate_kbps ? `${track.bitrate_kbps} kb/s` : null,
    // A sidecar whose name said nothing we recognise still said *something*;
    // without it two unrecognised files next to one film read identically.
    track.title && track.language === "und" ? track.title : null,
    track.default ? t("domyślna") : null,
    track.forced ? t("wymuszone") : null
  ].filter(Boolean) as string[];
  return parts.length > 1 ? parts.join(" · ") : fallback;
}


let viewerSequence = 0;

export class MediaViewer {
  private compatibleStreamId = randomId();
  private readonly root: HTMLElement;
  private readonly title: HTMLElement;
  private readonly body: HTMLElement;
  /** The body's frame: what the "what next" panel is laid over, so it covers what is visible and no more. */
  private readonly content: HTMLElement;
  private readonly compatibilityButton: HTMLButtonElement;
  private readonly compatibilityLabel: HTMLElement;
  private activeVideo: HTMLVideoElement | null = null;
  private activeFrame: HTMLElement | null = null;
  private freezeFrame: HTMLCanvasElement | null = null;
  private activeStage: HTMLElement | null = null;
  private compatibilityStatus: HTMLElement | null = null;
  private current: MediaItem | null = null;
  private videoMode: VideoMode = "original";
  private videoRevision = 0;
  private compatibleOffset = 0;
  private compatibleSource = "";
  private sourceRenewal: Promise<void> | null = null;
  /** The original file on the element, whose address is renewed when it runs out. */
  private originalSource: RenewedSource | null = null;
  private compatibleInfo: CompatibleInfo | null = null;
  private audioTrack = 0;
  private subtitleTrack = -1;
  private lastProgressSent = 0;
  /** Writes about what is played, one after another: "complete" has to arrive last. */
  private playbackWrites: Promise<void> = Promise.resolve();
  /** How many of them the server has not confirmed: a page that leaves takes them with it. */
  private unwritten = 0;
  /** The place a film was resumed from and then left for its beginning: kept until PLACE_KEPT_SECONDS of it are watched. */
  private placeKept: { seconds: number; listened: number } | null = null;
  private resumeNote: HTMLElement | null = null;
  private resumeNoteTimer = 0;
  private playbackStarted = false;
  private listenedSeconds = 0;
  private playbackTick = 0;
  private playbackState: HTMLElement | null = null;
  private playbackStateName: "play" | "pause" | "loading" | null = null;
  private playbackStateTimer = 0;
  private frameRevealTimer = 0;
  private frameRevealGeneration = 0;
  private restartTimer = 0;
  private controlsTimer = 0;
  private readonly recovery = new StreamRecovery();
  /** The stream broke off; what is loaded still plays (followInterruptedStream). */
  private streamInterrupted = false;
  /** A stream is taking over from one that ran out: the last picture stands for a moment, with no spinner over it. */
  private quietSwap = false;
  /** The element was paused to wait for its next stream, not by anybody's wish. */
  private holding = false;
  /** Where the film goes on once the stream being started gets there; the timeline shows it meanwhile. */
  private restartGoal: number | null = null;
  /** What stands over a film that stopped: why, and a button to go on. */
  private stopNote: HTMLElement | null = null;
  private forceH264Fallback = false;
  /** The compatibility stream loaded ahead through Media Source (stream-buffer.ts), when it is. */
  private streamBuffer: StreamBuffer | null = null;
  /** This film's stream was one Media Source could not take: plain src until another film opens. */
  private streamBufferRefused = false;
  private restartInFlight = false;
  private desiredVideoPlaying = false;
  private pendingRestart: RestartRequest | null = null;
  private suppressVideoErrors = false;
  private subtitleObjectUrl = "";
  private subtitleRevision = 0;
  private subtitleAbortController: AbortController | null = null;
  /** Picture subtitles: the rendered cues, the overlay showing them, and its clock. */
  private pictureCues: SubtitlePictureCue[] | null = null;
  private pictureOverlay: HTMLImageElement | null = null;
  private pictureCueIndex = -1;
  private pictureTimer = 0;
  private picturePollTimer = 0;
  private releaseModal: (() => void) | null = null;
  private compatDeniedNote: string | null = null;
  private upNextPanel: HTMLElement | null = null;
  private upNextTimer = 0;
  /** Everything the "what next" panel listens to outside itself; aborted when it goes. */
  private upNextAbort: AbortController | null = null;
  /** The listeners a stage's controls hang on it; a stage kept for the next episode sheds them. */
  private stageAbort: AbortController | null = null;
  /**
   * Bumped by every open and every close, synchronously, before either waits.
   *
   * Opening first stops the film that is showing, and stopping a film in
   * compatibility mode waits for the server to cancel its stream — up to four
   * seconds. Escape pressed in that moment (the next episode chosen a second
   * ago) closed the viewer, and then the open carried on and showed it again.
   * An open that finds this changed after its wait gives up.
   */
  private openIntent = 0;

  public constructor(
    private readonly session: SessionResponse,
    private readonly onVideoOpen?: () => void,
    /** A film was closed, and what was to be remembered of it is stored. */
    private readonly onVideoClosed?: () => void
  ) {
    const titleId = `viewer-title-${++viewerSequence}`;
    this.title = el("h2", { text: t("Podgląd"), attrs: { id: titleId } });
    this.body = el("div", { className: "viewer__body" });
    this.content = el("div", { className: "viewer__content" }, this.body);
    const close = el("button", { className: "icon-button", attrs: { type: "button", "aria-label": t("Zamknij podgląd") } }, icon("close"));
    close.addEventListener("click", () => void this.close());
    // On a phone the words go and the icons stay (styles/library.css): the name
    // has to be on the button itself then.
    const download = el("button", {
      className: "button button--secondary",
      attrs: { type: "button", "aria-label": t("Pobierz"), title: t("Pobierz") }
    }, icon("download"), el("span", { text: t("Pobierz") }));
    download.addEventListener("click", () => void this.download());
    download.classList.toggle("hidden", !this.canDownload());
    this.compatibilityLabel = el("span", { className: "button__label", text: t("Tryb zgodny") });
    this.compatibilityButton = el(
      "button",
      { className: "button button--secondary viewer__mode-button hidden", attrs: { type: "button" } },
      icon("volume"),
      this.compatibilityLabel
    );
    this.compatibilityButton.addEventListener("click", () => void this.toggleCompatibility());
    this.root = el(
      "div",
      { className: "viewer", attrs: { role: "dialog", "aria-modal": "true", "aria-hidden": "true", "aria-labelledby": titleId } },
      el("button", { className: "viewer__backdrop", attrs: { type: "button", tabindex: "-1", "aria-label": t("Zamknij") } }),
      el(
        "section",
        { className: "viewer__panel" },
        el("header", { className: "viewer__header" }, this.title, el("div", { className: "viewer__actions" }, this.compatibilityButton, download, close)),
        this.content
      )
    );
    this.root.querySelector(".viewer__backdrop")?.addEventListener("click", () => void this.close());
    document.body.append(this.root);
  }

  /**
   * ``startSeconds`` resumes a film where it was left: where its card says, unless told
   * otherwise. Compatibility mode gets it as the stream's starting point (the server cuts
   * from there), while a natively played file seeks once its metadata is known.
   */
  public async open(item: MediaItem, startSeconds = (item.position_ms ?? 0) / 1000): Promise<void> {
    const intent = ++this.openIntent;
    if (item.media_kind === "video") this.onVideoOpen?.();
    this.dismissUpNext();
    // Compatibility mode is a group right (it costs FFmpeg time on the server).
    const compatAllowed = canStreamCompat(this.session);
    const wantsCompat = item.media_kind === "video" && !originalExtensions.has(item.file_extension ?? "");
    const mode: VideoMode = wantsCompat && compatAllowed ? "compatible" : "original";
    // An episode that follows another in full screen stays in full screen. The
    // stage is the full-screen element, and the browser leaves full screen the
    // moment that element is taken out of the page — which is what building a new
    // stage for every film did, so each episode of an evening began in a window.
    // Only between two films with our own controls: the native player has its
    // own full screen, and that one belongs to the <video>, not to the stage.
    const shown = this.activeStage;
    const keptStage = shown !== null && mode === "compatible" && this.videoMode === "compatible"
      && document.fullscreenElement === shown ? shown : null;
    await this.stopVideo(keptStage !== null);
    // Closed (or another title chosen) while the previous film was stopping.
    if (intent !== this.openIntent) return;
    this.compatibleStreamId = randomId();
    const revision = ++this.videoRevision;
    this.current = item;
    this.compatibleInfo = null;
    this.recovery.reset();
    this.forceH264Fallback = false;
    this.streamBufferRefused = false;
    this.audioTrack = 0;
    this.subtitleTrack = -1;
    this.playbackStarted = false;
    this.listenedSeconds = 0;
    this.playbackTick = 0;
    this.placeKept = null;
    this.title.textContent = item.media_kind === "video" ? fileTitle(item.title) : item.title;
    // The heading shows two lines of it at most (styles/library.css); the whole name is here.
    this.title.title = item.title;
    this.compatibilityButton.classList.toggle("hidden", item.media_kind !== "video" || !compatAllowed);
    this.compatibilityButton.disabled = false;
    this.compatibilityStatus = null;
    this.compatDeniedNote = null;
    this.root.setAttribute("aria-hidden", "false");
    document.documentElement.classList.add("has-open-viewer");
    // Modal: background inert, focus inside, Escape closes (after leaving fullscreen).
    this.releaseModal?.();
    this.releaseModal = openModal(this.root, { onEscape: () => void this.close() });
    const loading = el("div", { className: "viewer__loading", attrs: { role: "status" }, text: t("Przygotowywanie podglądu…") });
    if (keptStage && keptStage.isConnected) {
      // Emptied, not replaced: the element stays in the page, so full screen stays on.
      keptStage.className = "viewer__video-stage";
      keptStage.replaceChildren(loading);
    } else {
      this.body.replaceChildren(loading);
    }
    try {
      if (item.media_kind === "video") {
        if (wantsCompat && !compatAllowed) {
          this.compatDeniedNote = t("Ten format zwykle wymaga trybu zgodnego, który jest wyłączony dla Twojej grupy — odtwarzanie może się nie udać.");
        }
        const transfer = mode === "compatible" ? await createStereoTransfer(item.id) : await createFileTransfer(item.id, true);
        if (revision !== this.videoRevision) return;
        // Never resume within the last stretch of a film: a request past the end
        // yields an empty stream, and three minutes left is not worth resuming.
        const duration = (item.duration_ms ?? 0) / 1000;
        const resume = duration > 0 ? Math.min(Math.max(0, startSeconds), Math.max(0, duration - 5)) : Math.max(0, startSeconds);
        const plan = mode === "compatible"
          ? await this.resolveCompatiblePlan(transfer.url, resume)
          : { seek: resume, start: resume };
        if (revision !== this.videoRevision) return;
        this.mountVideo(item, transfer.url, mode, plan.start, true, plan.seek, keptStage);
        if (resume >= RESUME_NOTE_FROM_SECONDS) this.showResumeNote(item, resume);
        return;
      }
      const transfer = await createFileTransfer(item.id, true);
      if (revision !== this.videoRevision) return;
      if (item.media_kind === "image") {
        this.body.replaceChildren(el("img", { className: "viewer__image", attrs: { src: transfer.url, alt: item.title } }));
        return;
      }
      if (textExtensions.has(item.file_extension ?? "") && (item.size_bytes ?? 0) <= 2 * 1024 * 1024) {
        const response = await fetch(transfer.url, { credentials: "same-origin" });
        if (!response.ok) throw new Error("preview failed");
        const text = await response.text();
        // The fetch and text read are slow for large files; if the viewer moved
        // on to another item meanwhile, this content must not overwrite it.
        if (revision !== this.videoRevision) return;
        this.body.replaceChildren(el("pre", { className: "viewer__text", text }));
        return;
      }
      this.body.replaceChildren(el("div", { className: "file-inspector" },
        icon(item.file_extension === "torrent" ? "magnet" : "file"),
        el("h3", { text: item.title }),
        el("p", { text: item.relative_path }),
        el("p", { text: `${(item.file_extension ?? "plik").toUpperCase()} · ${formatBytes(item.size_bytes)}` })
      ));
    } catch (error) {
      if (revision === this.videoRevision) {
        const reason = error instanceof ApiError ? ` ${error.message}` : "";
        this.body.replaceChildren(el("div", { className: "notice notice--error", text: t("Nie udało się otworzyć podglądu.{reason}", { reason }) }));
      }
    }
  }

  /**
   * The panel behind the credits: what follows, and what else there is.
   *
   * Only the next episode of a series counts down on its own — one film rolling
   * into another unasked is how a household loses an evening. Everything else
   * waits to be chosen. Any key, click or Escape cancels the countdown, and the
   * panel goes away with the film.
   */
  private async showUpNext(item: MediaItem, video: HTMLVideoElement): Promise<void> {
    const revision = this.videoRevision;
    let data;
    try {
      data = await getUpNext(item.id, 8);
    } catch {
      return;
    }
    if (revision !== this.videoRevision || this.activeVideo !== video || !this.activeStage) return;
    if (!data.next && data.suggestions.length === 0) return;

    // The film itself may be what is full screen — the native player puts the
    // <video> there, and an iPhone has no other kind — and nothing drawn by the
    // page shows over a full-screen video: the panel sat behind it, counted down
    // unseen and started the next episode in a window. The picture comes back
    // into the page first. Our own full screen (the stage) stays: the panel is
    // drawn inside it.
    const native = video as HTMLVideoElement & { webkitDisplayingFullscreen?: boolean; webkitExitFullscreen?: () => void };
    if (document.fullscreenElement === video) await document.exitFullscreen().catch(() => undefined);
    if (native.webkitDisplayingFullscreen) native.webkitExitFullscreen?.();
    if (revision !== this.videoRevision || this.activeVideo !== video || !this.activeStage) return;

    this.dismissUpNext();
    const abort = new AbortController();
    this.upNextAbort = abort;
    const card = (entry: UpNextEntry, primary: boolean, turn = 0): HTMLButtonElement => {
      const thumb = el("span", { className: "viewer__up-next-thumb" });
      const image = el("img", { attrs: { alt: "", loading: "lazy", decoding: "async", src: previewUrl(entry.item.id) } });
      // A film with no still yet (or one the server could not draw) keeps its
      // place with the film glyph rather than the browser's broken-image mark.
      image.addEventListener("error", () => image.replaceWith(icon("film")), { once: true });
      thumb.append(image);
      // The episode that follows carries the play disc, and around it the ring
      // that empties while the countdown runs (styles/video-viewer.css).
      if (primary) {
        thumb.append(el("span", { className: "viewer__up-next-play", attrs: { "aria-hidden": "true" } },
          el("span", { className: "viewer__up-next-ring" }),
          icon("play")));
      }
      const button = el(
        "button",
        {
          className: `viewer__up-next-card${primary ? " is-primary" : ""}`,
          attrs: { type: "button" }
        },
        thumb,
        el("span", { className: "viewer__up-next-copy" },
          primary ? el("span", { className: "viewer__up-next-badge", text: t("Następny odcinek") }) : null,
          // A film is named after its file as often as not: underscores read as spaces, as on the cards.
          el("span", { className: "viewer__up-next-title", text: fileTitle(entry.item.title) }),
          el("span", { className: "viewer__up-next-meta", text: formatDuration(entry.item.duration_ms) }))
      ) as HTMLButtonElement;
      button.addEventListener("click", () => {
        this.cancelUpNextCountdown();
        void this.open(entry.item);
      });
      // Its turn among the suggestions, which arrive one after another.
      button.style.setProperty("--turn", String(turn));
      return button;
    };
    // The next episode stands on its own above the rest. As the first cell of
    // the grid, twice as wide as its neighbours, it set the height of their row:
    // they stretched to it, and their pictures — sized from that height — grew
    // wider than the cards and were cut off, titles with them.
    const featured = data.next ? card(data.next, true) : null;
    const grid = el("div", { className: "viewer__up-next-grid" });
    data.suggestions.forEach((entry, index) => grid.append(card(entry, false, index)));

    const headingId = `${this.title.id}-next`;
    const countdown = el("p", { className: "viewer__up-next-countdown" });
    // Said once, when the panel appears and when the countdown stops — a number
    // changing every second is not something to read out twelve times.
    const announce = el("p", { className: "sr-only", attrs: { role: "status", "aria-live": "polite" } });
    const close = el(
      "button",
      { className: "button button--secondary", attrs: { type: "button" } },
      icon("close"),
      el("span", { text: t("Zamknij") })
    );
    close.addEventListener("click", () => this.dismissUpNext());
    const panel = el(
      "section",
      // `countdown` is what the ring goes by: running, stopped by a sign of somebody in the room, or none at all.
      { className: "viewer__up-next", attrs: { "aria-labelledby": headingId }, dataset: { countdown: data.next ? "running" : "none" } },
      el("div", { className: "viewer__up-next-head" },
        el("h3", { text: featured ? t("Za chwilę następny odcinek") : t("Co dalej"), attrs: { id: headingId } }),
        countdown,
        close),
      announce,
      featured,
      data.suggestions.length > 0 ? grid : null
    );
    panel.style.setProperty("--up-next-time", `${UP_NEXT_SECONDS}s`);
    this.upNextPanel = panel;
    this.placeUpNext();
    // Entering or leaving full screen moves the panel to where it can be seen.
    document.addEventListener("fullscreenchange", () => this.placeUpNext(), { signal: abort.signal });
    // The keyboard goes to what the panel is about: the episode that follows,
    // or the first suggestion. Enter plays it, Tab walks the rest.
    (featured ?? grid.querySelector<HTMLElement>("button") ?? close).focus({ preventScroll: true });

    if (!data.next) return;
    const target = data.next;
    let remaining = UP_NEXT_SECONDS;
    const paint = (): void => {
      countdown.textContent = t("Odtworzenie za {seconds} s — dotknij, aby zatrzymać", { seconds: remaining });
    };
    paint();
    announce.textContent = t("Następny odcinek za {seconds} s. Dowolny klawisz zatrzymuje odliczanie.", { seconds: remaining });
    this.upNextTimer = window.setInterval(() => {
      remaining -= 1;
      if (remaining > 0) {
        paint();
        return;
      }
      this.cancelUpNextCountdown();
      void this.open(target.item);
    }, 1000);
    // Any sign of a person in the room stops the roll-on.
    const stop = (): void => {
      if (this.upNextTimer === 0) return;
      this.cancelUpNextCountdown();
      panel.dataset.countdown = "stopped";
      countdown.textContent = t("Odtwarzanie wstrzymane — wybierz sam");
      announce.textContent = countdown.textContent;
    };
    panel.addEventListener("pointerdown", stop, { once: true, signal: abort.signal });
    document.addEventListener("keydown", stop, { once: true, signal: abort.signal });
  }

  /**
   * Put the "what next" panel where it can be seen.
   *
   * In our own full screen that is the stage, the one element on screen. In the
   * window it is the frame around the viewer's body — not the stage, which is as
   * tall as the picture, the controls and the technical details together and
   * scrolls: laid over that, the panel was taller than the dialog and its
   * heading, countdown and close button began above the visible part.
   */
  private placeUpNext(): void {
    const panel = this.upNextPanel;
    if (!panel) return;
    const stage = this.activeStage;
    const host = stage && document.fullscreenElement === stage ? stage : this.content;
    if (panel.parentElement !== host) host.append(panel);
  }

  private cancelUpNextCountdown(): void {
    window.clearInterval(this.upNextTimer);
    this.upNextTimer = 0;
  }

  private dismissUpNext(): void {
    this.cancelUpNextCountdown();
    this.upNextAbort?.abort();
    this.upNextAbort = null;
    // It leaves as it came, with a fade (shared/motion.ts waits for it); at once under reduced motion.
    if (this.upNextPanel) dismiss(this.upNextPanel);
    this.upNextPanel = null;
  }

  public async close(): Promise<void> {
    const watched = this.current?.media_kind === "video";
    this.openIntent += 1;
    this.dismissUpNext();
    this.root.setAttribute("aria-hidden", "true");
    document.documentElement.classList.remove("has-open-viewer");
    this.releaseModal?.();
    this.releaseModal = null;
    this.body.replaceChildren();
    await this.stopVideo();
    if (watched) void this.playbackWrites.then(this.onVideoClosed);
  }

  public async destroy(): Promise<void> {
    await this.close();
    this.root.remove();
  }

  /**
   * ``startSeconds`` is where playback really begins and drives the timeline.
   * ``seekSeconds`` is the request that produces it, which for a copied stream is
   * a different number and must reach the server unchanged.
   */
  private mountVideo(
    item: MediaItem,
    source: string,
    mode: VideoMode,
    startSeconds: number,
    autoplay: boolean,
    seekSeconds: number = startSeconds,
    /** A stage that is full screen right now and stays (see open()); otherwise a new one is built. */
    keptStage: HTMLElement | null = null
  ): void {
    this.clearStopNote();
    this.clearResumeNote();
    this.quietSwap = false;
    this.holding = false;
    this.restartGoal = null;
    const video = el("video", { className: "viewer__video", attrs: { controls: mode === "original", playsinline: true } });
    const playbackState = el("div", {
      className: "viewer__playback-state",
      attrs: { "aria-hidden": "true", "aria-live": "polite" }
    });
    this.playbackState = playbackState;
    this.videoMode = mode;
    this.compatibleOffset = mode === "compatible" ? Math.max(0, startSeconds) : 0;
    this.compatibleSource = mode === "compatible" ? source : "";
    if (mode === "compatible") {
      this.attachCompatibleStream(
        item,
        video,
        compatibleUrl(source, Math.max(0, seekSeconds), this.audioTrack, this.session.settings.compatibility_audio_profile, this.activeVideoProfile(), this.compatibleStreamId),
        (error) => this.streamFailed(item, video, startSeconds, error)
      );
    } else {
      this.originalSource = new RenewedSource(video, {
        address: () => createFileTransfer(item.id, true).then((transfer) => transfer.url),
        unplayable: () => this.originalUnplayable(item, video),
        // A file that was read and has no picture is only heard anywhere.
        pictureless: () => { if (!item.probe || item.video_codec) this.originalUnplayable(item, video); },
        refused: (error) => this.showStopNote(failureText(error, t("Nie udało się otworzyć podglądu.{reason}", { reason: "" }))),
        unreachable: () => this.showStopNote(t("Brak połączenia z serwerem. Próbuję ponownie…")),
        resumed: () => this.clearStopNote()
      });
      this.originalSource.start(source, startSeconds);
    }
    video.preload = mode === "compatible" ? "auto" : "metadata";
    let storedVolume: string | null = null;
    try { storedVolume = localStorage.getItem("media-video-volume"); } catch { storedVolume = null; }
    video.volume = storedLevel(storedVolume, 0.9);
    this.desiredVideoPlaying = autoplay;
    this.lastProgressSent = this.compatibleOffset;
    video.addEventListener("play", () => {
      if (!this.restartInFlight) this.desiredVideoPlaying = true;
      this.playbackTick = performance.now();
      if (!this.restartInFlight) this.showPlaybackState("play");
      this.followInterruptedStream(item, video);
    });
    video.addEventListener("playing", () => {
      this.playbackTick = performance.now();
      if (!this.freezeFrame) this.clearBufferingState();
    });
    video.addEventListener("pause", () => {
      this.playbackTick = 0;
      // The browser pauses a film by itself when it breaks and when it ends; that is nobody's wish.
      if (this.restartInFlight || this.holding || video.error !== null || video.ended) return;
      this.desiredVideoPlaying = false;
      this.showPlaybackState("pause");
      this.saveProgress(item, video, 5);
    });
    video.addEventListener("waiting", () => {
      this.playbackTick = 0;
      if (!this.quietSwap) this.showPlaybackState("loading", true);
      if (this.recovery.unanswered) this.showStopNote(t("Brak połączenia z serwerem. Próbuję ponownie…"));
      this.followInterruptedStream(item, video);
    });
    video.addEventListener("seeking", () => {
      this.playbackTick = 0;
      if (!this.quietSwap) this.showPlaybackState("loading", true);
    });
    video.addEventListener("seeked", () => {
      if (!this.restartInFlight && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) this.clearBufferingState();
    });
    video.addEventListener("timeupdate", () => {
      this.captureListenedTime(video, item);
      this.followInterruptedStream(item, video);
      this.saveProgress(item, video, 20);
    });
    video.addEventListener("ended", () => {
      this.captureListenedTime(video, item);
      this.qualifyPlayback(video, item);
      const duration = (item.duration_ms ?? 0) / 1000;
      const position = this.globalVideoTime(video);
      if (mode === "compatible" && position < duration - ENDING_SECONDS) {
        this.streamBroke(item, video, position);
        return;
      }
      this.desiredVideoPlaying = false;
      if (position >= duration - ENDING_SECONDS) {
        this.lastProgressSent = 0;
        this.record(item, "complete", 0);
      }
      void this.showUpNext(item, video);
    });
    this.compatibilityStatus = el(
      "div",
      { className: `viewer__compatibility${mode === "compatible" || this.compatDeniedNote ? " is-ready" : ""}` },
      icon("info"),
      el("p", { text: this.compatDeniedNote ?? this.modeDescription(mode) })
    );
    this.activeVideo = video;
    video.addEventListener("error", () => {
      if (this.suppressVideoErrors || this.restartInFlight || this.videoMode !== "compatible" || this.activeVideo !== video) return;
      const position = this.globalVideoTime(video);
      if (video.error?.code === MediaError.MEDIA_ERR_NETWORK) {
        this.streamBroke(item, video, position);
        return;
      }
      this.decoderFailed(item, video, position);
    });
    this.updateCompatibilityButton();
    const frame = el("div", { className: "viewer__video-frame" }, video, playbackState);
    const reused = keptStage !== null && keptStage.isConnected && keptStage.parentElement === this.body;
    const stage = reused ? keptStage : el("div", { className: "viewer__video-stage" });
    // The controls of the film before hung their listeners on this element.
    this.stageAbort?.abort();
    this.stageAbort = new AbortController();
    stage.className = "viewer__video-stage";
    stage.replaceChildren(frame);
    this.activeStage = stage;
    this.activeFrame = frame;
    // The page is closed, or put away on a phone, which may never come back to it: the last moment there is.
    const leaving = (): void => {
      if (document.visibilityState === "hidden") this.saveProgress(item, video, 5, true);
    };
    window.addEventListener("pagehide", () => this.saveProgress(item, video, 5, true), { signal: this.stageAbort.signal });
    document.addEventListener("visibilitychange", leaving, { signal: this.stageAbort.signal });
    if (mode === "compatible") {
      window.addEventListener("online", () => this.reconnectNow(), { signal: this.stageAbort.signal });
      stage.append(this.compatibleControls(item, video, source, stage, this.stageAbort.signal));
      const closeFullscreen = el("button", { className: "viewer__fullscreen-close icon-button", attrs: { type: "button", "aria-label": t("Zamknij pełny ekran") } }, icon("close"));
      closeFullscreen.addEventListener("click", () => void document.exitFullscreen().catch(() => undefined));
      stage.append(closeFullscreen);
    }
    // The stars under the picture, then the facts, then the note about how the
    // film is being delivered: the note explains the picture, so it reads last.
    const rating = this.ratingRow(item);
    if (rating) stage.append(rating);
    const details = technicalDetails(item);
    if (details) stage.append(details);
    stage.append(this.compatibilityStatus);
    // A kept stage is already in place — and must not be taken out and put back,
    // which is all it takes for the browser to leave full screen.
    if (!reused) this.body.replaceChildren(stage);
    else stage.classList.add("is-controls-visible");
    // Give the keyboard to the film, not to the dialog around it. The native player
    // pauses on Space when the video has focus; compatibility mode has its own
    // controls, so focus goes to their play button. Only if nothing inside the
    // stage holds focus already — a reader who tabbed somewhere keeps their place.
    if (!stage.contains(document.activeElement)) {
      const focusTarget = mode === "original"
        ? video
        : stage.querySelector<HTMLElement>(".player-control--primary");
      focusTarget?.focus({ preventScroll: true });
    }
    if (autoplay) {
      // A browser that refuses autoplay leaves the button claiming the film is
      // running, and the next press would then try to pause a paused video.
      void video.play().catch(() => {
        if (this.activeVideo === video) this.desiredVideoPlaying = false;
      });
    }
  }

  private compatibleControls(item: MediaItem, video: HTMLVideoElement, source: string, stage: HTMLElement, signal: AbortSignal): HTMLElement {
    let duration = Math.max(0, (item.duration_ms ?? 0) / 1000);
    const play = el("button", { className: "player-control player-control--primary", attrs: { type: "button", "aria-label": t("Odtwórz") } }, icon("play"));
    const progress = el("input", {
      className: "viewer-controls__progress",
      attrs: { type: "range", min: "0", max: String(duration || 1), step: "0.01", value: String(this.compatibleOffset), "aria-label": t("Pozycja filmu") }
    });
    const progressPreview = el("output", { className: "viewer-controls__seek-preview", text: clock(this.compatibleOffset) });
    const progressWrap = el("div", { className: "viewer-controls__progress-wrap" }, progress, progressPreview);
    // ±10 s: a phone has no keyboard, and its bar is a film on a few hundred pixels.
    const back = el("button", {
      className: "player-control viewer-controls__skip viewer-controls__skip--back",
      attrs: { type: "button", "aria-label": t("10 s do tyłu"), title: t("10 s do tyłu") }
    }, icon("seek-back"));
    const forward = el("button", {
      className: "player-control viewer-controls__skip viewer-controls__skip--forward",
      attrs: { type: "button", "aria-label": t("10 s do przodu"), title: t("10 s do przodu") }
    }, icon("seek-forward"));
    // What a double tap on a side of the picture added up to ("+30 s").
    const skipFlash = el("div", { className: "viewer__skip-flash", attrs: { "aria-hidden": "true" } });
    stage.querySelector(".viewer__video-frame")?.append(skipFlash);
    const time = el("span", { className: "viewer-controls__time", text: `${clock(this.compatibleOffset)} / ${clock(duration)}` });
    let scrubbing = false;
    let requestedPosition: number | null = null;
    const volume = el("input", {
      className: "viewer-controls__volume",
      attrs: { type: "range", min: "0", max: "1", step: "0.01", value: String(video.volume), "aria-label": t("Głośność") }
    });
    const mute = el("button", { className: "player-control viewer-controls__mute", attrs: { type: "button", "aria-label": t("Wycisz film"), "aria-pressed": "false" } }, icon("volume"));
    const fullscreen = el("button", { className: "player-control viewer-controls__fullscreen", attrs: { type: "button", "aria-label": t("Pełny ekran"), title: t("Pełny ekran") } }, icon("fullscreen"));
    const tracks = el("div", { className: "viewer-controls__tracks" });
    /** What the play button last showed. `timeupdate` runs this four times a second; the icon changes twice a film. */
    let painted: "play" | "pause" | "again" | null = null;
    const paint = (): void => {
      const actualPosition = Math.min(duration || Number.MAX_SAFE_INTEGER, this.restartGoal ?? this.globalVideoTime(video));
      const position = scrubbing || requestedPosition !== null ? Number(progress.value) : actualPosition;
      if (!scrubbing && requestedPosition === null) progress.value = String(actualPosition);
      time.textContent = `${clock(position)} / ${clock(duration)}`;
      progress.setAttribute("aria-valuetext", t("{position} z {duration}", { position: clock(position), duration: clock(duration) }));
      // Intent, not `video.paused`: the element still reports "paused" while the
      // promise from play() is in flight, and the play/pause listeners in
      // mountVideo write real state back into desiredVideoPlaying anyway.
      const action = this.desiredVideoPlaying ? "pause" : video.ended ? "again" : "play";
      if (action === painted) return;
      painted = action;
      const label = { play: t("Odtwórz"), pause: t("Pauza"), again: t("Obejrzyj jeszcze raz") }[action];
      play.replaceChildren(icon(action === "again" ? "refresh" : action));
      play.setAttribute("aria-label", label);
      play.title = action === "again" ? label : "";
    };
    const applyInfo = (info: CompatibleInfo): void => {
      if (typeof info.duration_seconds === "number" && info.duration_seconds > 0) {
        duration = info.duration_seconds;
        item.duration_ms = Math.round(duration * 1000);
        progress.max = String(duration);
      }
      this.renderTrackSelectors(tracks, item, info);
      this.setCompatibilityStatus("ready", this.modeDescription("compatible", info));
      paint();
    };
    if (this.compatibleInfo) applyInfo(this.compatibleInfo);
    else {
      tracks.replaceChildren(el("span", { className: "viewer-controls__track-status", text: t("Wykrywanie ścieżek…") }));
      void fetch(compatibleInfoUrl(source), { credentials: "same-origin", cache: "no-store" })
        .then(async (response) => {
          if (!response.ok) throw new Error("media info failed");
          return response.json() as Promise<CompatibleInfo>;
        })
        .then((info) => {
          if (this.activeVideo !== video) return;
          this.compatibleInfo = info;
          applyInfo(info);
        })
        .catch(() => {
          if (this.activeVideo === video) tracks.replaceChildren(el("span", { className: "viewer-controls__track-status", text: t("Ścieżka domyślna") }));
        });
    }
    /**
     * Toggle against what the viewer asked for, not against `video.paused`.
     *
     * Right after a film starts, play() has been called but the element still
     * reports `paused === true` until the first frame is decoded. Reading that
     * flag made the first press of Pause ask the video to *play* again, so the
     * pause only took on the second press.
     */
    const togglePlayback = (): void => {
      const shouldPlay = !this.desiredVideoPlaying;
      this.desiredVideoPlaying = shouldPlay;
      paint();
      if (!shouldPlay) {
        // Pause reaches the element even mid-restart. It used to only record the
        // wish and wait for the new stream to apply it — which meant that during
        // the seconds a restart takes (opening a film at a resumed position is
        // one), the picture carried on playing while the button said "paused",
        // and whether the film actually stopped came down to how many times the
        // reader had pressed by the time the stream landed. The element making
        // the sound is this one; pausing it is never wrong.
        video.pause();
        return;
      }
      if (video.ended) {
        // The beginning is long gone from what the browser keeps, and play() would wait for it for ever.
        this.playbackStarted = false;
        this.listenedSeconds = 0;
        commitSeek(0, 0);
        return;
      }
      if (video.error !== null || this.stopNote) {
        this.recovery.reset();
        this.scheduleCompatibleRestart(item, this.globalVideoTime(video), { fresh: true, delay: 0 });
        return;
      }
      // Playing again is left to the restart when one is under way: the element
      // is being reloaded, and play() on a source mid-`load()` only aborts. The
      // restart reads the same intent when its stream is ready.
      if (!this.restartInFlight) void video.play().catch(() => undefined);
    };
    play.addEventListener("click", togglePlayback);
    for (const name of ["play", "pause", "ended", "timeupdate"]) video.addEventListener(name, paint);
    const clampTime = (seconds: number): number => Math.max(0, duration > 0 ? Math.min(duration - 0.25, seconds) : seconds);
    /** A position on the bar while it is being chosen (finger, mouse or keys), not yet asked for. */
    const showScrub = (target: number, hint = ""): void => {
      scrubbing = true;
      progress.value = String(target);
      progressPreview.textContent = hint ? `${clock(target)} · ${hint}` : clock(target);
      progressPreview.style.setProperty("--seek-progress", String(duration > 0 ? target / duration : 0));
      progressWrap.classList.add("is-scrubbing");
      time.textContent = `${clock(target)} / ${clock(duration)}`;
    };
    /** Goes there: the stream restarts from that second — after `delay`, so taps and keys add up. */
    const commitSeek = (target: number, delay?: number): void => {
      scrubbing = false;
      requestedPosition = clampTime(target);
      progress.value = String(requestedPosition);
      progressWrap.classList.remove("is-scrubbing", "is-hovering");
      progressWrap.classList.add("is-seeking");
      this.recovery.reset();
      this.scheduleCompatibleRestart(item, requestedPosition, { delay });
    };
    /** ± seconds from where playback is headed: a seek already asked for counts, so presses add up. */
    const seekBy = (seconds: number): void => {
      if (!(duration > 0)) return;
      const from = requestedPosition ?? Math.min(duration, this.globalVideoTime(video));
      const target = clampTime(from + seconds);
      showScrub(target);
      commitSeek(target, 650);
    };
    back.addEventListener("click", () => seekBy(-10));
    forward.addEventListener("click", () => seekBy(10));
    // Keyboard and screen readers still use the range itself; its own step (0.01 s,
    // for exact positions) would make an arrow key move nowhere, so keys go by 10 s,
    // pages by a minute.
    progress.addEventListener("input", () => showScrub(Number(progress.value)));
    progress.addEventListener("change", () => commitSeek(Number(progress.value)));
    progress.addEventListener("keydown", (event) => {
      const step = ({ ArrowLeft: -10, ArrowDown: -10, ArrowRight: 10, ArrowUp: 10, PageDown: -60, PageUp: 60 } as Record<string, number>)[event.key];
      if (step !== undefined) {
        event.preventDefault();
        seekBy(step);
      } else if (event.key === "Home" || event.key === "End") {
        event.preventDefault();
        const target = event.key === "Home" ? 0 : clampTime(duration);
        showScrub(target);
        commitSeek(target, 650);
      }
    });
    /**
     * The bar under a pointer (the range itself takes no pointer, styles/library.css).
     * A mouse puts the position where it points, and shows the second under it before
     * anything is pressed. A finger lands the same way and then moves the position
     * from there — slower the higher it is lifted above the bar (fineScrubSpeed), as a
     * phone's own player does: the whole film is the width of the screen.
     */
    const at = (clientX: number): number => {
      const box = progress.getBoundingClientRect();
      return clampTime(((clientX - box.left) / Math.max(1, box.width)) * duration);
    };
    let drag: { id: number; touch: boolean; lastX: number; value: number } | null = null;
    progressWrap.addEventListener("pointerdown", (event) => {
      if (!(duration > 0) || (event.pointerType === "mouse" && event.button !== 0)) return;
      event.preventDefault();
      try {
        progressWrap.setPointerCapture(event.pointerId);
      } catch { /* a pointer the browser no longer tracks: the drag still follows the bar */ }
      if (event.pointerType === "mouse") progress.focus({ preventScroll: true });
      drag = { id: event.pointerId, touch: event.pointerType !== "mouse", lastX: event.clientX, value: at(event.clientX) };
      showScrub(drag.value, drag.touch ? t("↑ dokładniej") : "");
      revealControls();
    });
    progressWrap.addEventListener("pointermove", (event) => {
      if (!drag) {
        if (event.pointerType === "mouse" && duration > 0) {
          const target = at(event.clientX);
          if (!scrubbing && requestedPosition === null) {
            progressPreview.textContent = clock(target);
            progressPreview.style.setProperty("--seek-progress", String(target / duration));
          }
          progressWrap.classList.add("is-hovering");
        }
        return;
      }
      if (event.pointerId !== drag.id) return;
      if (!drag.touch) {
        drag.value = at(event.clientX);
        showScrub(drag.value);
        return;
      }
      const box = progress.getBoundingClientRect();
      const speed = fineScrubSpeed(box.top - event.clientY);
      drag.value = clampTime(drag.value + (event.clientX - drag.lastX) * (duration / Math.max(1, box.width)) * speed);
      drag.lastX = event.clientX;
      showScrub(drag.value, speed < 1 ? `${t("dokładnie")} ${fineScrubLabel(speed)}` : t("↑ dokładniej"));
      revealControls();
    });
    const release = (event: PointerEvent, seek: boolean): void => {
      if (!drag || event.pointerId !== drag.id) return;
      const value = drag.value;
      drag = null;
      if (seek) {
        commitSeek(value);
        return;
      }
      scrubbing = false;
      progressWrap.classList.remove("is-scrubbing");
      paint();
    };
    progressWrap.addEventListener("pointerup", (event) => release(event, true));
    progressWrap.addEventListener("pointercancel", (event) => release(event, false));
    progressWrap.addEventListener("pointerleave", () => {
      if (!drag) progressWrap.classList.remove("is-hovering");
    });
    video.addEventListener("canplay", () => {
      if (this.pendingRestart) return;
      requestedPosition = null;
      progressWrap.classList.remove("is-seeking");
      paint();
    });
    // A seek inside what Media Source has loaded (restartCompatible) keeps the
    // stream: the element seeks, and may stay ready the whole time, so `canplay`
    // need not come — `seeked` does.
    video.addEventListener("seeked", () => {
      if (this.pendingRestart || this.restartInFlight) return;
      requestedPosition = null;
      progressWrap.classList.remove("is-seeking");
      paint();
    });
    // A seek whose stream never came. `canplay` was the only thing that ever let
    // go of the requested position, so after a failed restart the timeline stayed
    // on the second that was asked for — frozen there while the old stream played
    // on, or while nothing played at all. A seek queued behind the failed one
    // keeps the position it asked for.
    video.addEventListener(SEEK_FAILED_EVENT, () => {
      if (this.pendingRestart) return;
      requestedPosition = null;
      scrubbing = false;
      progressWrap.classList.remove("is-seeking", "is-scrubbing");
      paint();
    });
    volume.addEventListener("input", () => {
      video.volume = Number(volume.value);
      if (video.volume > 0) video.muted = false;
      localStorage.setItem("media-video-volume", volume.value);
    });
    const paintMute = (): void => {
      const muted = video.muted || video.volume === 0;
      mute.setAttribute("aria-pressed", String(muted));
      mute.setAttribute("aria-label", muted ? t("Włącz dźwięk filmu") : t("Wycisz film"));
      mute.replaceChildren(icon(muted ? "volume-muted" : "volume"));
    };
    mute.addEventListener("click", () => {
      video.muted = !video.muted;
      paintMute();
    });
    video.addEventListener("volumechange", paintMute);
    fullscreen.addEventListener("click", () => enterFullscreen(stage, video));
    stage.addEventListener("fullscreenchange", () => {
      if (!document.fullscreenElement) unlockOrientation();
    }, { signal });
    // A mouse click plays or pauses. A finger: in full screen with the controls
    // hidden, the first tap only brings them back; otherwise a tap plays or pauses —
    // except that a second tap on a side within a moment skips 10 s there (and every
    // further tap 10 s more), so a tap on a side waits that moment before pausing.
    let pointerKind = "mouse";
    let lastTap = { at: 0, side: 0 };
    let tapTimer = 0;
    let skipTotal = 0;
    let skipTimer = 0;
    const tapAction = (): void => {
      if (document.fullscreenElement === stage && !stage.classList.contains("is-controls-visible")) {
        revealControls();
        return;
      }
      togglePlayback();
      revealControls();
    };
    video.addEventListener("pointerdown", (event) => {
      pointerKind = event.pointerType;
    });
    video.addEventListener("click", (event) => {
      if (pointerKind === "mouse") {
        togglePlayback();
        return;
      }
      const box = video.getBoundingClientRect();
      const x = (event.clientX - box.left) / Math.max(1, box.width);
      const side = x < 1 / 3 ? -1 : x > 2 / 3 ? 1 : 0;
      const now = performance.now();
      const again = side !== 0 && side === lastTap.side && now - lastTap.at < 320;
      lastTap = { at: now, side };
      window.clearTimeout(tapTimer);
      if (!again) {
        if (side === 0) tapAction();
        else tapTimer = window.setTimeout(tapAction, 320);
        return;
      }
      skipTotal = Math.sign(skipTotal) === side ? skipTotal + side * 10 : side * 10;
      seekBy(side * 10);
      skipFlash.textContent = `${skipTotal > 0 ? "+" : "−"}${Math.abs(skipTotal)} s`;
      skipFlash.classList.toggle("is-back", side < 0);
      skipFlash.classList.toggle("is-forward", side > 0);
      skipFlash.classList.add("is-shown");
      window.clearTimeout(skipTimer);
      skipTimer = window.setTimeout(() => {
        skipFlash.classList.remove("is-shown");
        skipTotal = 0;
      }, 900);
    });
    const revealControls = (): void => {
      stage.classList.add("is-controls-visible");
      window.clearTimeout(this.controlsTimer);
      this.controlsTimer = window.setTimeout(() => {
        if (!stage.classList.contains("is-seeking")) stage.classList.remove("is-controls-visible");
      }, 2800);
    };
    stage.addEventListener("pointermove", revealControls, { signal });
    stage.addEventListener("focusin", revealControls, { signal });
    stage.addEventListener("fullscreenchange", revealControls, { signal });
    paint();
    paintMute();
    const primary = el("div", { className: "viewer-controls__primary" }, play, back, forward, progressWrap, time, mute, volume, fullscreen);
    return el("div", { className: "viewer-controls" }, primary, tracks);
  }

  /**
   * Stars under the picture: this account's own rating (the slider the cards
   * use), the average of everybody's, and the heart. A film resumed from the
   * start page had none of it anywhere — rating it meant finding its card in the
   * library first. What is given here reaches the card of the same film on the
   * page at once (`media:item-rated`, library/cards.ts).
   */
  private ratingRow(item: MediaItem): HTMLElement | null {
    if (item.media_kind !== "video") return null;
    const canRate = can(this.session, "can_rate");
    const canFavorite = can(this.session, "can_favorite");
    if (!canRate && !canFavorite && item.rating_count === 0) return null;
    const row = el("div", { className: "viewer__rating" });
    const announce = (): void => {
      document.dispatchEvent(new CustomEvent("media:item-rated", {
        detail: { id: item.id, rating: item.rating, avg_rating: item.avg_rating, rating_count: item.rating_count, favorite: item.favorite }
      }));
    };
    const paint = (): void => {
      const picker = ratingPicker({
        value: item.rating ?? 0,
        summary: item.rating === null ? t("Oceń") : t("Twoja: {value}", { value: item.rating.toFixed(1) }),
        ariaLabel: t("Ocena filmu {title}", { title: fileTitle(item.title) }),
        disabled: !canRate,
        onSelect: async (value) => {
          const result = await updateRating(item.id, { rating: item.rating === value ? null : value });
          item.rating = result.user_rating;
          item.avg_rating = result.avg_rating;
          item.rating_count = result.rating_count;
          paint();
          announce();
        }
      });
      const average = item.rating_count > 0
        ? el("span", {
          className: "viewer__rating-average",
          text: tn(item.rating_count, {
            one: "Średnia {value} z {count} oceny",
            few: "Średnia {value} z {count} ocen",
            many: "Średnia {value} z {count} ocen"
          }, { value: item.avg_rating.toFixed(1) })
        })
        : null;
      let heart: HTMLButtonElement | null = null;
      if (canFavorite) {
        const button = el("button", {
          className: `icon-button viewer__favorite${item.favorite ? " is-active" : ""}`,
          attrs: { type: "button", "aria-pressed": String(item.favorite), "aria-label": t("Ulubione"), title: t("Ulubione") }
        }, icon("heart")) as HTMLButtonElement;
        button.addEventListener("click", () => {
          button.disabled = true;
          void updateRating(item.id, { favorite: !item.favorite }).then((result) => {
            item.favorite = result.user_favorite;
            button.classList.toggle("is-active", item.favorite);
            button.setAttribute("aria-pressed", String(item.favorite));
            if (item.favorite) pulse(button, "is-popping", 420);
            announce();
          }).catch(() => showToast(t("Nie udało się zmienić ulubionych."), "error"))
            .finally(() => { button.disabled = false; });
        });
        heart = button;
      }
      row.replaceChildren(picker, ...(average ? [average] : []), ...(heart ? [heart] : []));
    };
    paint();
    return row;
  }

  private renderTrackSelectors(root: HTMLElement, item: MediaItem, info: CompatibleInfo): void {
    const audio = el("select", { className: "input input--compact", attrs: { "aria-label": t("Ścieżka dźwiękowa") } });
    for (const track of info.audio_tracks) {
      const option = el("option", { attrs: { value: String(track.index) }, text: compatibleTrackLabel(track, t("Ścieżka {number}", { number: track.index + 1 })) });
      option.selected = track.index === this.audioTrack;
      audio.append(option);
    }
    audio.disabled = info.audio_tracks.length <= 1;
    audio.addEventListener("change", () => {
      this.audioTrack = Number(audio.value);
      this.scheduleCompatibleRestart(item, null, { fresh: true });
      this.setCompatibilityStatus("working", t("Zmiana ścieżki dźwiękowej…"));
    });

    const subtitles = el("select", { className: "input input--compact", attrs: { "aria-label": t("Napisy") } });
    const off = el("option", { attrs: { value: "-1" }, text: t("Napisy: wyłączone") });
    off.selected = this.subtitleTrack < 0;
    subtitles.append(off);
    for (const track of info.subtitle_tracks) {
      // Every track is offered now: a picture subtitle is shown as the picture
      // it is, which needs nothing installed and cannot mis-read a letter.
      const base = compatibleTrackLabel(track, t("Napisy {number}", { number: track.index + 1 }));
      // A sidecar says so: two tracks in the same language are otherwise the same
      // line twice, and which one is the file matters when one of them is wrong.
      const named = track.source === "external" ? t("{label} — z pliku obok filmu", { label: base }) : base;
      const label = track.image ? t("{label} — napisy obrazkowe", { label: named }) : named;
      const option = el("option", { attrs: { value: String(track.index) }, text: label });
      option.selected = track.index === this.subtitleTrack;
      subtitles.append(option);
    }
    subtitles.disabled = subtitles.options.length <= 1;
    subtitles.addEventListener("change", () => {
      this.subtitleTrack = Number(subtitles.value);
      if (this.activeVideo) void this.applySubtitle(this.activeVideo);
    });
    root.replaceChildren(
      el("label", {}, icon("volume"), audio),
      el("label", {}, icon("file"), subtitles),
      el("p", {
        className: "viewer-tracks__note",
        text: subtitleNote(info.subtitle_tracks)
      })
    );
  }

  private clearSubtitles(video: HTMLVideoElement): void {
    this.subtitleAbortController?.abort();
    this.subtitleAbortController = null;
    for (const textTrack of Array.from(video.textTracks)) {
      textTrack.mode = "disabled";
      for (const cue of Array.from(textTrack.cues ?? [])) {
        try { textTrack.removeCue(cue); } catch { /* cue may already be detached */ }
      }
    }
    for (const track of Array.from(video.querySelectorAll("track[data-compatible-subtitle]"))) track.remove();
    if (this.subtitleObjectUrl) URL.revokeObjectURL(this.subtitleObjectUrl);
    this.subtitleObjectUrl = "";
    this.clearPictureSubtitles();
  }

  /** Take down the picture overlay and everything driving it. */
  private clearPictureSubtitles(): void {
    window.clearInterval(this.pictureTimer);
    window.clearTimeout(this.picturePollTimer);
    this.pictureTimer = 0;
    this.picturePollTimer = 0;
    this.pictureCues = null;
    this.pictureCueIndex = -1;
    this.pictureOverlay?.remove();
    this.pictureOverlay = null;
  }

  /**
   * Show a picture subtitle by showing the picture.
   *
   * PGS and VobSub hold no text — they hold the bitmap the author drew. Laying
   * that bitmap over the film is the exact thing, needs nothing installed, and
   * cannot mis-read a letter. The server renders each cue onto a canvas with the
   * picture's proportions — the picture's own size, or for a 4K film's 1080p PGS
   * the size its author drew it at (the manifest's `scale` says how much smaller)
   * — so the overlay obeys the same two CSS rules as the video element, `contain`
   * scales it as a Blu-ray player would, and it lines up without a single
   * calculation here.
   */
  private async applyPictureSubtitle(video: HTMLVideoElement, revision: number): Promise<void> {
    if (!this.compatibleSource || !this.activeFrame) return;
    this.setCompatibilityStatus("working", t("Przygotowywanie napisów… Film odtwarza się dalej."));
    const track = this.subtitleTrack;
    const response = await this.fetchFromFilm((source) => subtitlePicturesUrl(source, track));
    if (revision !== this.subtitleRevision || this.activeVideo !== video) return;
    // 202: the track is being rendered. Tens of seconds for a whole film, so the
    // film keeps playing and this asks again instead of blocking on it.
    if (response.status === 202) {
      this.setCompatibilityStatus("working", t("Przygotowywanie napisów obrazkowych… Film odtwarza się dalej."));
      this.picturePollTimer = window.setTimeout(() => {
        if (revision === this.subtitleRevision && this.activeVideo === video) {
          void this.applyPictureSubtitle(video, revision);
        }
      }, 4000);
      return;
    }
    if (!response.ok) throw new Error(`subtitle pictures ${response.status}`);
    const manifest = await response.json() as { cues?: SubtitlePictureCue[] };
    const cues = manifest.cues ?? [];
    if (revision !== this.subtitleRevision || this.activeVideo !== video || cues.length === 0) return;
    this.pictureCues = cues;
    this.pictureCueIndex = -1;
    const overlay = el("img", {
      className: "viewer__subtitle-picture",
      attrs: { alt: "", decoding: "async", "aria-hidden": "true" }
    }) as HTMLImageElement;
    this.pictureOverlay = overlay;
    this.activeFrame.append(overlay);
    // The pictures are read one by one to the end of the film, which may outlive its ticket.
    let renewedAt = -Infinity;
    overlay.addEventListener("error", () => {
      const index = this.pictureCueIndex;
      if (index < 0 || this.pictureOverlay !== overlay) return;
      if (performance.now() - renewedAt < SAME_PICTURE_FAULT_MS) {
        this.setCompatibilityStatus("error", t("Nie udało się wczytać wybranych napisów."));
        return;
      }
      renewedAt = performance.now();
      void this.renewCompatibleSource().then(() => {
        if (this.pictureOverlay !== overlay || this.pictureCueIndex !== index) return;
        overlay.src = subtitlePictureUrl(this.compatibleSource, track, cues[index]!.frame);
      }).catch(() => undefined);
    });
    // Ten times a second: finer than a viewer can notice, coarse enough to cost
    // nothing. A timer rather than the video's own events, because `timeupdate`
    // fires about four times a second and would show cues visibly late.
    this.pictureTimer = window.setInterval(() => this.drawPictureCue(video, track), 100);
    this.drawPictureCue(video, track);
    this.setCompatibilityStatus("ready", this.modeDescription("compatible", this.compatibleInfo));
  }

  /** Put the cue for this instant on screen, and warm the next few. */
  private drawPictureCue(video: HTMLVideoElement, track: number): void {
    const cues = this.pictureCues;
    const overlay = this.pictureOverlay;
    if (!cues || !overlay) return;
    const source = this.compatibleSource;
    const index = cueAt(cues, this.globalVideoTime(video));
    if (index === this.pictureCueIndex) return;
    this.pictureCueIndex = index;
    if (index < 0) {
      overlay.removeAttribute("src");
      overlay.classList.remove("is-visible");
      return;
    }
    overlay.src = subtitlePictureUrl(source, track, cues[index]!.frame);
    overlay.classList.add("is-visible");
    // Fetched before they are needed, so a cue appears the moment it should
    // rather than a network round trip afterwards.
    for (const ahead of cues.slice(index + 1, index + 4)) {
      new Image().src = subtitlePictureUrl(source, track, ahead.frame);
    }
  }

  /** A new ticket for the film being watched; asked for once however many need it. */
  private renewCompatibleSource(): Promise<void> {
    const item = this.current;
    if (!item) return Promise.resolve();
    const revision = this.videoRevision;
    this.sourceRenewal ??= createStereoTransfer(item.id)
      .then((transfer) => { if (revision === this.videoRevision) this.compatibleSource = transfer.url; })
      .finally(() => { this.sourceRenewal = null; });
    return this.sourceRenewal;
  }

  /** Something that belongs to the film, asked for with its ticket, and again with a new one when that has run out. */
  private async fetchFromFilm(address: (source: string) => string, signal?: AbortSignal): Promise<Response> {
    const ask = (): Promise<Response> => fetch(address(this.compatibleSource), {
      credentials: "same-origin", cache: "no-store", ...(signal ? { signal } : {})
    });
    const response = await ask();
    if (response.status !== 403) return response;
    await this.renewCompatibleSource();
    return ask();
  }

  private async applySubtitle(video: HTMLVideoElement): Promise<void> {
    const revision = ++this.subtitleRevision;
    this.clearSubtitles(video);
    if (this.subtitleTrack < 0 || !this.compatibleSource) return;
    const selectedTrack = this.compatibleInfo?.subtitle_tracks.find((candidate) => candidate.index === this.subtitleTrack);
    if (selectedTrack?.image) {
      try {
        await this.applyPictureSubtitle(video, revision);
      } catch {
        if (revision === this.subtitleRevision) {
          this.setCompatibilityStatus("error", t("Nie udało się wczytać wybranych napisów."));
        }
      }
      return;
    }
    const abortController = new AbortController();
    this.subtitleAbortController = abortController;
    this.setCompatibilityStatus("working", t("Przygotowywanie napisów… Film odtwarza się dalej."));
    try {
      const track = this.subtitleTrack;
      const offset = this.compatibleOffset;
      const response = await this.fetchFromFilm((source) => subtitleUrl(source, track, offset), abortController.signal);
      if (!response.ok) throw new Error(`subtitle ${response.status}`);
      const content = await response.text();
      const selected = this.compatibleInfo?.subtitle_tracks.find((candidate) => candidate.index === this.subtitleTrack);
      if (!content.trimStart().startsWith("WEBVTT")) throw new Error("invalid WebVTT");
      if (revision !== this.subtitleRevision || this.activeVideo !== video) return;
      const objectUrl = URL.createObjectURL(new Blob([content], { type: "text/vtt;charset=utf-8" }));
      this.subtitleObjectUrl = objectUrl;
      const element = document.createElement("track");
      element.kind = "subtitles";
      element.label = selected ? compatibleTrackLabel(selected, t("Wybrane napisy")) : t("Wybrane napisy");
      element.srclang = selected?.language || "und";
      element.default = true;
      element.dataset.compatibleSubtitle = "true";
      element.src = objectUrl;
      element.addEventListener("load", () => {
        element.track.mode = "showing";
        this.setCompatibilityStatus("ready", this.modeDescription("compatible", this.compatibleInfo));
      }, { once: true });
      element.addEventListener("error", () => this.setCompatibilityStatus("error", t("Nie udało się wczytać wybranych napisów.")), { once: true });
      video.append(element);
      window.setTimeout(() => { if (element.track) element.track.mode = "showing"; }, 0);
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      if (revision === this.subtitleRevision) this.setCompatibilityStatus("error", t("Nie udało się wczytać wybranych napisów."));
    } finally {
      if (this.subtitleAbortController === abortController) this.subtitleAbortController = null;
    }
  }

  /** Ask which seek request to send and where the picture will actually begin.
   *
   * The two differ. ``seek`` has to be replayed verbatim, because asking the
   * server for the resolved instant would step back to the previous index point
   * and desynchronise the timeline from the picture.
   */
  private async resolveCompatiblePlan(source: string, targetSeconds: number): Promise<{ seek: number; start: number }> {
    const fallback = { seek: targetSeconds, start: targetSeconds };
    if (targetSeconds <= 0) return { seek: 0, start: 0 };
    try {
      const response = await fetch(compatibleKeyframeUrl(source, targetSeconds, this.activeVideoProfile()), {
        credentials: "same-origin"
      });
      if (!response.ok) return fallback;
      const payload = (await response.json()) as { seek_seconds?: number; start_seconds?: number };
      const seek = Number(payload.seek_seconds);
      const start = Number(payload.start_seconds);
      if (!Number.isFinite(seek) || !Number.isFinite(start) || seek < 0 || start < 0) return fallback;
      return { seek, start };
    } catch {
      return fallback;
    }
  }

  private scheduleCompatibleRestart(
    item: MediaItem,
    targetSeconds: number | null,
    { delay = 360, fresh = false, quiet = false }: Partial<Omit<RestartRequest, "item" | "targetSeconds">> = {}
  ): void {
    if (targetSeconds !== null && !Number.isFinite(targetSeconds)) return;
    // A jump asked for right after another sound track was chosen must not lose the track.
    this.pendingRestart = { item, targetSeconds, fresh: fresh || (this.pendingRestart?.fresh ?? false), quiet, delay };
    window.clearTimeout(this.restartTimer);
    if (!quiet) {
      window.clearTimeout(this.frameRevealTimer);
      this.frameRevealGeneration += 1;
      this.clearStopNote();
      this.activeStage?.classList.add("is-seeking", "is-controls-visible");
      this.showPlaybackState("loading", true);
      if (targetSeconds !== null) this.setCompatibilityStatus("working", t("Przewijanie do {time}…", { time: clock(targetSeconds) }));
    }
    if (this.restartInFlight) return;
    this.restartTimer = window.setTimeout(() => void this.restartCompatible(), delay);
  }

  /** The network is back: no need to sit out the rest of the wait. */
  private reconnectNow(): void {
    if (!this.pendingRestart || this.restartInFlight) return;
    window.clearTimeout(this.restartTimer);
    void this.restartCompatible();
  }

  /**
   * The rest of a stream whose connection broke is played before another one is asked for.
   *
   * A pause longer than the web server's patience breaks every connection, and most of a minute is loaded
   * by then: asked for at once, the next stream would only be broken by the same pause.
   */
  private followInterruptedStream(item: MediaItem, video: HTMLVideoElement): void {
    if (!this.streamInterrupted || !this.desiredVideoPlaying || this.restartInFlight || this.pendingRestart || this.activeVideo !== video) return;
    const left = this.streamBuffer?.ahead() ?? 0;
    if (this.recovery.exhausted ? this.stillPlaying(video) : left > REFILL_SECONDS * Math.max(1, video.playbackRate)) return;
    this.streamBroke(item, video, this.globalVideoTime(video) + left);
  }

  /** Whether the film still runs on what is loaded; the last half a second of a broken stream never plays. */
  private stillPlaying(video: HTMLVideoElement): boolean {
    return !video.paused && video.readyState >= HTMLMediaElement.HAVE_FUTURE_DATA && (this.streamBuffer?.ahead() ?? 0) > 0.5;
  }

  /** The stream stopped before the end of the film. Another follows, unless they keep stopping there. */
  private streamBroke(item: MediaItem, video: HTMLVideoElement, position: number): void {
    const playing = this.stillPlaying(video);
    if (this.recovery.exhausted || !this.recovery.brokeAt(position)) {
      if (!playing) this.stopFilm(item, video, this.globalVideoTime(video), t("Film urwał się w tym miejscu."));
      return;
    }
    this.streamInterrupted = false;
    this.scheduleCompatibleRestart(item, playing ? null : this.globalVideoTime(video), { fresh: true, quiet: playing, delay: 0 });
  }

  /** The browser could not decode what came: H.264 next time, and the third failure in a minute is the last. */
  private decoderFailed(item: MediaItem, video: HTMLVideoElement, position: number): void {
    if (!this.recovery.decoderFailed(performance.now())) {
      this.stopFilm(item, video, position, t("Tej przeglądarce nie udaje się odtworzyć tego filmu."));
      return;
    }
    this.forceH264Fallback = true;
    this.scheduleCompatibleRestart(item, position, { fresh: true });
  }

  /**
   * No stream came: asked for again for as long as nobody answers, given up with a word when somebody did.
   * `goal` is the second the film was to go on from, null when that is wherever it is by then.
   */
  private streamFailed(item: MediaItem, video: HTMLVideoElement, goal: number | null, error: unknown): void {
    const status = error instanceof StreamRefused || error instanceof ApiError ? error.status : error instanceof TypeError ? null : 0;
    // 502 and 504 are the web server speaking for a service that does not answer (a restart).
    if (status === null || status === 502 || status === 504) {
      this.scheduleCompatibleRestart(item, goal, { fresh: true, quiet: true, delay: this.recovery.reconnectDelay() * 1000 });
      if (goal === null && this.stillPlaying(video)) return;
      this.holdPicture(video);
      this.showPlaybackState("loading", true);
      this.showStopNote(t("Brak połączenia z serwerem. Próbuję ponownie…"));
      return;
    }
    const position = goal ?? this.globalVideoTime(video);
    if (status === 0 && video.error !== null) {
      this.decoderFailed(item, video, position);
      return;
    }
    const limit = this.session.permissions?.max_concurrent_streams ?? 0;
    this.stopFilm(item, video, position, status === 429 && limit > 0
      ? t("Twoje konto może mieć otwartych najwyżej {limit} strumieni naraz. Zamknij inny odtwarzacz i spróbuj ponownie.", { limit })
      : status === 503
        ? t("Serwer nie może teraz uruchomić tego filmu. Spróbuj ponownie za chwilę.")
        : failureText(error, t("Nie udało się uruchomić filmu od wybranego miejsca.")));
  }

  /** The film stands still for good: why, and the way on. */
  private stopFilm(item: MediaItem, video: HTMLVideoElement, position: number, reason: string): void {
    window.clearTimeout(this.restartTimer);
    this.pendingRestart = null;
    this.streamInterrupted = false;
    this.quietSwap = false;
    this.holding = true;
    this.restartGoal = null;
    this.hidePlaybackState();
    this.activeStage?.classList.remove("is-seeking");
    this.desiredVideoPlaying = false;
    video.pause();
    // The controls hold the position that was asked for until the new stream can play; this one never will,
    // so they have to let go of it (see compatibleControls) — or the timeline stays frozen on that second.
    video.dispatchEvent(new Event(SEEK_FAILED_EVENT));
    this.setCompatibilityStatus("error", reason);
    this.showStopNote(reason, () => {
      this.recovery.reset();
      this.desiredVideoPlaying = true;
      this.scheduleCompatibleRestart(item, position, { fresh: true, delay: 0 });
    });
  }

  /** A line over the picture, seen in full screen as well, with "try again" when there is something to press. */
  private showStopNote(text: string, retry?: () => void): void {
    this.clearStopNote();
    const again = retry
      ? el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("refresh"), el("span", { text: t("Spróbuj ponownie") }))
      : null;
    again?.addEventListener("click", () => retry?.());
    this.stopNote = el("div", { className: "viewer__note viewer__note--stopped", attrs: { role: "status" } }, el("p", { text }), again);
    this.activeFrame?.append(this.stopNote);
  }

  private clearStopNote(): void {
    this.stopNote?.remove();
    this.stopNote = null;
  }

  /** The last picture stands still while the next stream takes over the element. */
  private holdPicture(video: HTMLVideoElement): void {
    this.suppressVideoErrors = true;
    this.holding = true;
    this.captureFreezeFrame(video);
    this.subtitleRevision += 1;
    this.clearSubtitles(video);
    video.pause();
  }

  private async restartCompatible(): Promise<void> {
    if (this.restartInFlight) return;
    const request = this.pendingRestart;
    const video = this.activeVideo;
    if (!request || !video || this.videoMode !== "compatible") return;
    // Already loaded ahead (or just behind): the element seeks inside it, with no
    // new stream — ±10 s and short jumps are instant. The controls let go of the
    // asked-for second on `seeked`.
    const local = (request.targetSeconds ?? this.globalVideoTime(video)) - this.compatibleOffset;
    if (!request.fresh && local >= 0 && this.streamBuffer?.covers(local)) {
      this.pendingRestart = null;
      video.currentTime = local;
      if (this.holding) void this.applySubtitle(video);
      this.holding = false;
      this.removeFreezeFrame();
      this.hidePlaybackState();
      this.setCompatibilityStatus("ready", this.modeDescription("compatible", this.compatibleInfo));
      this.activeStage?.classList.remove("is-seeking");
      if (this.desiredVideoPlaying && video.paused) void video.play().catch(() => undefined);
      return;
    }
    this.pendingRestart = null;
    this.restartInFlight = true;
    this.quietSwap = request.quiet && this.stillPlaying(video);
    if (!request.quiet) this.showPlaybackState("loading", true);
    const revision = this.videoRevision;
    this.desiredVideoPlaying = this.desiredVideoPlaying || !video.paused;
    let goal = request.targetSeconds;
    try {
      const transfer = await createStereoTransfer(request.item.id);
      if (revision !== this.videoRevision || this.activeVideo !== video) return;
      this.recovery.answered();
      const latest = this.pendingRestart ?? request;
      this.pendingRestart = null;
      const follows = latest.targetSeconds === null;
      const exact = request.fresh || latest.fresh;
      // A film that goes on from where it is keeps playing until its new stream is known; a jump stops it here.
      if (!follows) this.holdPicture(video);
      const duration = Math.max(0, (latest.item.duration_ms ?? 0) / 1000);
      const inside = (seconds: number): number => Math.max(0, Math.min(seconds, duration > 0 ? duration - 0.25 : seconds));
      goal = latest.targetSeconds;
      const plan = await this.resolveCompatiblePlan(transfer.url, inside(goal ?? this.globalVideoTime(video)));
      if (revision !== this.videoRevision || this.activeVideo !== video) return;
      if (follows) this.holdPicture(video);
      const landing = inside(goal ?? this.globalVideoTime(video));
      goal = landing;
      // The timeline follows where playback really starts; the stream request
      // carries the seek value that produces it.
      this.restartGoal = exact ? Math.max(landing, plan.start) : plan.start;
      this.compatibleOffset = plan.start;
      this.compatibleSource = transfer.url;
      await new Promise<void>((resolve, reject) => {
        let settled = false;
        const finish = (error?: Error): void => {
          if (settled) return;
          settled = true;
          window.clearTimeout(timeout);
          video.removeEventListener("canplay", ready);
          video.removeEventListener("error", failed);
          if (error) reject(error);
          else resolve();
        };
        const ready = (): void => finish();
        const failed = (): void => finish(new Error("compatible stream failed"));
        const timeout = window.setTimeout(() => finish(new Error("compatible stream timeout")), 20000);
        video.addEventListener("canplay", ready, { once: true });
        video.addEventListener("error", failed, { once: true });
        this.attachCompatibleStream(
          latest.item,
          video,
          compatibleUrl(transfer.url, plan.seek, this.audioTrack, this.session.settings.compatibility_audio_profile, this.activeVideoProfile(), this.compatibleStreamId),
          finish
        );
      });
      // A copied picture starts at a key frame before the goal: a film going on from its own second steps over the rest.
      const ahead = landing - plan.start;
      if (exact && ahead > 0.25 && await this.streamBuffer?.whenLoaded(ahead, 8000)) video.currentTime = ahead;
      if (revision !== this.videoRevision || this.activeVideo !== video) return;
      this.restartGoal = null;
      this.holding = false;
      this.clearStopNote();
      this.setCompatibilityStatus("ready", this.modeDescription("compatible", this.compatibleInfo));
      this.revealAfterVideoFrame(video, revision);
      void this.applySubtitle(video);
      if (this.desiredVideoPlaying) {
        await video.play().catch(() => undefined);
        if (!this.desiredVideoPlaying) video.pause();
      }
    } catch (error) {
      // A jump asked for in the meantime is what matters now.
      if (revision === this.videoRevision && !this.pendingRestart) this.streamFailed(request.item, video, goal, error);
    } finally {
      this.suppressVideoErrors = false;
      this.restartInFlight = false;
      const queued = this.pendingRestart as RestartRequest | null;
      if (queued && revision === this.videoRevision) {
        this.restartTimer = window.setTimeout(() => void this.restartCompatible(), Math.max(180, queued.delay));
      } else if (revision === this.videoRevision) {
        this.activeStage?.classList.remove("is-seeking");
        // The new stream may have broken off already, and a film standing still raises no more events.
        this.followInterruptedStream(request.item, video);
      }
    }
  }

  private revealAfterVideoFrame(video: HTMLVideoElement, revision: number): void {
    const generation = ++this.frameRevealGeneration;
    window.clearTimeout(this.frameRevealTimer);
    const reveal = (): void => {
      if (generation !== this.frameRevealGeneration || revision !== this.videoRevision || this.activeVideo !== video) return;
      window.clearTimeout(this.frameRevealTimer);
      this.quietSwap = false;
      this.removeFreezeFrame();
      this.hidePlaybackState();
    };
    if (typeof video.requestVideoFrameCallback === "function") {
      let frames = 0;
      let firstFrameAt = 0;
      const stableFrame = (now: number): void => {
        if (generation !== this.frameRevealGeneration || revision !== this.videoRevision || this.activeVideo !== video) return;
        if (firstFrameAt === 0) firstFrameAt = now;
        frames += 1;
        // A paused film shows one new picture and no more.
        if (!this.desiredVideoPlaying || (frames >= 4 && now - firstFrameAt >= 180)) {
          reveal();
          return;
        }
        video.requestVideoFrameCallback(stableFrame);
      };
      video.requestVideoFrameCallback(stableFrame);
      this.frameRevealTimer = window.setTimeout(reveal, 5000);
      return;
    }
    window.requestAnimationFrame(reveal);
  }

  /** The file itself cannot be played here: compatibility mode takes over, or the viewer is told what is left. */
  private originalUnplayable(item: MediaItem, video: HTMLVideoElement): void {
    if (this.activeVideo !== video) return;
    if (item.media_kind === "video" && canStreamCompat(this.session)) {
      showToast(t("Ta przeglądarka nie odtwarza tego pliku wprost, więc włączam tryb zgodny."));
      void this.toggleCompatibility({ second: this.originalSource?.second ?? 0, playing: true });
      return;
    }
    const reason = t("Tej przeglądarce brakuje dekodera tego filmu.");
    this.showStopNote(this.canDownload() ? `${reason} ${t("Możesz go pobrać.")}` : reason);
  }

  /** `from`: where the film goes on in the other mode, and whether by itself; unless told, as it stands in this one. */
  private async toggleCompatibility(from?: { second: number; playing: boolean }): Promise<void> {
    const item = this.current;
    const video = this.activeVideo;
    if (!item || !video || item.media_kind !== "video") return;
    const revision = ++this.videoRevision;
    window.clearTimeout(this.restartTimer);
    this.pendingRestart = null;
    const nextMode: VideoMode = this.videoMode === "original" ? "compatible" : "original";
    const previousSource = this.compatibleSource;
    const previousStreamId = this.compatibleStreamId;
    if (nextMode === "compatible") this.compatibleStreamId = randomId();
    const { second: position, playing } = from ?? { second: this.globalVideoTime(video), playing: !video.paused };
    this.compatibilityButton.disabled = true;
    this.compatibilityLabel.textContent = t("Przełączanie…");
    try {
      const transfer = nextMode === "compatible" ? await createStereoTransfer(item.id) : await createFileTransfer(item.id, true);
      if (revision !== this.videoRevision) return;
      const plan = nextMode === "compatible"
        ? await this.resolveCompatiblePlan(transfer.url, position)
        : { seek: position, start: position };
      if (revision !== this.videoRevision) return;
      this.suppressVideoErrors = true;
      this.captureFreezeFrame(video);
      this.releaseVideo(video);
      if (this.videoMode === "compatible") {
        await this.cancelCompatibleStream(previousSource, previousStreamId);
        if (revision !== this.videoRevision) return;
      }
      this.activeVideo = null;
      this.mountVideo(item, transfer.url, nextMode, plan.start, playing, plan.seek);
    } catch {
      if (revision === this.videoRevision) this.setCompatibilityStatus("error", t("Nie udało się uruchomić wybranego trybu."));
    } finally {
      this.suppressVideoErrors = false;
      if (revision === this.videoRevision) {
        this.compatibilityButton.disabled = false;
        this.updateCompatibilityButton();
      }
    }
  }

  private setCompatibilityStatus(state: "working" | "ready" | "error", message: string): void {
    if (!this.compatibilityStatus) return;
    this.compatibilityStatus.classList.remove("is-working", "is-ready", "is-error");
    this.compatibilityStatus.classList.add(`is-${state}`);
    const copy = this.compatibilityStatus.querySelector("p");
    if (copy) copy.textContent = message;
  }

  private captureListenedTime(video: HTMLVideoElement, item: MediaItem): void {
    const now = performance.now();
    if (this.playbackTick > 0 && !video.paused && !video.seeking && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
      this.listenedSeconds += Math.min(1, Math.max(0, (now - this.playbackTick) / 1000));
      this.qualifyPlayback(video, item);
    }
    this.playbackTick = !video.paused && !video.seeking ? now : 0;
  }

  private qualifyPlayback(video: HTMLVideoElement, item: MediaItem): void {
    if (this.playbackStarted) return;
    const itemDuration = Math.max(0, (item.duration_ms ?? 0) / 1000);
    const duration = itemDuration > 0
      ? itemDuration
      : Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
    if (duration <= 0) return;
    const percent = Math.max(1, Math.min(100, Number(this.session.settings.playback_threshold_percent) || 15));
    if (this.listenedSeconds + 0.05 < duration * percent / 100) return;
    this.playbackStarted = true;
    this.record(item, "start", this.globalVideoTime(video));
  }

  private record(item: MediaItem, event: "start" | "progress" | "complete", seconds: number, leaving = false): void {
    const write = (): Promise<void> => recordPlayback(item.id, event, seconds * 1000, leaving)
      .catch(() => undefined)
      .finally(() => { this.unwritten -= 1; });
    this.unwritten += 1;
    // A page that is going away has no time to wait for its turn.
    if (leaving) void write();
    else this.playbackWrites = this.playbackWrites.then(write);
    if (event !== "start") announcePlace(item, seconds * 1000);
  }

  /** Remembers where the film stands once it is `step` seconds away, either way, from what was remembered last. */
  private saveProgress(item: MediaItem, video: HTMLVideoElement, step: number, leaving = false): void {
    if (this.restartGoal !== null || video.ended || video.readyState === HTMLMediaElement.HAVE_NOTHING) return;
    const position = this.globalVideoTime(video);
    if (Math.abs(position - this.lastProgressSent) < step && !(leaving && this.unwritten > 0)) return;
    if (this.placeKept) {
      if (position < this.placeKept.seconds && this.listenedSeconds - this.placeKept.listened < PLACE_KEPT_SECONDS) return;
      this.placeKept = null;
    }
    this.lastProgressSent = position;
    this.record(item, "progress", position, leaving);
  }

  /** "Resumed from 1:10:00", with the way back to the beginning, for as long as somebody may want it. */
  private showResumeNote(item: MediaItem, resumedAt: number): void {
    const video = this.activeVideo;
    if (!video) return;
    const restart = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("seek-back"), el("span", { text: t("Od początku") }));
    restart.addEventListener("click", () => {
      this.clearResumeNote();
      // Pressed by mistake, or for a look: the place is given up only for a film really watched anew.
      this.placeKept = { seconds: resumedAt, listened: this.listenedSeconds };
      this.lastProgressSent = 0;
      if (this.videoMode === "compatible") this.scheduleCompatibleRestart(item, 0, { delay: 0 });
      else video.currentTime = 0;
      if (video.paused) void video.play().catch(() => undefined);
    });
    this.resumeNote = el("div", { className: "viewer__note viewer__note--resumed", attrs: { role: "status" } },
      el("p", { text: t("Wznowiono od {time}", { time: clock(resumedAt) }) }), restart);
    this.activeFrame?.append(this.resumeNote);
    this.resumeNoteTimer = window.setTimeout(() => this.clearResumeNote(), RESUME_NOTE_MS);
  }

  private clearResumeNote(): void {
    window.clearTimeout(this.resumeNoteTimer);
    if (this.resumeNote) dismiss(this.resumeNote);
    this.resumeNote = null;
  }

  private globalVideoTime(video: HTMLVideoElement): number {
    return (this.videoMode === "compatible" ? this.compatibleOffset : 0) + (video.currentTime || 0);
  }

  private updateCompatibilityButton(): void {
    const label = this.videoMode === "compatible" ? t("Odtwórz oryginał") : t("Tryb zgodny");
    this.compatibilityLabel.textContent = label;
    this.compatibilityButton.setAttribute("aria-label", label);
    this.compatibilityButton.title = label;
  }

  private modeDescription(mode: VideoMode, info: CompatibleInfo | null = null): string {
    if (mode === "original") {
      return t("Odtwarzany jest oryginalny plik. Jeżeli film ma obraz, ale nie ma dźwięku, przełącz na tryb zgodny.");
    }
    const videoCopy = this.activeVideoProfile() === "native_copy" && ["hevc", "h265", "h264", "avc1", "av1", "av01", "vp9", "vp09"].includes(info?.video_codec ?? "")
      ? t("Obraz jest przesyłany bez ponownego kodowania.")
      : t("Obraz jest dekodowany sprzętowo i kodowany na bieżąco.");
    const audioCopy = {
      stereo_low: t("Dźwięk jest miksowany do AAC stereo 128 kb/s."),
      stereo_standard: t("Dźwięk jest miksowany do AAC stereo 192 kb/s."),
      stereo_high: t("Dźwięk jest miksowany do AAC stereo 320 kb/s."),
      surround_aac: t("Układ kanałów źródłowych jest zachowywany w wielokanałowym AAC do 512 kb/s (tryb eksperymentalny).")
    }[this.session.settings.compatibility_audio_profile]
      ?? t("Dźwięk jest miksowany do AAC stereo.");
    return `${videoCopy} ${audioCopy}`;
  }

  private activeVideoProfile(): string {
    return this.forceH264Fallback ? "h264_fallback" : this.session.settings.compatibility_video_profile;
  }
  private showPlaybackState(state: "play" | "pause" | "loading", persistent = false): void {
    const overlay = this.playbackState;
    if (!overlay) return;
    window.clearTimeout(this.playbackStateTimer);
    const labels = { play: t("Odtwarzanie"), pause: t("Pauza"), loading: t("Buforowanie") } as const;
    this.playbackStateName = state;
    overlay.className = `viewer__playback-state is-${state} is-visible`;
    overlay.setAttribute("aria-hidden", "false");
    overlay.setAttribute("aria-label", labels[state]);
    // Fresh nodes on every call, so a repeated state restarts its keyframes.
    const stack = el("div", { className: "viewer__playback-state-stack" });
    stack.innerHTML = PLAYBACK_STATE_MARKUP[state];
    overlay.replaceChildren(stack);
    if (!persistent) this.playbackStateTimer = window.setTimeout(() => this.hidePlaybackState(), 720);
  }

  /** Clear a spinner once real frames arrive, without cutting a play/pause flash short. */
  private clearBufferingState(): void {
    if (this.playbackStateName === "loading") this.hidePlaybackState();
  }

  private hidePlaybackState(): void {
    window.clearTimeout(this.playbackStateTimer);
    this.playbackStateName = null;
    this.playbackState?.classList.remove("is-visible");
    this.playbackState?.setAttribute("aria-hidden", "true");
  }

  private captureFreezeFrame(video: HTMLVideoElement): void {
    if (!this.activeFrame || video.videoWidth < 1 || video.videoHeight < 1) return;
    this.removeFreezeFrame();
    const scale = Math.min(1, 1280 / video.videoWidth);
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
    const context = canvas.getContext("2d");
    if (!context) return;
    try {
      context.drawImage(video, 0, 0, canvas.width, canvas.height);
    } catch {
      return;
    }
    canvas.className = "viewer__freeze-frame";
    this.activeFrame.append(canvas);
    this.freezeFrame = canvas;
  }

  private removeFreezeFrame(): void {
    this.freezeFrame?.remove();
    this.freezeFrame = null;
  }

  private releaseVideo(video: HTMLVideoElement): void {
    this.subtitleRevision += 1;
    this.clearSubtitles(video);
    this.streamBuffer?.destroy();
    this.streamBuffer = null;
    this.originalSource?.stop();
    this.originalSource = null;
    video.pause();
    video.removeAttribute("src");
    video.load();
  }

  /**
   * A compatibility stream onto the element: through Media Source with the
   * administrator's lead (stream-buffer.ts), or — no lead set, no Media Source,
   * or a stream whose codecs it refused — as a plain src, as before.
   */
  private attachCompatibleStream(item: MediaItem, video: HTMLVideoElement, url: string, failed: (error: Error) => void): void {
    this.streamBuffer?.destroy();
    this.streamBuffer = null;
    this.streamInterrupted = false;
    // A new source takes the speed back to the default one.
    video.defaultPlaybackRate = video.playbackRate;
    const ahead = this.session.settings.video_buffer_seconds ?? 60;
    if (ahead <= 0 || this.streamBufferRefused || !StreamBuffer.supported()) {
      video.src = url;
      return;
    }
    const buffer = new StreamBuffer(video, url, {
      ahead,
      onUnsupported: () => {
        if (this.streamBuffer !== buffer || this.activeVideo !== video) return;
        buffer.destroy();
        this.streamBuffer = null;
        this.streamBufferRefused = true;
        video.src = url;
      },
      onRefused: (status) => {
        if (this.streamBuffer === buffer && this.activeVideo === video) failed(new StreamRefused(status));
      },
      onInterrupted: () => {
        if (this.streamBuffer !== buffer || this.activeVideo !== video) return;
        this.streamInterrupted = true;
        this.followInterruptedStream(item, video);
      }
    });
    this.streamBuffer = buffer;
    buffer.attach();
  }

  private async cancelCompatibleStream(source = this.compatibleSource, streamId = this.compatibleStreamId): Promise<void> {
    if (!source || !streamId) return;
    const abort = new AbortController();
    const timeout = window.setTimeout(() => abort.abort(), 4000);
    try {
      await fetch(compatibleCancelUrl(source, streamId), {
        method: "DELETE",
        credentials: "same-origin",
        cache: "no-store",
        signal: abort.signal
      });
    } catch {
      // A closed page or an already-ended stream needs no further client recovery.
    } finally {
      window.clearTimeout(timeout);
    }
  }

  /**
   * @param keepFullscreen the stage stays on screen for the film that follows
   *   (open() empties and refills it), so full screen is not given up here
   */
  private async stopVideo(keepFullscreen = false): Promise<void> {
    window.clearTimeout(this.restartTimer);
    window.clearTimeout(this.controlsTimer);
    window.clearTimeout(this.playbackStateTimer);
    window.clearTimeout(this.frameRevealTimer);
    this.frameRevealGeneration += 1;
    this.pendingRestart = null;
    this.restartInFlight = false;
    this.videoRevision += 1;
    const previousSource = this.compatibleSource;
    const previousStreamId = this.compatibleStreamId;
    const previousMode = this.videoMode;
    const previousVideo = this.activeVideo;
    if (previousVideo && this.current) this.saveProgress(this.current, previousVideo, 5);
    if (!keepFullscreen && document.fullscreenElement === this.activeStage) void document.exitFullscreen().catch(() => undefined);
    this.suppressVideoErrors = true;
    if (previousVideo) this.releaseVideo(previousVideo);
    this.suppressVideoErrors = false;
    this.activeVideo = null;
    this.activeStage = null;
    this.activeFrame = null;
    this.playbackState = null;
    this.removeFreezeFrame();
    this.clearStopNote();
    this.clearResumeNote();
    this.streamInterrupted = false;
    this.compatibleSource = "";
    this.compatibleOffset = 0;
    if (previousMode === "compatible") await this.cancelCompatibleStream(previousSource, previousStreamId);
  }

  private async download(): Promise<void> {
    if (!this.current || !this.canDownload()) return;
    try {
      const transfer = await createFileTransfer(this.current.id, false);
      window.location.assign(transfer.url);
    } catch (error) {
      showToast(error instanceof ApiError && (error.status === 429 || error.status === 403)
        ? error.message
        : t("Nie udało się przygotować pobierania."), "error");
    }
  }

  private canDownload(): boolean {
    return can(this.session, "can_download_file");
  }
}
