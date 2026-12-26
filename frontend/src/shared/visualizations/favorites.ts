import { getVisualizerFavorites, saveVisualizerFavorites, type VisualizerFavorite } from "../api";
import { t } from "../i18n";
import { showToast } from "../toast";
import { readStored as read, writeStored as write } from "./storage";

/**
 * Favourite visualizer presets — the panel's star — kept with the account (migration 040,
 * `visualizer_favorites`), so they follow the listener to any browser and "Ulubione" can play
 * them from every visualizer. A guest, or an install that has not run the migration, keeps them
 * in this browser as before. "Auto — favourites only" stays a choice of this browser, like the
 * chosen preset.
 *
 * The panel reads them as it draws, so the account's list is fetched once (loadFavorites) and
 * kept here: a star changes it at once and is saved behind it; a save the server refuses is
 * undone. What this browser had kept before goes to the account the first time it is seen, then
 * leaves the browser.
 */

const FAVORITES_KEY = "media-visualizer-favorites:";
const AUTO_FAVORITES_KEY = "media-visualizer-auto-favorites:";
/** As the server allows: more would only slow the list down. */
const LIMIT = 500;

/** An account whose list could not be read is asked again by itself after these. */
const RETRY_MS = [5000, 30_000];

/** The account's favourites by visualizer, when the account keeps them. */
let accountFavorites: Map<string, VisualizerFavorite[]> | null = null;
let loading: Promise<void> | null = null;
/** The last try to read the account's list failed: what is shown is not the whole truth. */
let unread = false;
let retries = 0;
const listeners = new Set<() => void>();

function notify(): void {
  for (const listener of listeners) listener();
}

/** Told whenever the favourites change: loaded, starred, put back after a refused save. */
export function onFavoritesChange(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** What this browser keeps for one visualizer (identifiers only, as the star stored them). */
function browserFavorites(pluginId: string): string[] {
  const raw = read(FAVORITES_KEY + pluginId);
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === "string") : [];
  } catch {
    return [];
  }
}

/** The visualizers this browser keeps favourites of. */
function browserPluginIds(): string[] {
  const ids: string[] = [];
  try {
    for (let index = 0; index < localStorage.length; index += 1) {
      const key = localStorage.key(index);
      if (key?.startsWith(FAVORITES_KEY)) ids.push(key.slice(FAVORITES_KEY.length));
    }
  } catch { /* pamięć przeglądarki może być niedostępna */ }
  return ids;
}

async function fetchAccountFavorites(): Promise<boolean> {
  const answer = await getVisualizerFavorites();
  if (!answer.stored) return false;
  accountFavorites = new Map(Object.entries(answer.favorites));
  return true;
}

/** What this browser kept before the account did moves there; what cannot be moved now waits for the next visit. */
async function moveToAccount(favorites: Map<string, VisualizerFavorite[]>): Promise<void> {
  for (const pluginId of browserPluginIds()) {
    const known = new Set((favorites.get(pluginId) ?? []).map((favorite) => favorite.id));
    const missing = browserFavorites(pluginId).filter((id) => !known.has(id)).slice(-LIMIT);
    try {
      if (missing.length) {
        favorites.set(pluginId, await saveVisualizerFavorites(pluginId, missing.map((id) => ({ id, label: "", favorite: true }))));
      }
      write(FAVORITES_KEY + pluginId, null);
    } catch (error) {
      console.warn("Visualizer favourites not moved to the account", pluginId, error);
    }
  }
}

/**
 * The account's favourites, fetched once per page. Without an account that keeps them (a guest, no
 * migration) the browser's own stay in use. A list that could not be read is asked for again: by
 * itself, when the network is back, and by whoever calls this next.
 */
export function loadFavorites(): Promise<void> {
  loading ??= (async () => {
    try {
      const stored = await fetchAccountFavorites();
      unread = false;
      if (stored) await moveToAccount(accountFavorites!);
    } catch (error) {
      console.warn("Visualizer favourites unavailable", error);
      unread = true;
      loading = null;
      const again = (): void => {
        if (unread) void loadFavorites();
      };
      window.addEventListener("online", again, { once: true });
      if (retries < RETRY_MS.length) window.setTimeout(again, RETRY_MS[retries]);
      retries += 1;
    } finally {
      notify();
    }
  })();
  return loading;
}

/** Whether the account's favourites could not be read, so an empty list says nothing. */
export function favoritesUnread(): boolean {
  return unread;
}

