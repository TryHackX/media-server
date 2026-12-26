import type { MediaItem } from "./types";

type Track = Pick<MediaItem, "mime_type" | "audio_codec">;

/** Whether the browser says it cannot play the track. ALAC hides in the same .m4a as AAC, so the sound inside is named too. */
export function isForeign(media: HTMLMediaElement, { mime_type: kind, audio_codec: codec }: Track): boolean {
  return Boolean(kind) && media.canPlayType(codec === "alac" ? `${kind}; codecs="alac"` : kind!) === "";
}

/** The same track made playable by the server, under the same ticket. */
export function convertedUrl(url: string): string {
  return url.replace("/v1/files/", "/v1/audio/");
}
