/** What a visualizer remembers in this browser. The storage may be refused (a private window) or full: then nothing is remembered. */

/** The visualizer chosen, for the panel, its engine and Internal, which took over some that had names of their own. */
export const VISUALIZER_KEY = "media-visualizer-mode";

export function readStored(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

/** `null` forgets the key. */
export function writeStored(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch { /* nothing is remembered then */ }
}