/** One visualizer's favourites, oldest first, with the names they were starred under. */
export function favoriteEntries(pluginId: string): readonly VisualizerFavorite[] {
  if (accountFavorites) return accountFavorites.get(pluginId) ?? [];
  return browserFavorites(pluginId).map((id) => ({ id, label: "" }));
}

/** The favourites of one visualizer, in the order they were added. */
export function favoritePresets(pluginId: string): string[] {
  return favoriteEntries(pluginId).map((favorite) => favorite.id);
}

/** Every visualizer that has favourites, and its list. */
export function allFavorites(): ReadonlyMap<string, readonly VisualizerFavorite[]> {
  if (accountFavorites) return accountFavorites;
  return new Map(browserPluginIds().map((pluginId) => [pluginId, favoriteEntries(pluginId)] as const));
}

type Change = { id: string; label: string; favorite: boolean };

/** The saves under way by visualizer. They go out one after another: two at once could come back the other way round. */
const saves = new Map<string, { waiting: number; last: Promise<void> }>();

/** The change as it looks in the list, before the account has it. */
function applyChange(pluginId: string, { id, label, favorite }: Change): void {
  const others = favoriteEntries(pluginId).filter((entry) => entry.id !== id);
  accountFavorites?.set(pluginId, favorite ? [...others, { id, label }] : others);
}

/** Saves changes already in the list; the account's answer replaces it once nothing else is on its way. */
function saveChanges(pluginId: string, changes: Change[], refused: (error: unknown) => void): void {
  const queue = saves.get(pluginId) ?? { waiting: 0, last: Promise.resolve() };
  saves.set(pluginId, queue);
  queue.waiting += 1;
  queue.last = queue.last.then(() => saveVisualizerFavorites(pluginId, changes)).then((saved) => {
    queue.waiting -= 1;
    if (!queue.waiting) accountFavorites?.set(pluginId, saved);
  }, (error: unknown) => {
    queue.waiting -= 1;
    refused(error);
  }).finally(notify);
}

/** Adds the preset, or removes it if it is already there. `label`: the name the panel shows for it, kept for "Ulubione". */
export async function toggleFavoritePreset(pluginId: string, presetId: string, label = ""): Promise<void> {
  if (unread) await loadFavorites();
  const before = favoriteEntries(pluginId);
  const change = { id: presetId, label, favorite: !before.some((entry) => entry.id === presetId) };
  if (change.favorite && before.length >= LIMIT) {
    showToast(t("Lista ulubionych presetów jest pełna ({count}).", { count: LIMIT }), "error");
    return;
  }
  if (!accountFavorites) {
    const ids = before.map((entry) => entry.id).filter((id) => id !== presetId);
    write(FAVORITES_KEY + pluginId, JSON.stringify(change.favorite ? [...ids, presetId] : ids));
    notify();
    return;
  }
  applyChange(pluginId, change);
  notify();
  saveChanges(pluginId, [change], (error) => {
    console.warn("Visualizer favourite not saved", pluginId, presetId, error);
    applyChange(pluginId, { ...change, favorite: !change.favorite });
    showToast(t("Nie udało się zapisać ulubionego presetu."), "error");
  });
}

/** Visualizers whose unnamed favourites are being named right now. */
const naming = new Set<string>();

/**
 * Names for favourites the account keeps without one — moved from the browser, which kept
 * identifiers only — taken from the visualizer's own list when it is shown, so "Ulubione" says
 * "Hex Globe" rather than "hexglobe". Once per visualizer and page; nothing to do otherwise.
 */
export function nameFavorites(pluginId: string, labels: ReadonlyMap<string, string>): void {
  if (!accountFavorites || naming.has(pluginId)) return;
  const unnamed = (accountFavorites.get(pluginId) ?? []).filter((favorite) => !favorite.label && labels.get(favorite.id));
  if (!unnamed.length) return;
  naming.add(pluginId);
  accountFavorites.set(pluginId, (accountFavorites.get(pluginId) ?? []).map((favorite) =>
    favorite.label ? favorite : { id: favorite.id, label: labels.get(favorite.id) ?? "" }));
  notify();
  saveChanges(pluginId, unnamed.map((favorite) => ({ id: favorite.id, label: labels.get(favorite.id)!, favorite: true })),
    (error) => console.warn("Visualizer favourites not named", pluginId, error));
}

export function autoFavoritesOnly(pluginId: string): boolean {
  return read(AUTO_FAVORITES_KEY + pluginId) === "1";
}

export function setAutoFavoritesOnly(pluginId: string, on: boolean): void {
  write(AUTO_FAVORITES_KEY + pluginId, on ? "1" : null);
}
