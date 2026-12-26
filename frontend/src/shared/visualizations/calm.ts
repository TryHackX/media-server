import { readStored, writeStored } from "./storage";

/**
 * The calm mode of the visualizers, for whom flashes or strong motion are bad: on while the system
 * asks for less motion, unless the listener has set it in the panel. It may change while they play.
 */
const KEY = "media-visualizer-calm";
const listeners = new Set<() => void>();
const notify = (): void => {
  for (const listener of listeners) listener();
};
let system: MediaQueryList | null = null;

function systemAsks(): boolean {
  if (!system && typeof window.matchMedia === "function") {
    system = window.matchMedia("(prefers-reduced-motion: reduce)");
    system.addEventListener("change", notify);
  }
  return system?.matches ?? false;
}

let own: string | null | undefined;

export function calmMode(): boolean {
  if (own === undefined) own = readStored(KEY);
  return own === null ? systemAsks() : own === "1";
}

/** The panel's switch. Set to what the system asks for anyway, it follows the system from then on. */
export function setCalmMode(on: boolean): void {
  own = on === systemAsks() ? null : on ? "1" : "0";
  writeStored(KEY, own);
  notify();
}

export function onCalmChange(listener: () => void): () => void {
  systemAsks();
  listeners.add(listener);
  return () => listeners.delete(listener);
}
