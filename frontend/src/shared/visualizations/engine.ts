import { decimate, rateFactor, scaledFftSize } from "./audio-rate";
import { CalmPicture } from "./calm-picture";
import { AUTO, NothingToPlay } from "./choice";
import { failedPresets } from "./failed-presets";
import {
  autoFavoritesOnly, favoriteEntries, favoritePresets, loadFavorites, nameFavorites, onFavoritesChange, setAutoFavoritesOnly,
  toggleFavoritePreset
} from "./favorites";
import { FAVORITES_VISUALIZER } from "./favorites-plugin";
import { canonicalVisualizerId } from "./internal-plugin";
import { RANDOM_NEXT_KEY, randomPreset } from "./random-next";
import { readStored, writeStored } from "./storage";
import type { ExternalOptions, ExternalVisualizer, PresetGroup, PresetPool, VisualizerPlugin } from "./types";

const STORAGE_KEY = "media-visualizer-mode";

/**
 * Why the visualizer does not play: no WebGL 2 or WebAssembly here ("unsupported"); it could not be
 * fetched ("load"), and again ("reload": a new version of the site takes the old files away); the
 * graphics card was taken away over and over ("lost"); every preset of its list failed ("empty").
 */
export type VisualizerProblem = "unsupported" | "load" | "reload" | "lost" | "empty" | "preparing";

/** What the panel's preset list shows for a WebGL visualizer, or null for the 2D ones. */
export interface PresetState {
  pluginId: string;
  presets: readonly string[];
  /** The list under headings, or null for `presets` as a plain list. */
  groups: readonly PresetGroup[] | null;
  chosen: string;
  /** The preset on screen right now (in "Auto", the one it dealt). */
  current: string;
  /** The listener's favourite presets of this visualizer, in the order added. */
  favorites: readonly string[];
  /** "Auto" deals the favourites only. */
  autoFavorites: boolean;
  /** "Ulubione": every entry is a favourite already, so no favourites group and no "Auto — favourites only". */
  favoritesList: boolean;
  /** Packs to choose between (MilkDrop with vendor packs); fewer than two, no choice. */
  pools: readonly PresetPool[];
  pool: string;
  /** The choice's name where it is not packs (Geiss: colour depth); absent, it is packs. */
  poolsLabel?: string;
  /** Still fetching the engine and its presets. */
  loading: boolean;
  problem: VisualizerProblem | null;
  /** Presets left out of the list because they failed in this browser (restoreSkipped). */
  skipped: number;
  /** The panel's ‹ has a preset to go back to. */
  canGoBack: boolean;
  /** › (and a double click) picks a preset at random, not the next one in the list. */
  randomNext: boolean;
  /** Changes when the list's names change under the same ids (presetsRevision). */
  revision: number;
}

/** How many shown presets the panel's ‹ remembers per visualizer. */
const SHOWN_LIMIT = 100;

/** How long a visualizer whose graphics card was taken away waits before it starts again, each time within a minute; then it waits to be asked. */
const COMEBACK_MS = [1000, 5000, 20_000];
const MINUTE_MS = 60_000;

interface Mounted {
  id: string;
  renderer: ExternalVisualizer | null;
  calm?: CalmPicture | null;
  problem: VisualizerProblem | null;
}

interface History {
  list: string[];
  at: number;
  autoBefore: boolean;
  awaiting: string | null;
}

/** WebGL 2, and WebAssembly, which the page's policy may refuse. */
function canDraw(): boolean {
  try {
    const gl = document.createElement("canvas").getContext("webgl2");
    gl?.getExtension("WEBGL_lose_context")?.loseContext();
    new WebAssembly.Module(new Uint8Array([0, 0x61, 0x73, 0x6d, 1, 0, 0, 0]));
    return gl !== null;
  } catch {
    return false;
  }
}

