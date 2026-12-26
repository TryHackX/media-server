import { currentLocale, t } from "../i18n";

/** One selectable track as the transfer service found it. */
export interface CompatibleTrack {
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
  /** What the file calls it ("Lektor"), or what a sidecar's name said after the film's own name. */
  title?: string;
  /** Subtitles only: a picture of text (PGS/VobSub) rather than text. */
  image?: boolean;
}

export interface CompatibleInfo {
  duration_seconds: number | null;
  video_codec?: string | null;
  video_transcoded?: boolean;
  audio_tracks: CompatibleTrack[];
  subtitle_tracks: CompatibleTrack[];
}

/**
 * Track rates are hundreds of kb/s, where megabits would read as "0.1". Below a kilobit the figure belongs to a
 * subtitle stream — real containers report tens of bits per second there — and "0 kb/s" tells nobody anything.
 */
export function kilobits(bits: number): string | null {
  return bits >= 1000 ? `${Math.round(bits / 1000)} kb/s` : null;
}

/** "5.1" reads faster than "6 kanałów" for anyone choosing a track. */
export function channelLayout(channels: number): string | null {
  const layouts: Record<number, string> = { 1: "mono", 2: "stereo", 6: "5.1", 8: "7.1" };
  return layouts[channels] ?? null;
}

function languageIn(locale: string, code: string): string | undefined {
  try { return new Intl.DisplayNames([locale], { type: "language", fallback: "none" }).of(code); } catch { return undefined; }
}

/** A file's language code spelled out in the reader's language; the code itself when it is nobody's. */
export function languageName(code: string): string {
  const name = languageIn(currentLocale(), code);
  return name ? name.charAt(0).toLocaleUpperCase(currentLocale()) + name.slice(1) : code.toUpperCase();
}

/** "ger", "deu" and "de" are one language, and so are "por" and "pt-BR". */
export function sameLanguage(left: string, right: string): boolean {
  const [one, other] = [left, right].map((code) => {
    try { return Intl.getCanonicalLocales(code)[0]?.split("-")[0] ?? code; } catch { return code.toLowerCase(); }
  });
  return one === other;
}

/** Whether a track's name only says again what stands beside it: "Polski", "English", "AC3 5.1". */
function saidAlready(title: string, language: string, sound: string): boolean {
  const same = (words: string | undefined): boolean => words?.toLowerCase() === title.toLowerCase();
  return same(sound) || ["pl", "en", language].some((locale) => same(languageIn(locale, language)));
}

/** The line under the two selectors, which says only what is true of this film. */
export function subtitleNote(tracks: CompatibleTrack[]): string {
  const parts = [t("Napisy działają niezależnie od języka dźwięku.")];
  if (tracks.some((track) => track.source === "external")) {
    parts.push(t("Pliki .srt/.ass leżące obok filmu są na liście."));
  }
  if (tracks.some((track) => track.image === true)) {
    parts.push(t("Napisy obrazkowe (PGS/VobSub) pokazujemy jako obraz — pierwszy wybór przygotowuje je i chwilę trwa."));
  }
  return parts.join(" ");
}

/** Name one selectable track the way somebody choosing between them reads it: the language and the name first, then how good it is. */
export function compatibleTrackLabel(track: CompatibleTrack, fallback: string): string {
  const title = track.title?.trim() ?? "";
  const sound = [track.codec?.toUpperCase(), track.channel_layout].filter(Boolean).join(" ");
  const parts = [
    track.language && track.language !== "und" ? languageName(track.language) : t("Nieznany język"),
    title && !saidAlready(title, track.language, sound) ? title : null,
    sound,
    track.bitrate_kbps ? `${track.bitrate_kbps} kb/s` : null,
    track.default ? t("domyślna") : null,
    track.forced ? t("wymuszone") : null
  ].filter(Boolean) as string[];
  return parts.length > 1 ? parts.join(" · ") : fallback;
}
