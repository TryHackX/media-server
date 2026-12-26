import { version } from "../../../package.json";
import { isHidden } from "./rude-names";
import { readStored, writeStored } from "./storage";

/**
 * The presets of one visualizer that failed in this browser: its list and Auto pass them over. They
 * get another chance with the next version of the site, after a month, or when the listener brings
 * them back in the panel. Only a preset's own failure belongs here, never the network's or the
 * graphics card's.
 */
export interface FailedPresets {
  readonly size: number;
  /** Whether a preset is left out: it failed, or its name is hidden (rude-names.ts). */
  has(id: string): boolean;
  /**
   * `doubtful`: a browser short of memory fails the same way. The preset is passed over on this
   * visit, and remembered only when it fails on a later one too; when many fail on one visit, it is
   * the browser, and none of them is remembered.
   */
  add(id: string, doubtful?: boolean): void;
  clear(): void;
}

const DAY_MS = 86_400_000;
const KEPT_DAYS = 30;
/** Doubtful presets failing on one visit that still say something about the presets. */
const DOUBTFUL = 3;
const today = (): number => Math.floor(Date.now() / DAY_MS);

/** The lists of earlier versions: a lost graphics card had filled them with good presets. */
const FORMER_KEYS = ["media-visualizer-failed-presets", "media-visualizer-failed-shaders", "media-visualizer-failed-avs", "media-visualizer-failed-avs:2", "media-visualizer-failed-voltviz"];
let cleaned = false;

/** The day each preset failed: those left out, and the doubtful ones that failed once. */
type Kept = Record<"failed" | "once", Record<string, number>>;

/** What the browser keeps, from this version of the site and the last month. */
function stored(key: string): Kept {
  let kept: Partial<Kept & { version: string }> = {};
  try {
    kept = (JSON.parse(readStored(key) ?? "{}") ?? {}) as typeof kept;
  } catch { /* unreadable: nothing failed */ }
  const recent = (days: Record<string, number> = {}): Record<string, number> => Object.fromEntries(
    Object.entries(days).filter(([, day]) => kept.version === version && today() - day < KEPT_DAYS)
  );
  return { failed: recent(kept.failed), once: recent(kept.once) };
}

const lists = new Map<string, FailedPresets>();

/** One list per visualizer and page, so the visualizer, the search and the panel see the same one. */
export function failedPresets(visualizer: string): FailedPresets {
  const existing = lists.get(visualizer);
  if (existing) return existing;
  if (!cleaned) for (const key of FORMER_KEYS) writeStored(key, null);
  cleaned = true;
  const key = `media-visualizer-failed:${visualizer}`;
  const before = stored(key);
  const failed = new Set(Object.keys(before.failed));
  const earlier = new Set(Object.keys(before.once));
  const doubted = new Set<string>();
  const list: FailedPresets = {
    get size() {
      return failed.size;
    },
    has: (id) => failed.has(id) || isHidden(id),
    add(id, doubtful = false) {
      if (failed.has(id)) return;
      failed.add(id);
      if (doubtful) doubted.add(id);
      // Read again: another tab may have added its own since this page opened.
      const now = stored(key);
      if (!doubtful || earlier.has(id)) now.failed[id] = today();
      else now.once[id] = today();
      if (doubted.size > DOUBTFUL) {
        for (const each of doubted) {
          delete now.failed[each];
          delete now.once[each];
        }
      }
      writeStored(key, JSON.stringify({ version, ...now }));
    },
    clear() {
      failed.clear();
      earlier.clear();
      doubted.clear();
      writeStored(key, null);
    }
  };
  lists.set(visualizer, list);
  return list;
}

/**
 * The presets of one visualizer this device could not keep up with (choice.ts). They stay in the list,
 * and only Auto passes them over, for a month: the device may have been busy with something else.
 */
export interface HeavyPresets {
  has(id: string): boolean;
  add(id: string): void;
  /** It was the device after all. */
  forget(ids: readonly string[]): void;
}

export function heavyPresets(visualizer: string): HeavyPresets {
  const key = `media-visualizer-heavy:${visualizer}`;
  const heavy = new Set(Object.keys(stored(key).failed));
  const keep = (change: (days: Record<string, number>) => void): void => {
    const { failed: days } = stored(key);
    change(days);
    writeStored(key, Object.keys(days).length ? JSON.stringify({ version, failed: days }) : null);
  };
  return {
    has: (id) => heavy.has(id),
    add(id) {
      heavy.add(id);
      keep((days) => { days[id] = today(); });
    },
    forget(ids) {
      for (const id of ids) heavy.delete(id);
      keep((days) => { for (const id of ids) delete days[id]; });
    }
  };
}