export class VisualizerEngine {
  private frame = 0;
  private running = false;
  private previousTime = performance.now();
  private frequency = new Uint8Array(new ArrayBuffer(1));
  private waveform = new Uint8Array(new ArrayBuffer(1));
  /** What the analyser gives at a rate above 48 kHz, before it is read down (audio-rate.ts). */
  private rawFrequency = new Uint8Array(new ArrayBuffer(1));
  private rawWaveform = new Uint8Array(new ArrayBuffer(1));
  private readonly rate: number;
  private pluginIndex = 0;
  private readonly context: CanvasRenderingContext2D | null;
  /** The mounted WebGL visualizer, while the current plugin is one. */
  private external: Mounted | null = null;
  /** How many times in a row the current visualizer could not be fetched. */
  private refusals = 0;
  /** When the graphics card was taken away within the last minute, and the preset on screen then. */
  private losses: { at: number; preset: string }[] = [];
  private comeback = 0;
  /** The preset Auto goes on with when the visualizer starts again. */
  private resume = "";
  private presetListener: ((state: PresetState | null) => void) | null = null;
  /** What the panel was last told is on screen, to tell it when that changes. */
  private shownPreset = "";
  /**
   * The presets each visualizer showed, like a browser's history: ‹ goes back, › forward, and a
   * new preset after going back drops what lay ahead. autoBefore: ‹ left "Auto" (the preset it
   * goes back to stays chosen); › past the end turns Auto on again. awaiting: the preset ‹ or ›
   * went to over the history, until it is on screen — a visualizer that crossfades (VoltViz)
   * still shows the one being left for a moment, which is not something newly shown.
   */
  private shown = new Map<string, History>();
  /**
   * The preset a visualizer is to start on (the panel's search across visualizers found it there),
   * until that visualizer is mounted: handed to it as it starts, so it never shows its saved one.
   */
  private startPreset: { plugin: string; preset: string } | null = null;
  /** The player's track position and length, handed to the visualizers that ask (AVS). */
  /** What the player lets the visualizers know. */
  private player: Pick<ExternalOptions, "playback" | "track"> = {};
  /** The visualizer has not been told of the track playing. */
  private unannounced = false;
  /** The panel's "random next": › picks a preset at random (random-next.ts), kept per browser. */
  private randomNext = readStored(RANDOM_NEXT_KEY) === "1";

