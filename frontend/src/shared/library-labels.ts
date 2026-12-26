import type { MediaKind } from "./types";

/** The library page's small answers that need no page: what an address parameter means, how a decade or a picture is named. */

/** A positive whole number out of an address parameter, or null. */
export function positiveId(value: string | null): number | null {
  if (value === null || value.trim() === "") return null;
  const number = Number(value);
  return Number.isSafeInteger(number) && number > 0 ? number : null;
}

/** "1990–1999": a decade needs no word, and so no translation ("1990s" was English in every language). */
export function decadeLabel(decade: number | string): string {
  const start = Number(decade);
  return Number.isFinite(start) && String(decade).trim() !== "" ? `${start}–${start + 9}` : String(decade);
}

/**
 * How a film's picture is worth naming on a card: a 2,35:1 film is 1920×800 rather than 1920×1080, and one held
 * upright 1080×1920, so the longer side or the shorter one decides. The filter counts films by the same numbers
 * (LibraryBrowser::PICTURE_CLASSES).
 */
export function resolutionLabel(item: { video_width?: number | null; video_height?: number | null }): string | null {
  const width = item.video_width ?? 0;
  const height = item.video_height ?? 0;
  if (width <= 0 || height <= 0) return null;
  const longer = Math.max(width, height);
  const shorter = Math.min(width, height);
  const classes: Array<[string, number, number]> = [["8K", 7000, 4000], ["4K", 3400, 1800], ["2K", 2400, 1300], ["1080p", 1800, 1000], ["720p", 1200, 700]];
  return classes.find(([, long, short]) => longer >= long || shorter >= short)?.[0] ?? `${width}×${height}`;
}

/**
 * The same, for a mark laid on the picture itself: only a class with a name ("4K", "1080p"). A picture below 720p
 * has none — "640×480" over a still is a measurement, not something a viewer chooses a film by; the exact size
 * stays in the film's details.
 */
export function resolutionBadge(item: { video_width?: number | null; video_height?: number | null }): string | null {
  const label = resolutionLabel(item);
  return label !== null && !label.includes("×") ? label : null;
}

/** The icon a file is shown with (a name from shared/icons.ts). */
export function itemIconName(item: { media_kind: string; file_extension?: string | null }): "music" | "film" | "image" | "magnet" | "archive" | "file" {
  if (item.media_kind === "audio") return "music";
  if (item.media_kind === "video") return "film";
  if (item.media_kind === "image") return "image";
  if (item.file_extension === "torrent") return "magnet";
  if (["zip", "rar", "7z"].includes(item.file_extension ?? "")) return "archive";
  return "file";
}

/** Whether the server draws a picture for a file of this kind. */
export function supportsThumbnail(kind: MediaKind | null): kind is "audio" | "image" | "video" {
  return kind === "audio" || kind === "image" || kind === "video";
}
