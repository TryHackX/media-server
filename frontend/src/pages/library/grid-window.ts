import { el, placeChildren } from "../../shared/dom";
import { formatCount } from "../../shared/format";
import { t } from "../../shared/i18n";
import type { Previews } from "./previews";

/** How many cards are on the page at once, and how far the window moves when it runs out. */
const WINDOW_SIZE = 240;
const WINDOW_STEP = 96;

interface GridWindowOptions {
  grid: HTMLElement;
  previews: Previews;
  /** What an empty listing says. */
  emptyText: () => string;
  /** Whether the server has more of this listing than the cards held here. */
  hasMore: () => boolean;
  /** Ask for the next part of the listing; settles when its cards have been added, false when they did not come. */
  loadNextPage: () => Promise<boolean>;
}

interface GridWindow {
  /**
   * Every card of the listing, drawn or not. The page fills it, adds to it and
   * may reorder it; `draw` then shows the part the window stands on.
   */
  cards: HTMLElement[];
  /** The first card that is drawn. */
  start: number;
  /** Put the window on the page; with a key, keep that card where it was on screen. */
  draw(preserveKey?: string, preserveTop?: number): void;
  dispose(): void;
}

/** Name a card, so the window can find it again after it has redrawn. */
export function markCard(card: HTMLElement, key: string): HTMLElement {
  card.dataset.windowKey = key;
  return card;
}

/**
 * The part of a long listing that is on the page. A folder of twelve thousand tracks is not twelve thousand cards
 * in the document: 240 are, and a control at either end moves the window — pressed by hand, or by itself when it
 * scrolls near (an observer presses it). Moving it keeps the card under the reader's eye where it was, and the
 * focus on whatever had it: a card that stays is never taken out of the page.
 */
export function createGridWindow(options: GridWindowOptions): GridWindow {
  const { grid, previews } = options;
  let busy = false;
  const cardKey = (card: HTMLElement, fallback: number): string => card.dataset.windowKey ?? `card:${fallback}`;
  const observer = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
    if (busy) return;
    const target = entries.find((entry) => entry.isIntersecting)?.target;
    if (target instanceof HTMLButtonElement) target.click();
  }, { rootMargin: "700px 0px" }) : null;

  const control = (press: () => void): HTMLButtonElement => {
    const button = el("button", { className: "media-grid__window-control", attrs: { type: "button" } });
    button.addEventListener("click", press);
    return button;
  };
  const earlier = control(() => shift(Math.max(0, self.start - WINDOW_STEP)));
  const later = control(() => {
    if (busy) return;
    if (self.start + WINDOW_SIZE < self.cards.length) {
      shift(self.start + WINDOW_STEP);
      return;
    }
    if (!options.hasMore()) return;
    busy = true;
    void options.loadNextPage().then((came) => {
      busy = false;
      if (came) {
        shift(self.start + WINDOW_STEP);
        return;
      }
      // Asked for again only by hand: the observer would press it for as long as it is in sight.
      observer?.unobserve(later);
      later.textContent = t("Nie udało się wczytać dalszej części. Naciśnij, aby spróbować ponownie.");
    });
  });

  /** Make these the grid's children, touching only what is not in its place already. */
  const place = (wanted: HTMLElement[]): void => {
    const held = grid.contains(document.activeElement) ? document.activeElement as HTMLElement : null;
    placeChildren(grid, wanted);
    if (!held || held === document.activeElement) return;
    // The focused card moved, or the focused control did its work and left.
    const heir = held.isConnected ? held : wanted.filter((node) => node.classList.contains("media-card")).at(-1)?.querySelector<HTMLElement>("button");
    heir?.focus({ preventScroll: true });
  };

  const self: GridWindow = {
    cards: [],
    start: 0,
    draw(preserveKey = "", preserveTop = 0): void {
      observer?.disconnect();
      for (const card of Array.from(grid.querySelectorAll<HTMLElement>(".media-card"))) previews.setActivity(card, false);
      if (self.cards.length === 0) {
        grid.replaceChildren(el("div", { className: "empty-state" }, el("p", { text: options.emptyText() })));
        return;
      }
      self.start = Math.max(0, Math.min(self.start, self.cards.length - WINDOW_SIZE));
      const end = Math.min(self.cards.length, self.start + WINDOW_SIZE);
      const drawn = self.cards.slice(self.start, end);
      for (const card of drawn) previews.setActivity(card, true);
      earlier.textContent = t("Pokaż wcześniejsze pozycje ({count})", { count: formatCount(self.start) });
      later.textContent = end < self.cards.length ? t("Pokaż kolejne pozycje") : t("Wczytaj kolejną część katalogu");
      place([...(self.start > 0 ? [earlier] : []), ...drawn, ...(end < self.cards.length || options.hasMore() ? [later] : [])]);
      if (preserveKey) {
        window.requestAnimationFrame(() => {
          const anchor = Array.from(grid.querySelectorAll<HTMLElement>(".media-card")).find((card, index) => cardKey(card, index) === preserveKey);
          if (anchor) window.scrollBy({ top: anchor.getBoundingClientRect().top - preserveTop });
        });
      }
      for (const button of [earlier, later]) if (button.isConnected) observer?.observe(button);
    },
    dispose(): void {
      observer?.disconnect();
    }
  };

  const shift = (wantedStart: number): void => {
    const nextStart = Math.max(0, Math.min(wantedStart, self.cards.length - WINDOW_SIZE));
    if (nextStart === self.start) return;
    const overlapIndex = Math.max(self.start, nextStart);
    const anchorCard = self.cards[overlapIndex];
    const key = anchorCard ? cardKey(anchorCard, overlapIndex) : "";
    const visibleAnchor = key
      ? Array.from(grid.querySelectorAll<HTMLElement>(".media-card")).find((card, index) => cardKey(card, index) === key)
      : null;
    const top = visibleAnchor?.getBoundingClientRect().top ?? 0;
    self.start = nextStart;
    self.draw(key, top);
  };

  return self;
}
