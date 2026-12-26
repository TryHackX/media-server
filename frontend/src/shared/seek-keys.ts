/**
 * What a key does on a player's time bar. The range itself moves by its own step — a thousandth of a track, a
 * hundredth of a second of a film — which is nowhere for an arrow key.
 */
export function seekByKey(key: string, position: number, duration: number, step: number, page: number): number | null {
  const by = { ArrowLeft: -step, ArrowDown: -step, ArrowRight: step, ArrowUp: step, PageDown: -page, PageUp: page }[key];
  if (by !== undefined) return Math.min(duration, Math.max(0, position + by));
  if (key === "Home") return 0;
  return key === "End" ? duration : null;
}
