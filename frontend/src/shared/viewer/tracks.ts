import { t } from "../i18n";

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
  /** Subtitles only: whatever the sidecar's name said after the film's own name. */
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

/** Subtitle language codes spelled out. */
export function languageName(code: string): string {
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

/** Name one selectable track the way somebody choosing between them reads it: the language first, then how many channels, then how good it is. */
export function compatibleTrackLabel(track: CompatibleTrack, fallback: string): string {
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
