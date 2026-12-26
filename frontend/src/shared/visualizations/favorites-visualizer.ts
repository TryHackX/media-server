import { el } from "../dom";
import { t } from "../i18n";
import { PresetChoice } from "./choice";
import { favoriteEntries, favoritesUnread, loadFavorites, onFavoritesChange } from "./favorites";
import { Unavailable } from "./fetching";
import { FadingStage, startedLayer, type StartedLayer } from "./stage";
import type { ExternalOptions, ExternalVisualizer, PresetGroup, VisualizerPlugin } from "./types";

/**
 * "Ulubione": the favourite presets of every visualizer the panel offers, played in turn.
 *
 * An entry is a visualizer and one of its presets. Playing one opens that visualizer the way the
 * panel would — its own factory, its own renderer — on that preset, remembering nothing of it as
 * the visualizer's choice (ExternalOptions.preset and persist). The next favourite of the same
 * visualizer is that visualizer's own change (MilkDrop blends, AVS fades); one of another
 * visualizer loads above the one on screen, unseen, and fades in once it has drawn (stage.ts). A
 * favourite the visualizer no longer has (a pack taken away) is out of the list.
 */

const AUTO_SECONDS = 30;
/** The fade between two visualizers. */
const FADE_MS = 1000;
/** Between the visualizer and the preset in an entry's id; neither may hold a control character. */
const SEPARATOR = "\u001f";
const STORAGE_KEY = "media-visualizer-preset:favorites";

interface Entry {
  id: string;
  visualizer: string;
  preset: string;
  label: string;
}

/** A visualizer playing favourites of its own. The layer's id is the entry on screen, `wanted` the one it was last asked for. */
interface Layer extends StartedLayer<ExternalVisualizer> {
  plugin: VisualizerPlugin;
  wanted: Entry;
}

/** The visualizers whose layers calm themselves inside; the stage does it for the others. */
const calmsItself = (layer: Layer): boolean => layer.made?.calmsItself === true;

/** The visualizer inside lost the graphics card. */
class CardLost extends Error {}

export function entryId(visualizer: string, preset: string): string {
  return visualizer + SEPARATOR + preset;
}

