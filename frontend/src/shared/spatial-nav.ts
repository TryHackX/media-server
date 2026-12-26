import { isTelevision } from "./device-label";
import { prefersReducedMotion } from "./motion";

export interface Box { left: number; top: number; right: number; bottom: number }
export type Way = "left" | "right" | "up" | "down";

const WAYS: Record<string, Way> = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down" };
/** How much worse a step aside is than a step ahead. */
const ASIDE = 3;

/** A box as it lies for somebody going right, whichever way they go. */
function turned({ left, top, right, bottom }: Box, way: Way): Box {
  if (way === "right") return { left, top, right, bottom };
  if (way === "left") return { left: -right, top, right: -left, bottom };
  return way === "down" ? { left: top, top: left, right: bottom, bottom: right } : { left: -bottom, top: left, right: -top, bottom: right };
}

/** Which of the boxes an arrow leads to from here, -1 for none. */
export function nearest(from: Box, boxes: readonly Box[], way: Way): number {
  const here = turned(from, way);
  // Ahead begins behind the middle of this one: neighbours overlap by a shadow or a border.
  const ahead = boxes.map((box, index) => ({ index, box: turned(box, way) }))
    .filter(({ box }) => box.left >= (here.left + here.right) / 2 && box.right > here.right)
    .map(({ index, box }) => ({
      index, box, far: Math.max(0, box.left - here.right), aside: Math.max(0, box.top - here.bottom, here.top - box.bottom),
      off: Math.abs(box.top + box.bottom - here.top - here.bottom)
    }));
  const along = way === "left" || way === "right";
  // Up and down lead to the next row, however short it is, and there to what is most in line; a row is what stands
  // beside the nearest thing. To the right of a row's end there is nothing, not something in another row.
  const closest = Math.min(...ahead.map(({ far }) => far));
  const edge = Math.min(...ahead.filter(({ far }) => far === closest).map(({ box }) => box.right));
  const wanted = along ? ahead.filter(({ aside }) => way === "left" || aside === 0) : ahead.filter(({ box }) => box.left < edge);
  const cost = ({ far, aside, off }: (typeof ahead)[number]): number => (along ? far : 0) + ASIDE * aside + off / 20;
  return wanted.reduce<(typeof ahead)[number] | null>((best, one) => (best === null || cost(one) < cost(best) ? one : best), null)?.index ?? -1;
}

/** A card is one stop, its picture; what else is on it is for a pointer and for Tab. */
const CARD = ".media-card, .shelf-card, .home-pick, .collection-card";
const CARD_STOP = ":is(.media-card__open, .shelf-card__open, .home-pick__open, .collection-card__link)";
const STOP = `:is(a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, [role="slider"]):not([tabindex="-1"], :is(${CARD}) *)`;
const USABLE = ':not([inert] *, [aria-hidden="true"] *)';

/** The parts of the window; an arrow stays in one for as long as there is something that way. */
const MENU = ".sidebar";
const REGION = `${MENU}, header, main, .audio-dock`;

const boxOf = (stop: Element): Box => (stop.closest(CARD) ?? stop).getBoundingClientRect();
const isShown = (stop: Element): boolean => stop.checkVisibility?.({ visibilityProperty: true }) ?? stop.getClientRects().length > 0;

/** Whether what holds the focus has a use of its own for the arrow. */
function keeps(here: HTMLElement, way: Way): boolean {
  const along = way === "left" || way === "right";
  if (here.matches('[role="slider"], input[type="range"]')) return along;
  if (here.matches("textarea") || here.isContentEditable) return true;
  if (here.matches("input:not([type='checkbox'], [type='radio'], [type='button'], [type='file'])")) return along && (here as HTMLInputElement).value !== "";
  // With the film itself, or its play button, the arrows wind it (film-keys.ts).
  return along && here.closest(".viewer") !== null && here.matches("video, .viewer, .player-control--primary");
}

/** Where to begin: the first card in sight, or whatever the page begins with. */
function first(stops: HTMLElement[]): HTMLElement | null {
  const inSight = stops.filter((stop) => stop.closest("main, [aria-modal='true']") && boxOf(stop).top >= 0 && boxOf(stop).top < window.innerHeight);
  return inSight.find((stop) => stop.matches(CARD_STOP)) ?? inSight[0] ?? stops[0] ?? null;
}

/**
 * From one part of the window to another. The menu is left of everything and nothing is above or under it, so nobody
 * who only wanted to go further down signs out.
 */
function leave(here: HTMLElement, stops: HTMLElement[], way: Way): HTMLElement | null {
  const inMenu = here.closest(MENU) !== null;
  if (way === "right" ? !inMenu : inMenu) return null;
  const others = stops.filter((stop) => (stop.closest(MENU) !== null) === (way === "left"));
  return way === "right" ? first(others) : others[nearest(boxOf(here), others.map(boxOf), way)] ?? null;
}

/** Where an arrow leads; null when there is nothing that way, and the page may scroll. A thing can name its own: `data-nav-down="…"`. */
function next(here: HTMLElement | null, way: Way, selector: string): HTMLElement | null {
  const named = here?.getAttribute(`data-nav-${way}`);
  const told = named ? document.querySelector<HTMLElement>(named) : null;
  if (told && isShown(told)) return told;
  const stops = Array.from((document.fullscreenElement ?? document).querySelectorAll<HTMLElement>(selector + USABLE)).filter((stop) => stop !== here && isShown(stop));
  // A heading that a new page gave the focus to is nowhere yet.
  if (here && isShown(here) && (here.matches(selector) || here.closest(CARD))) {
    const region = here.closest(REGION);
    const near = stops.filter((stop) => stop.closest(REGION) === region), far = stops.filter((stop) => !near.includes(stop));
    return near[nearest(boxOf(here), near.map(boxOf), way)] ?? leave(here, far, way);
  }
  return first(stops);
}

/**
 * The arrow keys walk the page: on a television everywhere, elsewhere from card to card once the keyboard has got to
 * one, so that they still scroll for whoever reads. Whatever has a use of its own for an arrow answers it first.
 */
export function walkWithArrows(): void {
  const television = isTelevision();
  document.documentElement.classList.toggle("is-television", television);
  const walk = (event: KeyboardEvent): void => {
    const way = WAYS[event.key];
    if (!way || event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return;
    const active = document.activeElement;
    const here = active instanceof HTMLElement && active !== document.body ? active : null;
    if (television ? here && keeps(here, way) : !here?.matches(`${CARD_STOP}:focus-visible`)) return;
    const target = next(here, way, television ? `:is(${CARD_STOP}, ${STOP})` : CARD_STOP);
    if (!target) return;
    event.preventDefault();
    event.stopPropagation();
    target.focus({ preventScroll: true });
    target.scrollIntoView({ block: "center", inline: "center", behavior: prefersReducedMotion() ? "auto" : "smooth" });
  };
  document.addEventListener("keydown", walk);
  if (!television) return;
  // A slider takes all four arrows, and nobody could leave it with a remote.
  document.addEventListener("keydown", (event) => {
    if (["ArrowUp", "ArrowDown"].includes(event.key) && event.target instanceof Element && event.target.matches('[role="slider"], input[type="range"]')) walk(event);
  }, { capture: true });
}
