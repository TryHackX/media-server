import { t } from "../i18n";
import { pixelRatio } from "./adaptive";
import { giveAnalyser, takeAnalyser } from "./analysers";
import { decimate, rateFactor, scaledFftSize } from "./audio-rate";
import { NothingToPlay, PresetChoice } from "./choice";
import { classicVisualizers } from "./classic";
import { fablePreset, fablePresetGroups, fablePresetIds } from "./fable/catalog";
import type { FableHost } from "./fable/host";
import type { MountedOverlay } from "./fable/overlay";
import { compilesInBackground, fableSupported } from "./fable/support";
import { fieldVisualizers } from "./fields";
import { FrameLimit } from "./frame-limit";
import { INTERNAL_ORDER } from "./internal-plugin";
import { psychedelicVisualizers } from "./psychedelic";
import { radialVisualizers } from "./radial";
import { showcaseVisualizers } from "./showcase";
import { spectrumVisualizers } from "./spectrum";
import { FadingStage, type StageLayer } from "./stage";
import { readStored } from "./storage";
import type { ExternalOptions, ExternalVisualizer, PresetGroup, VisualizerPlugin } from "./types";

/**
 * Internal: the player's own visualizations as the presets of one visualizer.
 *
 * The 2D ones draw as they always did — each on a canvas of its own with the analyser settings
 * it was made for (its fftSize and smoothing, on an AnalyserNode of its own behind the
 * player's, read at 44.1/48 kHz on a faster device as audio-rate.ts explains).
 *
 * The Fable ones (fable/: ten visualizations, four presets each) are drawn with WebGL 2 on one
 * canvas they all share, by a host that fetches a visualization the first time one of its
 * presets is shown. They are listed where the browser can draw them (fable/support.ts), under
 * a heading per visualization.
 *
 * "Auto" (choice.ts) shows a new one every 30 seconds. Between two Fable presets the host mixes the
 * two pictures itself; every other way round the incoming canvas fades in over the one under it
 * (stage.ts).
 */

const AUTO_SECONDS = 30;
/** The fade between two visualizations, on the stage and in the Fable host's mix. */
const FADE_MS = 1200;
const STORAGE_KEY = "media-visualizer-preset:internal";
/** Where the panel kept its choice when these were visualizers of their own. */
const FORMER_CHOICE_KEY = "media-visualizer-mode";

/** What is laid out for one size starts again at another. */
interface Layer extends StageLayer {
  resized?(): void;
}

/** The player's own 2D visualizations, by id. */
function visualizations(): Map<string, VisualizerPlugin> {
  const all = new Map<string, VisualizerPlugin>();
  for (const plugin of [
    ...spectrumVisualizers, ...radialVisualizers, ...fieldVisualizers,
    ...classicVisualizers, ...psychedelicVisualizers, ...showcaseVisualizers
  ]) all.set(plugin.id, plugin);
  return all;
}

/**
 * Internal's list — for the visualizer and for the panel's search across visualizers, which
 * therefore offer the same presets under the same names: the 2D visualizations in
 * INTERNAL_ORDER under their own names, without a heading, then the Fable visualizations, a
 * heading each with its presets, where the browser can draw them.
 */
export function internalPresetGroups(all: ReadonlyMap<string, VisualizerPlugin> = visualizations(), fable = fableSupported()): PresetGroup[] {
  const flat: PresetGroup = { label: "", presets: INTERNAL_ORDER.filter((id) => all.has(id)).map((id) => ({ id, label: all.get(id)?.label ?? id })) };
  return fable ? [flat, ...fablePresetGroups(t)] : [flat];
}