export async function createFavorites(analyser: AnalyserNode, options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  const sources = (options.sources ?? []).filter((plugin) => plugin.external);
  let entries: Entry[] = [];
  let byId = new Map<string, Entry>();
  let stale = true;
  const refresh = (): void => {
    if (!stale) return;
    stale = false;
    entries = sources.flatMap((plugin) => favoriteEntries(plugin.id).map((favorite) => ({
      id: entryId(plugin.id, favorite.id), visualizer: plugin.id, preset: favorite.id, label: favorite.label || favorite.id
    })));
    byId = new Map(entries.map((entry) => [entry.id, entry]));
  };
  const members = (): readonly string[] => {
    refresh();
    return entries.map((entry) => entry.id);
  };

  let listener: (() => void) | null = null;
  let width = 0;
  let height = 0;
  let destroyed = false;
  const choice = new PresetChoice({
    visualizer: "favorites", key: STORAGE_KEY, options, seconds: AUTO_SECONDS, members, doubtful: true, changed: () => listener?.()
  });
  const stage = new FadingStage<Layer>("favorites-stage", FADE_MS, (id, error) => {
    console.warn("Ulubione: favourite unavailable", id, error);
    if (error instanceof CardLost) choice.gone([id]);
    else if (error instanceof Unavailable) {
      // The visualizer itself did not start: its other favourites would not either.
      for (const entry of entries) if (entry.visualizer === byId.get(id)?.visualizer) choice.miss(entry.id);
    } else choice.fail(id);
  }, 0, (layer) => !calmsItself(layer));

  const emptyText = el("p");
  const retry = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Spróbuj ponownie"));
  retry.addEventListener("click", () => void loadFavorites());
  const empty = el("div", { className: "visualizer-panel__notice" }, emptyText, retry);
  stage.element.append(empty);
  const followList = (): void => {
    const unread = favoritesUnread();
    empty.classList.toggle("hidden", choice.list().length > 0);
    retry.classList.toggle("hidden", !unread);
    emptyText.textContent = unread
      ? t("Nie udało się wczytać ulubionych.")
      : t("Brak ulubionych presetów. Dodaj je gwiazdką w dowolnej wizualizacji, a tutaj zagrają po kolei.");
  };
  followList();
  const unsubscribe = onFavoritesChange(() => {
    stale = true;
    followList();
    listener?.();
  });

  /** The visualizer gave up the favourite it was asked for: it failed there, or could not be fetched. */
  const refused = ({ wanted }: Layer, renderer: ExternalVisualizer): boolean => {
    if (renderer.chosen() === wanted.preset) return false;
    if (renderer.presets().includes(wanted.preset)) choice.miss(wanted.id);
    else choice.fail(wanted.id);
    return true;
  };

  /** A change inside the visualizer on screen that nobody waits for any more. */
  const callOff = (): void => {
    const playing = stage.shown;
    if (!playing?.made || playing.wanted.id === playing.id || choice.wants(playing.wanted.id)) return;
    playing.wanted = byId.get(playing.id) ?? playing.wanted;
    playing.made.choose(playing.wanted.preset);
  };

  const start = (id: string): void => {
    const entry = byId.get(id)!;
    const playing = stage.shown;
    if (playing?.made && playing.plugin.id === entry.visualizer) {
      if (!playing.made.presets().includes(entry.preset)) {
        choice.fail(id);
        return;
      }
      playing.wanted = entry;
      playing.made.choose(entry.preset);
      return;
    }
    const plugin = sources.find((candidate) => candidate.id === entry.visualizer)!;
    const element = el("div");
    const opened = plugin.external!(analyser, {
      preset: entry.preset, persist: false, autoFilter: null, ...(options.playback ? { playback: options.playback } : {}), ...(options.track ? { track: options.track } : {})
    }).catch((error: unknown) => {
      throw new Unavailable(String(error));
    }).then((renderer) => {
      if (renderer.chosen() !== entry.preset) {
        renderer.destroy();
        throw new Error("The visualizer does not have this favourite");
      }
      element.append(renderer.canvas);
      renderer.setListener(() => {
        if (!refused(layer, renderer)) listener?.();
      });
      if (width) renderer.resize(width, height);
      return renderer;
    });
    const layer: Layer = Object.assign(startedLayer(id, element, opened, {
      paint(renderer: ExternalVisualizer, time: number): boolean | "same" {
        const drew = renderer.render(time) !== false;
        if (renderer.lost?.()) throw new CardLost(plugin.id);
        if (renderer.current() !== layer.wanted.preset) return false;
        layer.id = layer.wanted.id;
        return drew || "same";
      },
      close: (renderer: ExternalVisualizer) => renderer.destroy()
    }), { plugin, wanted: entry });
    stage.enter(layer);
  };

  return {
    canvas: stage.element,
    calmsItself: true,
    presets: () => choice.list(),
    presetGroups: (): readonly PresetGroup[] => {
      const offered = new Set(choice.list());
      return sources
        .map((plugin) => ({
          label: plugin.label,
          presets: entries.filter((entry) => entry.visualizer === plugin.id && offered.has(entry.id)).map(({ id, label }) => ({ id, label }))
        }))
        .filter((group) => group.presets.length > 0);
    },
    chosen: () => choice.chosen,
    current: () => choice.current,
    setListener(next: (() => void) | null): void {
      listener = next;
    },
    favoriteOf(id: string) {
      refresh();
      const entry = byId.get(id);
      return entry ? { visualizer: entry.visualizer, preset: entry.preset, label: entry.label } : null;
    },
    choose: (id) => choice.choose(id),
    next: () => choice.next(),
    announce(track): void {
      for (const { made } of stage.layers) made?.announce(track);
    },
    render(time: number): void {
      if (destroyed || !width) return;
      if (choice.list().length) {
        callOff();
        stage.play(choice, time, start);
        return;
      }
      if (!stage.layers.length) return;
      stage.clear();
      choice.reset();
    },
    resize(nextWidth: number, nextHeight: number): void {
      width = nextWidth;
      height = nextHeight;
      for (const { made } of stage.layers) made?.resize(width, height);
    },
    destroy(): void {
      destroyed = true;
      listener = null;
      unsubscribe();
      choice.dispose();
      stage.clear();
      stage.element.remove();
    }
  };
}
