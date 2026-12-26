import { t } from "../i18n";
import type { UserPreferences } from "../types";
import { compatibleInfoUrl, subtitleUrl } from "./addresses";
import { compatibleTrackLabel, type CompatibleInfo, type CompatibleTrack } from "./tracks";
import { shiftOf, startingTracks, type RememberedTracks, type SubtitleShift } from "./track-choice";

/** What the server says of a film that is played as it is. */
export interface OriginalFilm {
  /** The address of the subtitle files beside it, a ticket with an end. */
  subtitles?: string;
  tracks?: RememberedTracks;
  shifts?: SubtitleShift[];
}

/** Subtitle files that lie beside a film played as it is: the browser's own player shows them, and they are chosen in its own menu. Says how many there are. */
export async function addSubtitlesBeside(video: HTMLVideoElement, film: OriginalFilm, remembered: RememberedTracks,
  languages: Required<UserPreferences>["tracks"], chosen: (track: CompatibleTrack | null) => void, signal: AbortSignal): Promise<number> {
  const source = film.subtitles;
  if (!source) return 0;
  const response = await fetch(compatibleInfoUrl(source), { credentials: "same-origin", cache: "no-store", signal });
  if (!response.ok) return 0;
  const info = await response.json() as CompatibleInfo;
  const start = startingTracks(info, remembered, languages).subtitles;
  const offered = info.subtitle_tracks.map((track) => {
    const element = document.createElement("track");
    element.kind = "subtitles";
    element.label = compatibleTrackLabel(track, t("Napisy {number}", { number: track.index + 1 }));
    element.srclang = track.language || "und";
    element.default = track.index === start;
    element.src = subtitleUrl(source, track.index, 0);
    element.addEventListener("load", () => {
      const late = shiftOf(film.shifts ?? [], track);
      for (const cue of late === 0 ? [] : Array.from(element.track.cues ?? [])) {
        const [from, to] = [cue.startTime + late, cue.endTime + late];
        // A line may not end before it begins, whichever is set first.
        cue.endTime = Math.max(to, cue.startTime);
        cue.startTime = Math.max(0, from);
        cue.endTime = Math.max(0, to);
      }
    }, { once: true });
    video.append(element);
    return { track, element };
  });
  let shown = start;
  video.textTracks.addEventListener("change", () => {
    const now = offered.find(({ element }) => element.track.mode === "showing")?.track ?? null;
    if ((now?.index ?? -1) === shown) return;
    shown = now?.index ?? -1;
    chosen(now);
  }, { signal });
  return offered.length;
}
