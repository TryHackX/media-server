import type { MediaItem } from "./types";

/** Between these parts of its length a film counts as left in the middle (LibraryBrowser::withSavedPositions). */
const FLOOR = 0.02;
const CEILING = 0.95;

/** How far on the place in a film or a recording is remembered while nobody touches it. */
export const PROGRESS_SECONDS = 20;

export type SavedPlace = Pick<MediaItem, "id" | "position_ms" | "progress">;

/** Where a film stopped at `positionMs` is said to have been left: nowhere at its very start and in its credits. */
export function savedPlace(item: Pick<MediaItem, "id" | "duration_ms">, positionMs: number): SavedPlace {
  const part = item.duration_ms ? positionMs / item.duration_ms : 0;
  const left = part >= FLOOR && part <= CEILING;
  return { id: item.id, position_ms: left ? Math.round(positionMs) : undefined, progress: left ? part : undefined };
}

/** Tells the page that a film stands elsewhere now: its cards draw their line from it, and open it there. */
export function announcePlace(item: MediaItem, positionMs: number): void {
  const place = savedPlace(item, positionMs);
  Object.assign(item, place);
  document.dispatchEvent(new CustomEvent("media:place-changed", { detail: place }));
}
