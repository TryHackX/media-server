/**
 * Where the tab stands in its history, and what its Back button does.
 *
 * Every page, folder and playlist is a place: an entry with a number of its own,
 * under which the scroll it was left at is kept. A browser puts a scroll back
 * only while the page still has its height, and here the content arrives later —
 * so whoever draws a place asks for it (`keptScroll`).
 *
 * What opens over a place — a film, the queue, a dialog, a phone's sheet — is a
 * layer: one more entry with the same address. Back then takes the top one away
 * and leaves the place where it is. Closed by its own button, a layer takes its
 * entry with it (`match` keeps the two counts equal).
 */
interface Entry {
  place: number;
  layer: number;
}

const SCROLLS = "media-scroll";
const MOST_KEPT = 60;
/** How long a layer that Back has closed may take to go: a sheet slides away first. */
const CLOSING_MS = 700;

const scrolls = storedScrolls();
const layers: (() => void)[] = [];
let place = adopt();
/** The history is being moved by `match`, not by the visitor; settles when it has arrived. */
let returning: { arrived: Promise<void>; done: () => void } | null = null;

function storedScrolls(): Map<number, number> {
  try {
    const stored = JSON.parse(sessionStorage.getItem(SCROLLS) ?? "[]") as unknown;
    return new Map(Array.isArray(stored) ? stored as [number, number][] : []);
  } catch { return new Map(); }
}

function entry(): Entry | null {
  const state = window.history.state as Partial<Entry> | null;
  return typeof state?.place === "number" ? { place: state.place, layer: Number(state.layer) || 0 } : null;
}

/** The number of the entry the tab stands on; one the application did not make gets its own now. */
function adopt(): number {
  const known = entry();
  if (known) return known.place;
  const made: Entry = { place: Date.now(), layer: 0 };
  window.history.replaceState(made, "");
  return made.place;
}

function keepScroll(): void {
  scrolls.set(place, window.scrollY);
}

/** As many entries above the place as there are things open over it. */
function match(): void {
  if (returning) return;
  const stands = entry();
  const above = stands?.place === place ? stands.layer : 0;
  if (above > layers.length) {
    let done = (): void => undefined;
    const arrived = new Promise<void>((resolve) => { done = resolve; });
    returning = { arrived, done };
    window.history.go(layers.length - above);
    return;
  }
  for (let layer = above + 1; layer <= layers.length; layer += 1) window.history.pushState({ place, layer }, "");
}

const closeFrom = (count: number): void => layers.slice(count).reverse().forEach((close) => close());

window.addEventListener("popstate", (event) => {
  const moved = returning;
  returning = null;
  const stands = entry();
  if (stands?.place === place) {
    // Nobody else's business: the page stays (the router listens after this).
    event.stopImmediatePropagation();
    if (moved) match();
    else {
      closeFrom(stands.layer);
      window.setTimeout(match, CLOSING_MS);
    }
  } else {
    keepScroll();
    place = adopt();
    closeFrom(0);
    window.setTimeout(match);
  }
  moved?.done();
});
window.addEventListener("pagehide", () => {
  keepScroll();
  try { sessionStorage.setItem(SCROLLS, JSON.stringify([...scrolls].slice(-MOST_KEPT))); } catch { /* pamięć przeglądarki może być niedostępna */ }
});
// Loaded again with something open over the page: it is not open any more, and nor is its entry.
window.addEventListener("load", () => window.setTimeout(match), { once: true });

/** Something opened over the page; `close` is what Back does to it (it may ask first). Returns what to call once it has closed. */
export function openLayer(close: () => void): () => void {
  layers.push(close);
  match();
  return () => {
    const at = layers.indexOf(close);
    if (at < 0) return;
    layers.splice(at, 1);
    window.setTimeout(match);
  };
}

/** A new place, one entry further. What was open over the old one closes, and its entry becomes the new place's. */
export async function goTo(url: URL): Promise<void> {
  while (returning) await returning.arrived;
  keepScroll();
  const above = entry()?.layer ?? 0;
  place = Math.max(Date.now(), place + 1);
  const made: Entry = { place, layer: 0 };
  if (above > 0) window.history.replaceState(made, "", url);
  else window.history.pushState(made, "", url);
  closeFrom(0);
}

/** The same place under another address: a filter, a search, a section opened. */
export function renamePlace(url: URL | string): void {
  window.history.replaceState(window.history.state, "", url);
}

/** Where the place on screen was scrolled to when it was left; undefined for a new one. */
export function keptScroll(): number | undefined {
  return scrolls.get(place);
}
