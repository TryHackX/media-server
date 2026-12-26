/**
 * The panel's "random next" (the toggle beside ‹ ›): with it on, › and a double click on the
 * picture pick a preset at random instead of the one after it in the list. Pure, so the tests
 * run it as it is.
 */

/** Where the toggle is kept, per browser: "1" on, anything else off. */
export const RANDOM_NEXT_KEY = "media-visualizer-random-next";

export interface RandomNextOptions {
  /** On screen now, and the preset pinned: neither comes next. */
  current: string;
  chosen: string;
  /** "Auto — tylko ulubione": the favourites to pick among, while some of them are in the pool. */
  favorites?: readonly string[] | null;
  /** Math.random, or a fixed sequence in the tests. */
  random?: () => number;
}

/** Every name once, in random order, then a new order — never the same name twice in a row. */
export function presetDeck(names: readonly string[], random: () => number = Math.random): () => string {
  let deck: string[] = [];
  let last = "";
  return () => {
    if (deck.length === 0) {
      deck = [...names];
      for (let index = deck.length - 1; index > 0; index -= 1) {
        const swap = Math.floor(random() * (index + 1));
        [deck[index], deck[swap]] = [deck[swap]!, deck[index]!];
      }
      if (deck.length > 1 && deck.at(-1) === last) [deck[0], deck[deck.length - 1]] = [deck[deck.length - 1]!, deck[0]!];
    }
    last = deck.pop()!;
    return last;
  };
}

/** The favourites a list has, or null when it has fewer than two: one is not a choice to deal from, and the whole list is used then. */
export function amongFavorites(list: readonly string[], favorites: Iterable<string> | null | undefined): string[] | null {
  if (!favorites) return null;
  const wanted = favorites instanceof Set ? favorites as ReadonlySet<string> : new Set(favorites);
  const among = list.filter((id) => wanted.has(id));
  return among.length >= 2 ? among : null;
}

/**
 * A preset of `pool` (the visualizer's list, its pack or category already applied) other than
 * the one on screen and the one pinned, among the favourites when "Auto — tylko ulubione" names
 * some of them; null when the pool has nothing else.
 */
export function randomPreset(pool: readonly string[], options: RandomNextOptions): string | null {
  const { current, chosen, favorites, random = Math.random } = options;
  const ids = [...new Set(pool)];
  const candidates = (amongFavorites(ids, favorites) ?? ids).filter((id) => id !== current && id !== chosen && id !== "auto");
  if (!candidates.length) return null;
  const index = Math.floor(random() * candidates.length);
  return candidates[Math.max(0, Math.min(candidates.length - 1, index))]!;
}
