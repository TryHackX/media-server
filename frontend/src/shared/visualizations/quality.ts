import { readStored, writeStored } from "./storage";

/**
 * How much work the pictures may give this device: as much as it manages ("auto"), little ("low": a
 * small picture), or whatever it takes ("full": nothing is made smaller, and Auto shows every preset).
 */
export type Quality = "auto" | "low" | "full";

export const QUALITIES: readonly Quality[] = ["auto", "low", "full"];
const KEY = "media-visualizer-quality";
let chosen: Quality | null = null;

export function quality(): Quality {
  return chosen ??= QUALITIES.find((each) => each === readStored(KEY)) ?? "auto";
}

export function setQuality(next: Quality): void {
  chosen = next;
  writeStored(KEY, next === "auto" ? null : next);
}
