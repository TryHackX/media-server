import type { UserPreferences } from "../types";
import { sameLanguage, type CompatibleInfo, type CompatibleTrack } from "./tracks";

/** What is kept of a chosen track (TrackChoices.php): the words it was chosen by, because the next film has it in another place. */
export interface TrackWords {
  language: string;
  title: string;
  layout: string;
  forced: boolean;
  image: boolean;
}

/** What an account watches a folder of films with; null where it never chose. */
export interface RememberedTracks {
  audio: TrackWords | null;
  subtitles: TrackWords | { off: true } | null;
}

/** By how much this account moves a track of subtitles in one film: later above zero, earlier below. */
export type SubtitleShift = TrackWords & { shift_ms: number };

export function shiftOf(shifts: readonly SubtitleShift[], track: CompatibleTrack | undefined): number {
  if (!track) return 0;
  const words = wordsOf(track);
  const keys = Object.keys(words) as (keyof TrackWords)[];
  return (shifts.find((one) => keys.every((key) => one[key] === words[key]))?.shift_ms ?? 0) / 1000;
}

export function wordsOf(track: CompatibleTrack): TrackWords {
  return {
    language: track.language, title: track.title ?? "", layout: track.channel_layout ?? "",
    forced: track.forced === true, image: track.image === true
  };
}

const commentary = (track: CompatibleTrack): boolean => /koment|comment/i.test(track.title ?? "");

/** How much two names of tracks have in common: "Lektor" is "Lektor", and nearly "Lektor PL". */
function sameName(left: string, right: string): number {
  const [one, other] = [left, right].map((name) => name.trim().toLowerCase());
  if (one === other) return 4;
  return one && other && (one!.includes(other!) || other!.includes(one!)) ? 3 : 0;
}

/** The track most like the remembered one; null when none speaks its language, or only as the lines a forced track has. */
function alike(tracks: CompatibleTrack[], wanted: TrackWords): CompatibleTrack | null {
  let best: { track: CompatibleTrack; likeness: number } | null = null;
  for (const track of tracks) {
    const words = wordsOf(track);
    if (!sameLanguage(words.language, wanted.language) || words.forced !== wanted.forced) continue;
    const likeness = sameName(words.title, wanted.title) + (words.image === wanted.image ? 2 : 0) + (words.layout === wanted.layout ? 1 : 0);
    if (!best || likeness > best.likeness) best = { track, likeness };
  }
  return best?.track ?? null;
}

/** The first track in a language, a picture only when there is no text, and never somebody talking over the film. */
function spokenIn(tracks: CompatibleTrack[], language: string, forced = false): CompatibleTrack | null {
  const own = tracks.filter((track) => sameLanguage(track.language, language) && (track.forced ?? false) === forced && !commentary(track));
  return own.find((track) => !track.image) ?? own[0] ?? null;
}

export function anythingToChoose(remembered: RememberedTracks, languages: Required<UserPreferences>["tracks"]): boolean {
  return Boolean(remembered.audio ?? remembered.subtitles) || languages.audio !== "" || languages.subtitles !== "";
}

/**
 * The tracks a film starts with: what was chosen in its folder, then the account's languages, then the file's first
 * sound and no subtitles. Subtitles in the language that is heard are shown only where another one is spoken.
 */
export function startingTracks(info: CompatibleInfo, remembered: RememberedTracks, languages: Required<UserPreferences>["tracks"]): { audio: number; subtitles: number } {
  const audio = (remembered.audio && alike(info.audio_tracks, remembered.audio))
    ?? (languages.audio ? spokenIn(info.audio_tracks, languages.audio) : null) ?? info.audio_tracks[0] ?? null;
  const usual = (): CompatibleTrack | null => languages.subtitles
    ? spokenIn(info.subtitle_tracks, languages.subtitles, audio !== null && sameLanguage(audio.language, languages.subtitles))
    : null;
  const chosen = remembered.subtitles;
  const subtitles = chosen && "off" in chosen ? null : (chosen && alike(info.subtitle_tracks, chosen)) ?? usual();
  return { audio: audio?.index ?? 0, subtitles: subtitles?.index ?? -1 };
}