  public constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly analyser: AnalyserNode,
    private readonly plugins: VisualizerPlugin[],
    /** The visualizers the panel offers (enabled): "Ulubione" plays the favourites of these. */
    private readonly offered: readonly string[] = plugins.map((plugin) => plugin.id)
  ) {
    // An alpha channel is what lets a visualiser fade old frames with
    // "destination-out" instead of painting translucent black over them. Blending
    // towards black never quite arrives in eight bits, so it leaves a coloured
    // haze; removing alpha instead reaches full transparency and the panel
    // background shows through cleanly. Every plugin paints an opaque backdrop,
    // so nothing else changes.
    this.context = canvas.getContext("2d", { alpha: true });
    this.rate = rateFactor(analyser.context.sampleRate);
    const index = plugins.findIndex((plugin) => plugin.id === canonicalVisualizerId(readStored(STORAGE_KEY) ?? ""));
    if (index >= 0) this.pluginIndex = index;
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.rest();
      else if (this.running) this.schedule();
    });
    this.configurePlugin();
    // The account's favourites, once; a star, a refused save or the first load redraws the list.
    onFavoritesChange(() => {
      this.applyAutoFilter();
      this.notifyPresets();
    });
    void loadFavorites();
  }

  public current(): VisualizerPlugin | undefined { return this.plugins[this.pluginIndex]; }

  /** Another visualizer; with `preset`, started on that preset of it (chosen, as the list would choose it). */
  public select(id: string, preset?: string): void {
    const index = this.plugins.findIndex((plugin) => plugin.id === id);
    if (index < 0) return;
    if (index === this.pluginIndex) {
      if (preset !== undefined) this.choosePreset(preset);
      return;
    }
    this.startPreset = preset !== undefined ? { plugin: id, preset } : null;
    this.refusals = 0;
    this.losses = [];
    this.current()?.reset?.();
    this.pluginIndex = index;
    writeStored(STORAGE_KEY, id);
    this.configurePlugin();
    // A WebGL context per visualizer is a scarce thing (browsers allow about
    // sixteen), so the one being left is released, not parked.
    if (this.external && this.external.id !== id) this.unmountExternal();
    this.prepareExternal();
    this.notifyPresets();
    if (this.running) this.schedule();
  }

  /** Start fetching a WebGL visualizer as soon as it is chosen, not on its first frame. */
  private prepareExternal(): void {
    const plugin = this.current();
    if (this.running && plugin?.external && this.external?.id !== plugin.id) this.mountExternal(plugin);
  }

  /** Told whenever the preset list changes: a WebGL visualizer mounted, failed, or left. */
  public onPresets(listener: ((state: PresetState | null) => void) | null): void {
    this.presetListener = listener;
    this.notifyPresets();
  }

  /** The visualizer started again, where it had stopped: the button under a problem, and the panel opened again. */
  public retry(): void {
    this.losses = [];
    this.resume = this.shownPreset;
    this.unmountExternal();
    this.prepareExternal();
    this.notifyPresets();
  }

  /** The presets that failed in this browser get another chance. */
  public restoreSkipped(): void {
    const plugin = this.current();
    if (!plugin) return;
    failedPresets(plugin.id).clear();
    this.retry();
  }

  public choosePreset(id: string): void {
    this.forgetAuto();
    this.external?.renderer?.choose(id);
    this.notifyPresets();
  }

  public choosePool(id: string): void {
    this.forgetAuto();
    this.external?.renderer?.choosePool?.(id);
    this.notifyPresets();
  }

  /** The listener chose for themselves, so › no longer turns "Auto" on again. */
  private forgetAuto(): void {
    const history = this.shown.get(this.current()?.id ?? "");
    if (history) history.autoBefore = false;
  }

  /** Where ‹ (-1) or › (1) goes in the history, past the presets that have failed since; -1 when nowhere. */
  private stepped(pluginId: string, direction: 1 | -1): number {
    const history = this.shown.get(pluginId);
    const failed = failedPresets(pluginId);
    let at = (history?.at ?? -1) + direction;
    while (history?.list[at] !== undefined && failed.has(history.list[at]!)) at += direction;
    return history?.list[at] === undefined ? -1 : at;
  }

  public nextPreset(): void {
    this.external?.renderer?.next();
  }

  /** Where the track stands and what it is called, asked whenever a visualizer needs it. */
  public setPlayer(player: Pick<ExternalOptions, "playback" | "track">): void {
    this.player = player;
  }

  /** ‹: the preset shown before this one, chosen (it stays until something else is chosen). */
  public previousPreset(): void {
    const plugin = this.current();
    const renderer = this.external?.renderer;
    const history = plugin ? this.shown.get(plugin.id) : undefined;
    if (!plugin?.external || !renderer || !history) return;
    const at = this.stepped(plugin.id, -1);
    if (at < 0) return;
    if (renderer.chosen() === AUTO) history.autoBefore = true;
    history.at = at;
    history.awaiting = history.list[history.at]!;
    renderer.choose(history.awaiting);
    this.notifyPresets();
  }

  /**
   * ›: forward over what ‹ went back across; past the end, what "next preset" always did (in
   * "Auto" the next one is dealt now, otherwise the next one in the list) — with Auto turned on
   * again first when ‹ had left it. With "random next" on, a pinned preset gives way to one picked
   * at random (Auto deals at random anyway): from the pack or category the list shows, among the
   * favourites while "Auto — tylko ulubione" is on, never the one on screen.
   */
  public stepPresetForward(): void {
    const plugin = this.current();
    const renderer = this.external?.renderer;
    if (!plugin?.external || !renderer) return;
    const history = this.shown.get(plugin.id);
    const ahead = this.stepped(plugin.id, 1);
    if (history && ahead >= 0) {
      history.at = ahead;
      history.awaiting = history.list[history.at]!;
      renderer.choose(history.awaiting);
      this.notifyPresets();
      return;
    }
    if (history?.autoBefore) {
      history.autoBefore = false;
      renderer.choose(AUTO);
    }
    const chosen = renderer.chosen();
    if (this.randomNext && chosen !== AUTO) {
      const pick = randomPreset(renderer.randomPool?.() ?? renderer.presets(), {
        current: renderer.current(), chosen, favorites: this.autoFilterFor(plugin.id)
      });
      if (pick) {
        renderer.choose(pick);
        this.notifyPresets();
        return;
      }
    }
    renderer.next();
    this.notifyPresets();
  }

  /** "Random next" on or off; the panel's toggle. */
  public setRandomNext(on: boolean): void {
    this.randomNext = on;
    writeStored(RANDOM_NEXT_KEY, on ? "1" : "0");
    this.notifyPresets();
  }

  public isRandomNext(): boolean {
    return this.randomNext;
  }

  /** The preset on screen joins the history (unless it is where the history stands). */
  private recordShown(pluginId: string, preset: string, chosen: string): void {
    if (!preset) return;
    let history = this.shown.get(pluginId);
    if (!history) {
      history = { list: [], at: -1, autoBefore: false, awaiting: null };
      this.shown.set(pluginId, history);
    }
    // Still on the way to where ‹ or › went (and still chosen): what shows is the one being left.
    if (history.awaiting !== null && preset !== history.awaiting && chosen === history.awaiting) return;
    history.awaiting = null;
    if (history.list[history.at] === preset) return;
    history.list = history.list.slice(0, history.at + 1);
    history.list.push(preset);
    if (history.list.length > SHOWN_LIMIT) history.list.shift();
    history.at = history.list.length - 1;
  }

  /** Keep what "Auto" is showing: it becomes the chosen preset. */
  public keepCurrentPreset(): void {
    const renderer = this.external?.renderer;
    const current = renderer?.current();
    if (!renderer || !current) return;
    this.setAutoFavorites(false, false);
    renderer.choose(current);
    this.notifyPresets();
  }

  /** The preset on screen into the favourites, or out of them. */
  public toggleFavoritePreset(): void {
    const plugin = this.current();
    const renderer = this.external?.renderer;
    const current = renderer?.current();
    if (!plugin?.external || !renderer || !current) return;
    // "Ulubione": the entry stands for a preset of another visualizer.
    const favorite = renderer.favoriteOf?.(current);
    if (favorite) void toggleFavoritePreset(favorite.visualizer, favorite.preset, favorite.label);
    else if (plugin.id !== FAVORITES_VISUALIZER) void toggleFavoritePreset(plugin.id, current, presetLabel(renderer, current));
  }

  /** "Auto" over the favourites only (on), or over the whole list (off). */
  public setAutoFavorites(on: boolean, chooseAuto = true): void {
    const plugin = this.current();
    if (!plugin?.external) return;
    this.forgetAuto();
    setAutoFavoritesOnly(plugin.id, on);
    if (chooseAuto) this.external?.renderer?.choose(AUTO);
    this.applyAutoFilter();
    this.notifyPresets();
  }

  private applyAutoFilter(): void {
    const plugin = this.current();
    const renderer = this.external?.renderer;
    if (!plugin || !renderer?.setAutoFilter) return;
    renderer.setAutoFilter(this.autoFilterFor(plugin.id));
  }

  /** The favourites "Auto" deals from, or null for the whole list; one of a pack with too few of them decides that itself (random-next.ts). */
  private autoFilterFor(pluginId: string): readonly string[] | null {
    return pluginId !== FAVORITES_VISUALIZER && autoFavoritesOnly(pluginId) ? favoritePresets(pluginId) : null;
  }

  /** A new track: the visualizer is told at once, or when the panel is opened again. */
  public announce(): void {
    this.unannounced = true;
    this.tellTrack();
  }

  private tellTrack(): void {
    const track = this.player.track?.();
    const renderer = this.external?.renderer;
    if (!this.running || !this.unannounced || !track || !renderer) return;
    this.unannounced = false;
    renderer.announce(track);
  }

  public next(direction: 1 | -1): VisualizerPlugin | undefined {
    if (!this.plugins.length) return undefined;
    const index = (this.pluginIndex + direction + this.plugins.length) % this.plugins.length;
    this.select(this.plugins[index]!.id);
    return this.current();
  }

  public start(): void {
    this.running = true;
    this.previousTime = performance.now();
    void loadFavorites();
    if (this.external?.problem && this.external.problem !== "unsupported") this.retry();
    else this.prepareExternal();
    this.tellTrack();
    this.schedule();
  }

  public stop(): void {
    this.running = false;
    this.rest();
  }

  /** The panel has another size; before `start` there is nothing to draw in it. */
  public resize(reset = false): void {
    if (!this.running) return;
    if (reset) this.current()?.reset?.();
    this.paint(performance.now());
  }

  private configurePlugin(): void {
    const plugin = this.current();
    if (!plugin) return;
    // The window a plugin asked for, at 44.1/48 kHz; a faster context gets an
    // analyser as many times longer, read down to the same samples and bins.
    const nominal = plugin.fftSize ?? 2048;
    this.analyser.fftSize = scaledFftSize(nominal, this.rate);
    this.analyser.smoothingTimeConstant = plugin.smoothing ?? 0.85;
    const samples = this.analyser.fftSize / this.rate;
    this.frequency = new Uint8Array(new ArrayBuffer(samples / 2));
    this.waveform = new Uint8Array(new ArrayBuffer(samples));
    this.rawFrequency = new Uint8Array(new ArrayBuffer(this.analyser.frequencyBinCount));
    this.rawWaveform = new Uint8Array(new ArrayBuffer(this.analyser.fftSize));
  }

  private schedule(): void {
    if (!this.running || document.hidden || this.frame) return;
    this.frame = requestAnimationFrame((time) => {
      this.frame = 0;
      // One bad frame must not end the animation: an exception here used to
      // skip the line below, and nothing ever scheduled another frame.
      try {
        this.paint(time);
      } catch (error) {
        console.warn("Visualizer frame failed", error);
      }
      this.schedule();
    });
  }

  private cancelFrame(): void {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
  }

  /** No more frames until somebody can see them. */
  private rest(): void {
    this.cancelFrame();
    this.external?.renderer?.pause?.();
  }

  private mountExternal(plugin: VisualizerPlugin): void {
    const factory = plugin.external;
    if (!factory) return;
    const resume = this.resume;
    this.resume = "";
    this.unmountExternal();
    const slot: Mounted = { id: plugin.id, renderer: null, problem: null };
    this.external = slot;
    this.notifyPresets();
    const sources = plugin.id === FAVORITES_VISUALIZER
      ? this.plugins.filter((candidate) => candidate.id !== FAVORITES_VISUALIZER && this.offered.includes(candidate.id))
      : undefined;
    const start = this.startPreset?.plugin === plugin.id ? this.startPreset.preset : undefined;
    this.startPreset = null;
    void factory(this.analyser, {
      autoFilter: this.autoFilterFor(plugin.id), ...(sources ? { sources } : {}), ...this.player,
      ...(start !== undefined ? { preset: start } : {}), ...(resume ? { resume } : {})
    })
      .then((renderer) => {
        if (this.external !== slot) {
          renderer.destroy();
          return;
        }
        slot.renderer = renderer;
        slot.calm = renderer.calmsItself ? null : new CalmPicture(renderer.canvas);
        this.refusals = 0;
        // The preset it was started on, chosen through the visualizer itself (before its first
        // frame, so nothing is shown twice): that is what remembers it as the visualizer's choice,
        // and what moves one that ignored `preset` onto it. A preset it no longer offers (failed
        // here before) leaves it on its own choice.
        if (start !== undefined && renderer.presets().includes(start)) renderer.choose(start);
        renderer.setListener(() => this.notifyPresets());
        this.canvas.after(renderer.canvas);
        this.applyAutoFilter();
        this.notifyPresets();
      })
      .catch((error: unknown) => {
        if (this.external !== slot) return;
        console.warn("Visualizer unavailable", plugin.id, error);
        // Right after the graphics card was taken away: it is not back yet.
        if (this.recentLosses().length) this.comeBack(plugin);
        else slot.problem = this.problemOf(error);
        this.notifyPresets();
      });
  }

  private problemOf(error: unknown): VisualizerProblem {
    if (error instanceof NothingToPlay) return "empty";
    if (!canDraw()) return "unsupported";
    this.refusals += 1;
    return this.refusals > 1 ? "reload" : "load";
  }

  /**
   * The graphics card was taken away (the driver started again, the computer slept): the visualizer
   * starts again after a while. A preset on screen every time is what takes it: that one is left out.
   */
  private comeBack(plugin: VisualizerPlugin): void {
    const preset = this.shownPreset;
    this.losses = [...this.recentLosses(), { at: performance.now(), preset }];
    let wait = COMEBACK_MS[this.losses.length - 1];
    if (wait === undefined && preset && this.losses.every((loss) => loss.preset === preset)) {
      failedPresets(plugin.id).add(preset);
      this.losses = [];
      wait = COMEBACK_MS[0];
    }
    // Not again the second time: Auto then goes on with another preset, in case this one is to blame.
    this.resume = this.losses.length === 1 ? preset : "";
    this.unmountExternal();
    const slot: Mounted = { id: plugin.id, renderer: null, problem: wait === undefined ? "lost" : null };
    this.external = slot;
    if (wait === undefined) return;
    this.comeback = window.setTimeout(() => {
      if (this.external !== slot) return;
      this.external = null;
      this.prepareExternal();
    }, wait);
  }

  private recentLosses(): { at: number; preset: string }[] {
    return this.losses.filter((loss) => performance.now() - loss.at < MINUTE_MS);
  }

  private unmountExternal(): void {
    const leaving = this.external?.renderer;
    window.clearTimeout(this.comeback);
    this.external?.calm?.leave();
    this.external = null;
    this.canvas.hidden = false;
    try {
      leaving?.destroy();
    } catch (error) {
      console.warn("Closing a visualizer failed", error);
      leaving?.canvas.remove();
    }
  }

  private notifyPresets(): void {
    if (!this.presetListener) return;
    const plugin = this.current();
    if (!plugin?.external) {
      this.presetListener(null);
      return;
    }
    const slot = this.external?.id === plugin.id ? this.external : null;
    const renderer = slot?.renderer ?? null;
    this.shownPreset = renderer?.current() ?? "";
    if (renderer) this.recordShown(plugin.id, this.shownPreset, renderer.chosen());
    const presets = renderer?.presets() ?? [];
    const favoritesList = plugin.id === FAVORITES_VISUALIZER;
    // Favourites moved from the browser have no names yet: this visualizer's list has them.
    if (renderer && !favoritesList && favoriteEntries(plugin.id).some((favorite) => !favorite.label)) {
      const groups = renderer.presetGroups?.() ?? [];
      nameFavorites(plugin.id, new Map(groups.flatMap((group) => group.presets.map((preset) => [preset.id, preset.label] as const))));
    }
    this.presetListener({
      pluginId: plugin.id,
      presets,
      groups: renderer?.presetGroups?.() ?? null,
      chosen: renderer?.chosen() ?? AUTO,
      current: this.shownPreset,
      // In "Ulubione" every entry is a favourite: the star there takes one out.
      favorites: favoritesList ? presets : favoritePresets(plugin.id),
      autoFavorites: !favoritesList && autoFavoritesOnly(plugin.id),
      favoritesList,
      pools: renderer?.pools?.() ?? [],
      pool: renderer?.pool?.() ?? "",
      poolsLabel: renderer?.poolsLabel?.(),
      loading: !renderer && !slot?.problem,
      problem: slot?.problem ?? (renderer?.preparing?.() ? "preparing" : renderer && !favoritesList && !presets.length ? "empty" : null),
      skipped: failedPresets(plugin.id).size,
      canGoBack: Boolean(renderer) && this.stepped(plugin.id, -1) >= 0,
      randomNext: this.randomNext,
      revision: renderer?.presetsRevision?.() ?? 0
    });
  }

  private paint(time: number): void {
    const plugin = this.current();
    if (!plugin) return;
    if (plugin.external) {
      this.paintExternal(plugin, time);
      return;
    }
    this.canvas.hidden = false;
    const context = this.context;
    if (!context) return;
    // Measure the container, not the canvas. A canvas contributes its pixel
    // buffer as intrinsic size, so sizing the buffer from the canvas's own box
    // lets a layout feed its previous frame back in and stay stretched after the
    // panel shrinks. The canvas fills its parent, so the parent's content box is
    // the same rectangle without that loop.
    const host = this.canvas.parentElement;
    const bounds = this.canvas.getBoundingClientRect();
    const measuredWidth = host?.clientWidth || bounds.width;
    const measuredHeight = host?.clientHeight || bounds.height;
    const width = Math.max(1, Math.floor(measuredWidth));
    const height = Math.max(1, Math.floor(measuredHeight));
    const scale = Math.min(window.devicePixelRatio || 1, 2);
    const pixelWidth = Math.floor(width * scale);
    const pixelHeight = Math.floor(height * scale);
    if (this.canvas.width !== pixelWidth || this.canvas.height !== pixelHeight) {
      this.canvas.width = pixelWidth;
      this.canvas.height = pixelHeight;
    }
    context.setTransform(scale, 0, 0, scale, 0, 0);
    if (this.rate === 1) {
      this.analyser.getByteFrequencyData(this.frequency);
      this.analyser.getByteTimeDomainData(this.waveform);
    } else {
      this.analyser.getByteFrequencyData(this.rawFrequency);
      this.frequency.set(this.rawFrequency.subarray(0, this.frequency.length));
      this.analyser.getByteTimeDomainData(this.rawWaveform);
      decimate(this.rawWaveform, this.rate, this.waveform);
    }
    plugin.render({ canvas: this.canvas, context, analyser: this.analyser, frequency: this.frequency,
      waveform: this.waveform, sampleRate: this.analyser.context.sampleRate / this.rate,
      width, height, time, delta: Math.min(80, Math.max(0, time - this.previousTime)) });
    this.previousTime = time;
  }

  private paintExternal(plugin: VisualizerPlugin, time: number): void {
    if (this.external?.id !== plugin.id) this.mountExternal(plugin);
    const renderer = this.external?.renderer;
    // The 2D canvas makes way only once the WebGL one is there to take its place.
    this.canvas.hidden = Boolean(renderer);
    if (!renderer) return;
    const host = this.canvas.parentElement;
    const width = Math.max(1, Math.floor(host?.clientWidth || 1));
    const height = Math.max(1, Math.floor(host?.clientHeight || 1));
    renderer.resize(width, height);
    if (renderer.render(time) !== false) this.external?.calm?.follow(time);
    this.previousTime = time;
    // "Auto" moved on (or a preset failed): the panel shows what is on screen.
    if (renderer.current() !== this.shownPreset) this.notifyPresets();
    if (!renderer.lost?.()) return;
    this.comeBack(plugin);
    this.notifyPresets();
  }
}

/** The name a visualizer's list shows for a preset, kept with the favourite for "Ulubione". */
function presetLabel(renderer: ExternalVisualizer, id: string): string {
  for (const group of renderer.presetGroups?.() ?? []) {
    const found = group.presets.find((preset) => preset.id === id);
    if (found) return found.label;
  }
  return id;
}