export async function createInternal(analyser: AnalyserNode, options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  const all = visualizations();
  // The Fable presets' host comes with the list that offers them; a browser that cannot draw
  // them, or a chunk that cannot be fetched, leaves Internal as it was.
  const fable = fableSupported() ? await import("./fable/host").catch(() => null) : null;
  const fableIds = fable ? fablePresetIds() : [];
  const ids = [...INTERNAL_ORDER.filter((id) => all.has(id)), ...fableIds];
  if (!ids.length) throw new NothingToPlay("No internal visualizations");
  const factor = rateFactor(analyser.context.sampleRate);

  let listener: (() => void) | null = null;
  // The choice: this visualizer's own, else the one the panel had when these were separate.
  const choice = new PresetChoice({
    visualizer: "internal", key: STORAGE_KEY, fallback: readStored(FORMER_CHOICE_KEY), options, seconds: AUTO_SECONDS,
    members: () => ids, dealt: (id) => compilesInBackground() || !fablePreset(id)?.entry.heavy, doubtful: true, changed: () => listener?.()
  });
  const stage = new FadingStage<Layer>("internal-stage", FADE_MS, (id, error) => {
    console.warn("Internal visualization failed", id, error);
    choice.fail(id);
    // The Fable presets have a calm mode of their own (fable/core/post.ts).
  }, 0, (layer) => layer.element !== host?.canvas);
  let host: FableHost | null = null;
  let overlay: MountedOverlay | null = null;
  let width = 0;
  let height = 0;
  let scale = 1;
  let destroyed = false;
  let preparing = false;

  /** A 2D visualization, read and drawn as the engine drew them. */
  const flatLayer = (plugin: VisualizerPlugin): Layer => {
    const canvas = document.createElement("canvas");
    // An alpha channel, as on the engine's own canvas: several visualizations fade old frames
    // out with "destination-out" and paint their backdrop themselves.
    const context = canvas.getContext("2d", { alpha: true });
    const node = takeAnalyser(analyser, scaledFftSize(plugin.fftSize ?? 2048, factor), plugin.smoothing ?? 0.85);
    const samples = node.fftSize / factor;
    const frequency = new Uint8Array(new ArrayBuffer(samples / 2));
    const waveform = new Uint8Array(new ArrayBuffer(samples));
    const rawFrequency = new Uint8Array(new ArrayBuffer(node.frequencyBinCount));
    const rawWaveform = new Uint8Array(new ArrayBuffer(node.fftSize));
    const limit = plugin.perFrame ? new FrameLimit() : null;
    let previous = 0;
    plugin.reset?.();
    return {
      id: plugin.id,
      element: canvas,
      paint(time): boolean | "same" {
        if (!context) throw new Error("Canvas 2D is not available");
        if (limit?.passes(time) === false) return "same";
        const pixelWidth = Math.max(1, Math.floor(width * scale));
        const pixelHeight = Math.max(1, Math.floor(height * scale));
        if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
          canvas.width = pixelWidth;
          canvas.height = pixelHeight;
        }
        context.setTransform(scale, 0, 0, scale, 0, 0);
        if (factor === 1) {
          node.getByteFrequencyData(frequency);
          node.getByteTimeDomainData(waveform);
        } else {
          node.getByteFrequencyData(rawFrequency);
          frequency.set(rawFrequency.subarray(0, frequency.length));
          node.getByteTimeDomainData(rawWaveform);
          decimate(rawWaveform, factor, waveform);
        }
        const delta = previous ? Math.min(80, Math.max(0, time - previous)) : 16;
        previous = time;
        plugin.render({ canvas, context, analyser: node, frequency, waveform, sampleRate: node.context.sampleRate / factor, width, height, time, delta });
        return true;
      },
      resized: () => plugin.reset?.(),
      drop: () => giveAnalyser(analyser, node)
    };
  };

  /** The Fable presets' shared canvas, showing `id` once it can. */
  const fableLayer = (first: string, playing: FableHost): Layer => {
    let id = first;
    return {
      get id(): string {
        return id;
      },
      element: playing.canvas,
      paint(time): boolean {
        const drawn = playing.render(time, width, height);
        id = playing.shown() || id;
        for (const missed of playing.takeMissed()) choice.miss(missed);
        for (const failed of playing.takeFailures()) choice.fail(failed);
        return drawn;
      },
      drop: () => playing.clear()
    };
  };

  const show = (id: string): void => {
    const plugin = all.get(id);
    if (plugin) {
      stage.enter(flatLayer(plugin));
      return;
    }
    if (!fable) return;
    // From one Fable preset to another: their host mixes the two on the canvas it has.
    if (host && stage.shown?.element === host.canvas) {
      host.show(id);
      return;
    }
    try {
      host ??= fable.createFableHost(analyser, FADE_MS);
    } catch (error) {
      // No context to be had: too many on the page, or the driver refusing.
      console.warn("Fable presets cannot start", error);
      choice.gone([id], fableIds);
      return;
    }
    stage.evict(host.canvas);
    stage.enter(fableLayer(id, host));
    host.show(id);
  };

  /** The graphics card was taken away: the Fable canvas is done with, and the next one is made when it is needed. */
  const abandon = (lost: FableHost): void => {
    const interrupted = [lost.shown(), lost.pending()].filter(Boolean);
    overlay?.dispose();
    overlay = null;
    stage.evict(lost.canvas);
    lost.destroy();
    host = null;
    choice.gone(interrupted, fableIds);
  };

  /** The picture control over the presets that work on one (fable/overlay.ts), and only over them. */
  const followOverlay = (): void => {
    const wanted = Boolean(fable && host && stage.shown?.element === host.canvas && fablePreset(choice.current)?.entry.usesSource);
    if (wanted && !overlay && fable && host) overlay = fable.pictureOverlay(stage.element, host.picture);
    else if (!wanted && overlay) {
      overlay.dispose();
      overlay = null;
    }
  };

  return {
    canvas: stage.element,
    calmsItself: true,
    presets: () => choice.list(),
    presetGroups: (): readonly PresetGroup[] => {
      const offered = new Set(choice.list());
      return internalPresetGroups(all, fable !== null)
        .map((group) => ({ ...group, presets: group.presets.filter((preset) => offered.has(preset.id)) }))
        .filter((group) => group.presets.length > 0);
    },
    chosen: () => choice.chosen,
    current: () => choice.current,
    setListener(next: (() => void) | null): void {
      listener = next;
    },
    setAutoFilter: (favourites) => choice.setFavorites(favourites),
    choose: (id) => choice.choose(id),
    next: () => choice.next(),
    preparing: () => preparing,
    announce: () => undefined,
    render(time: number): void {
      if (destroyed || !width) return;
      if (host?.lost()) abandon(host);
      if (host?.pending() && !choice.wants(host.pending())) host.cancel();
      stage.play(choice, time, show);
      followOverlay();
      const now = host?.preparing() ?? false;
      if (now === preparing) return;
      preparing = now;
      listener?.();
    },
    pause: () => host?.pause(),
    resize(nextWidth: number, nextHeight: number): void {
      const nextScale = pixelRatio(nextWidth, nextHeight);
      if (nextWidth === width && nextHeight === height && nextScale === scale) return;
      const first = !width;
      width = nextWidth;
      height = nextHeight;
      scale = nextScale;
      // Particles and trails laid out for the old size start again, as the engine had them.
      // (The Fable presets keep theirs: their buffers are resized with the picture in them.)
      if (!first) for (const layer of stage.layers) layer.resized?.();
    },
    destroy(): void {
      destroyed = true;
      listener = null;
      choice.dispose();
      overlay?.dispose();
      overlay = null;
      stage.clear();
      host?.destroy();
      host = null;
      stage.element.remove();
    }
  };
}
