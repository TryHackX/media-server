import "./stage.css";

import extraCatalog from "virtual:voltviz-extra";
import logoFiles from "virtual:voltviz-logos";

import { NothingToPlay, PresetChoice } from "../choice";
import { Unavailable } from "../fetching";
import { FadingStage, startedLayer, type StartedLayer } from "../stage";
import { readStored, writeStored } from "../storage";
import type { ExternalOptions, ExternalVisualizer, PresetGroup } from "../types";
import { AudioEngine } from "./audio/AudioEngine";
import type { AudioFrame } from "./audio/types";
import { voltvizCatalog, type VoltVizEntry } from "./catalog";
import { halftoneStyle, halftoneVariants, type HalftoneLook, type HalftoneVariant } from "./halftone";
import dummyCover from "./images/dummycover.jpg";
import { HALFTONE, halftoneListed, logoListed, voltvizGroups, voltvizListing, webgpuAvailable } from "./listing";
import { traceLogo, type TracedPath } from "./logo";
import { halftoneOverlay, iconsOverlay, type HalftonePicture, type MountedOverlay } from "./overlays";
import type { VisualizerSettings } from "./types";
import { DeviceLost } from "./visualizers/lib/webgpu";
import type { ServerStateMetadata, VisualizerInstance, VisualizerModule } from "./visualizers/runtime/types";

/**
 * VoltViz: the visualizations of voltviz (MIT, vendored in this folder, see
 * LICENSE-voltviz.txt), each one a preset of this visualizer, driven frame by frame by the
 * panel's engine.
 *
 * The vendored files are upstream's `src/` (audio/, visualizers/, types.ts, data/) and
 * `images/`, changed only where they say "Fork:", besides import paths: no `.ts` extensions,
 * Sendspin's metadata type from visualizers/runtime/types.ts, `images/` inside this folder.
 *
 * Audio: voltviz's own audio engine, attached to the player's AnalyserNode
 * (audio/AudioEngine.ts, `attach`). The node's output feeds voltviz's analysis (onsets, tempo,
 * the beat grid) in an AudioWorklet, which is a script of its own from this origin as the
 * page's policy wants, and voltviz's pool of display analysers, so every visualization reads the
 * spectrum, waveform, bands and beats it was tuned on. Nothing is added to what is heard.
 *
 * "Auto" (choice.ts) shows a new visualization every 30 seconds. It draws unseen for a moment
 * (first frames, shader compilation) and then fades in over the one on screen, as voltviz
 * crossfades its own. The four raw WebGPU ones draw with WebGPU where the browser hands out a
 * device and with their WebGL 2 translation elsewhere (visualizers/lib/webgl2.ts); their names
 * say which.
 *
 * Your Logo is offered once per logo the build found in vendor/voltviz-logos
 * (scripts/voltviz-logos.mjs), a picture traced into outlines (logo.ts); for Auto they are one
 * card, and when it comes up one of the logos is picked at random.
 *
 * Halftone Pulse is followed by the choices its React overlay offers in voltviz (halftone.ts):
 * neon colours, each mode, each shape. Auto deals Halftone Pulse itself, the choices only when
 * they are among the favourites it deals from.
 *
 * Icons and Halftone Pulse also have voltviz's overlays, as plain DOM in their layer
 * (overlays.ts), resting with the panel's toolbar. Halftone Pulse's (Style: mode, shape, colours
 * at once) sets "your style", the look plain Halftone Pulse opens in from then on, kept per
 * browser; changed over one of the presets, what is on screen becomes Halftone Pulse in that style.
 */

const AUTO_SECONDS = 30;
/** How long an incoming visualization draws unseen, and how long it fades in. */
const WARMUP_MS = 300;
const FADE_MS = 500;
/** How often the track (title, artist, cover) is looked up. */
const TRACK_POLL_MS = 1000;
/** Without a frame for this long (panel closed, tab hidden), the analysis is paused. */
const IDLE_MS = 3000;
/**
 * voltviz renders at the device's pixel ratio up to 2; the panel can be a 4K screen, so the
 * picture is also capped at 1440p, as MilkDrop's is.
 */
const MAX_PIXEL_RATIO = 2;
const MAX_PIXELS = 2560 * 1440;
const STORAGE_KEY = "media-visualizer-preset:voltviz";
/** Halftone Pulse's look chosen in its overlay ("your style"), for plain Halftone Pulse. */
const HALFTONE_STYLE_KEY = "media-visualizer-voltviz-halftone";
/** Pictures are traced at most this size (the longer side); Your Logo needs no more detail. */
const LOGO_SIDE = 1024;
/** voltviz's default settings; its Settings panel is not part of the player. */
const SETTINGS: VisualizerSettings = { sensitivity: 1, speed: 1, hueShift: 0, scale: 1 };

/**
 * The cover the player's dock shows, once it has loaded. The player does not hand its track
 * to visualizers, and its Media Session entry carries no artwork, so it is read where it is.
 */
function dockCover(): string | null {
  const image = document.querySelector<HTMLImageElement>(".audio-dock__artwork.has-image .audio-dock__artwork-image");
  return image?.currentSrc || image?.src || null;
}

/** The track playing now, in the shape voltviz's visualizations read (Sendspin's metadata). */
function readTrack(announced: string): ServerStateMetadata | null {
  const session = "mediaSession" in navigator ? navigator.mediaSession.metadata : null;
  let title = session?.title ?? "";
  let artist = session?.artist ?? "";
  if (!title && announced) {
    const [first = "", second = ""] = announced.split(" — ");
    title = first;
    artist = second;
  }
  const cover = session?.artwork.find((artwork) => artwork.src)?.src ?? dockCover();
  if (!title && !artist && !cover) return null;
  return { title: title || null, artist: artist || null, album: session?.album || null, artwork_url: cover };
}

function sameTrack(left: ServerStateMetadata | null, right: ServerStateMetadata | null): boolean {
  return (left?.title ?? null) === (right?.title ?? null)
    && (left?.artist ?? null) === (right?.artist ?? null)
    && (left?.artwork_url ?? null) === (right?.artwork_url ?? null);
}

/** A logo's pixels, as the browser decodes its file (at most LOGO_SIDE on the longer side). */
async function logoPixels(url: string): Promise<ImageData> {
  // The load event, not decode(): decode() waits for the page to paint, which a page in the
  // background does not do.
  const image = new Image();
  await new Promise<void>((resolve, reject) => {
    image.onload = () => resolve();
    image.onerror = () => reject(new Error(`Logo ${url} could not be loaded`));
    image.src = url;
  });
  const scale = Math.min(1, LOGO_SIDE / Math.max(1, image.naturalWidth, image.naturalHeight));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) throw new Error("No 2D canvas for the logo");
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  return context.getImageData(0, 0, canvas.width, canvas.height);
}

type LogoShape = { svg: string } | { paths: TracedPath[] };

/** What Your Logo draws for each logo, fetched (and traced) once a page. */
const logoShapes = new Map<string, Promise<LogoShape>>();

/**
 * Your Logo with one of the owner's logos. The file is fetched, and a picture traced, while the
 * visualization loads, so a logo that cannot be had is skipped for the visit like a chunk that
 * cannot be fetched.
 */
function logoEntry(logo: { id: string; name: string; kind: "svg" | "image"; url: string }): VoltVizEntry {
  const shape = (): Promise<LogoShape> => {
    let pending = logoShapes.get(logo.id);
    if (!pending) {
      pending = logo.kind === "svg"
        ? fetch(logo.url).then(async (response): Promise<LogoShape> => {
          if (!response.ok) throw new Error(`Logo ${logo.url}: HTTP ${response.status}`);
          return { svg: await response.text() };
        })
        : logoPixels(logo.url).then((pixels): LogoShape => ({ paths: traceLogo(pixels) }));
      // A failure is not kept: the next try fetches again.
      pending.catch(() => logoShapes.delete(logo.id));
      logoShapes.set(logo.id, pending);
    }
    return pending;
  };
  return {
    ...logoListed(logo),
    load: async (): Promise<VisualizerModule> => {
      const [module, drawn] = await Promise.all([import("./visualizers/impl/YourLogo"), shape()]);
      return {
        default: async (context) => {
          const instance = await module.default(context);
          const api = instance.api as unknown as { loadSvg(svg: string): boolean; loadPaths(paths: TracedPath[]): boolean };
          if (!("svg" in drawn ? api.loadSvg(drawn.svg) : api.loadPaths(drawn.paths))) {
            instance.dispose();
            throw new Error(`Logo ${logo.name}: nothing to draw`);
          }
          return instance;
        }
      };
    }
  };
}

/**
 * Halftone Pulse with one of its overlay's choices: the adapter sets it as the overlay sets it
 * (setMode, setShape, setNeon) before the first frame (`look`, in mount), so it opens in that
 * look, and its overlay starts from it.
 */
function halftoneEntry(variant: HalftoneVariant): VoltVizEntry {
  return {
    ...halftoneListed(variant),
    load: () => import("./visualizers/impl/HalftonePulse"),
    overlay: "halftone",
    look: () => ({ ...variant.look })
  };
}

/**
 * The picture the listener chose in Halftone Pulse's overlay (voltviz's "Upload Image") in place of
 * the track's cover: an object URL of the file, so it never leaves the browser — not sent, not
 * stored. voltviz kept it while its overlay lived; here it stays while the page is open (Auto
 * dealing another visualization, the panel closed and opened), until "back to the cover", and
 * every Halftone Pulse takes it.
 */
let halftoneImage: string | null = null;

/** One mounted visualization: what its factory returned, and voltviz's overlay over it (Icons, Halftone Pulse). */
interface Mounted {
  instance: VisualizerInstance;
  overlay: MountedOverlay | null;
}

type Layer = StartedLayer<Mounted>;

export async function createVoltViz(analyser: AnalyserNode, options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  const [engine, webgpu] = await Promise.all([
    AudioEngine.attach(analyser, { autoGain: false, neural: false }),
    webgpuAvailable()
  ]);
  // Halftone Pulse's choices, the visualizations the owner added in vendor/voltviz-extra
  // (scripts/voltviz-extra.mjs), and Your Logo once per logo in vendor/voltviz-logos
  // (scripts/voltviz-logos.mjs). The raw WebGPU ones: WebGPU where there is an adapter, their
  // WebGL 2 translation elsewhere. Alphabetical, each visualization followed by its choices in
  // their own order (listing.ts, which the panel's search reads too).
  const { entries, ids } = voltvizListing<VoltVizEntry>([
    ...voltvizCatalog, ...halftoneVariants().map(halftoneEntry),
    ...(extraCatalog as readonly VoltVizEntry[]), ...logoFiles.map(logoEntry)
  ], webgpu);
  // Halftone Pulse itself opens in the listener's style (its overlay sets it).
  const plainHalftone = entries.get(HALFTONE);
  if (plainHalftone) entries.set(HALFTONE, { ...plainHalftone, overlay: "halftone", look: () => halftoneStyle(readStored(HALFTONE_STYLE_KEY)) });
  const gpuBackend = webgpu ? "webgpu" : "webgl";
  const variantOf = (id: string): string | undefined => entries.get(id)?.variantOf;
  // Auto deals cards: a visualization, or a family of them (Your Logo's logos), one of which is
  // then picked at random. A visualization and its choices are one card too, and the choices are
  // dealt only from the favourites: without them, Halftone Pulse comes up as it always did.
  const family = (id: string): string => entries.get(id)?.family ?? variantOf(id) ?? id;
  // What › can reach: Halftone Pulse's choices only from one of them, from anywhere else it goes past them.
  const reachable = (): readonly string[] => {
    const list = choice.list();
    return variantOf(choice.chosen) === undefined ? list.filter((id) => !variantOf(id)) : list;
  };
  let listener: (() => void) | null = null;
  const choice = new PresetChoice({
    visualizer: "voltviz", key: STORAGE_KEY, options, seconds: AUTO_SECONDS, members: () => ids, steps: reachable,
    dealt: (id) => !variantOf(id), card: family, doubtful: true, changed: () => listener?.()
  });
  if (!choice.list().length) {
    choice.dispose();
    engine.dispose();
    throw new NothingToPlay("No playable VoltViz visualizations");
  }
  const stage = new FadingStage<Layer>("voltviz-stage", FADE_MS, (id, error) => {
    console.warn("VoltViz: visualization unavailable", id, error);
    if (error instanceof Unavailable) choice.miss(id);
    else if (error instanceof DeviceLost) choice.gone([id]);
    else choice.fail(id);
  }, WARMUP_MS);
  let destroyed = false;
  let width = 0;
  let height = 0;
  let dpr = 1;
  let announced = "";
  let track = readTrack("");
  let trackCheckAt = 0;
  let renderedAt = performance.now();
  const idle = window.setInterval(() => {
    if (performance.now() - renderedAt > IDLE_MS) engine.suspend();
  }, IDLE_MS);
  let audio: AudioFrame | null = null;

  /**
   * The cover, for a visualization that takes an image but does not read the track (Blur
   * Image, which starts with voltviz's stand-in cover); those with a `metadata` hook find the
   * cover in the track themselves.
   */
  const feedCover = (instance: VisualizerInstance, changed: boolean): void => {
    const cover = track?.artwork_url ?? (changed ? dummyCover : null);
    if (instance.metadata || !cover) return;
    const setImage = instance.api?.["setImage"] as unknown as ((url: string) => void) | undefined;
    if (typeof setImage !== "function") return;
    try {
      setImage(cover);
    } catch { /* obraz to ozdoba */ }
  };

  /**
   * A look chosen in Halftone Pulse's overlay: from now on the listener's style, plain Halftone
   * Pulse's. Over one of its presets, what is on screen is that no longer: it becomes Halftone
   * Pulse (in the list, the choice and the star), without a new start.
   */
  const restyle = (layer: Layer, look: HalftoneLook): void => {
    writeStored(HALFTONE_STYLE_KEY, JSON.stringify(look));
    if (layer.id === HALFTONE || !entries.has(HALFTONE)) return;
    const was = layer.id;
    layer.id = HALFTONE;
    if (choice.current === was) choice.shown(HALFTONE);
    if (choice.chosen === was) choice.choose(HALFTONE);
    listener?.();
  };

  /** The listener's picture (or the cover again, null) to every Halftone Pulse on the stage. */
  const showPicture = (): void => {
    for (const { id, made } of stage.layers) {
      if (!made || entries.get(id)?.overlay !== "halftone") continue;
      try {
        (made.instance.api as unknown as { setImage(url: string | null): void }).setImage(halftoneImage);
      } catch { /* obraz to ozdoba */ }
      made.overlay?.refresh?.();
    }
  };

  /** "Upload Image": the file as an object URL, once the browser has shown it can draw it. */
  const picture: HalftonePicture = {
    chosen: () => halftoneImage !== null,
    async choose(file: File): Promise<boolean> {
      const url = URL.createObjectURL(file);
      try {
        const test = new Image();
        test.src = url;
        await test.decode();
      } catch {
        URL.revokeObjectURL(url);
        return false;
      }
      const old = halftoneImage;
      halftoneImage = url;
      showPicture();
      if (old) URL.revokeObjectURL(old);
      return true;
    },
    clear(): void {
      const old = halftoneImage;
      halftoneImage = null;
      showPicture();
      if (old) URL.revokeObjectURL(old);
    }
  };

  /** voltviz's overlay over a visualization that has one, once it has started. */
  const overlayFor = (entry: VoltVizEntry, layer: Layer, instance: VisualizerInstance, look: HalftoneLook | null): MountedOverlay | null => {
    const api = instance.api as unknown;
    try {
      const box = layer.element as HTMLDivElement;
      if (entry.overlay === "icons") return iconsOverlay(box, api as Parameters<typeof iconsOverlay>[1]);
      if (entry.overlay === "halftone" && look) {
        return halftoneOverlay(box, api as Parameters<typeof halftoneOverlay>[1], look, (next) => restyle(layer, next), picture);
      }
    } catch (error) {
      // The overlay is an extra: the visualization plays on without it.
      console.warn("VoltViz: overlay failed", layer.id, error);
    }
    return null;
  };

  /** Starts a visualization in its container; Halftone Pulse in its look and with the listener's picture before the first frame. */
  const mount = async (entry: VoltVizEntry, container: HTMLDivElement): Promise<{ instance: VisualizerInstance; look: HalftoneLook | null }> => {
    const factory = await entry.load().then((module) => module.default).catch((error: unknown) => {
      throw new Unavailable(String(error));
    });
    const instance = await factory({ container, width, height, dpr, settings: SETTINGS, metadata: track, gpuBackend });
    const look = entry.look?.() ?? null;
    try {
      if (look) {
        const api = instance.api as unknown as { setMode(mode: string): void; setShape(shape: string): void; setNeon(on: boolean): void; setImage(url: string | null): void };
        api.setMode(look.mode);
        api.setShape(look.shape);
        api.setNeon(look.neon);
        if (halftoneImage) api.setImage(halftoneImage);
      }
      instance.resize?.(width, height, dpr);
    } catch (error) {
      instance.dispose();
      throw error;
    }
    feedCover(instance, false);
    return { instance, look };
  };

  const show = (id: string): void => {
    const entry = entries.get(id)!;
    const element = document.createElement("div");
    let startedAt = 0;
    let previous = 0;
    const started = mount(entry, element).then(({ instance, look }): Mounted => ({ instance, overlay: overlayFor(entry, layer, instance, look) }));
    const layer: Layer = startedLayer(id, element, started, {
      paint({ instance }, time): void {
        startedAt ||= time;
        const dt = previous ? Math.min(0.1, Math.max(0, (time - previous) / 1000)) : 0;
        previous = time;
        instance.frame({ audio: audio!, settings: SETTINGS, metadata: track, time: (time - startedAt) / 1000, dt, width, height, dpr });
      },
      close({ instance, overlay }): void {
        overlay?.dispose();
        const canvases = [...element.querySelectorAll("canvas")];
        instance.dispose();
        // Their memory back now, not when they are collected: phones have little of it for canvases.
        for (const canvas of canvases) canvas.width = canvas.height = 0;
      }
    });
    stage.enter(layer);
  };

  /** The track changed: every visualization that reads it is told. */
  const refreshTrack = (now: number): void => {
    if (now < trackCheckAt) return;
    trackCheckAt = now + TRACK_POLL_MS;
    const next = readTrack(announced);
    if (sameTrack(next, track)) return;
    const coverChanged = (next?.artwork_url ?? null) !== (track?.artwork_url ?? null);
    track = next;
    for (const { id, made } of stage.layers) {
      if (!made) continue;
      try {
        made.instance.metadata?.(track);
      } catch (error) {
        console.warn("VoltViz: metadata failed", id, error);
      }
      if (coverChanged) feedCover(made.instance, true);
    }
  };

  let size = "";
  return {
    canvas: stage.element,
    presets: () => choice.list(),
    // One list without headings, but for the choices of a visualization (Halftone Pulse's modes
    // and shapes), each kind under its own.
    presetGroups: (): readonly PresetGroup[] => voltvizGroups(choice.list(), entries),
    chosen: () => choice.chosen,
    current: () => choice.current,
    randomPool: reachable,
    setListener(next: (() => void) | null): void {
      listener = next;
    },
    setAutoFilter: (favourites) => choice.setFavorites(favourites),
    choose: (id) => choice.choose(id),
    next: () => choice.next(),
    announce(text: string): void {
      announced = text;
      trackCheckAt = 0;
      // A new song: voltviz looks for its beat afresh instead of carrying the last one over.
      engine.notifySongChange();
    },
    render(time: number): void {
      if (destroyed || !width) return;
      renderedAt = performance.now();
      engine.resume();
      refreshTrack(time);
      audio = engine.frame(time);
      stage.play(choice, time, show);
    },
    resize(nextWidth: number, nextHeight: number): void {
      const ratio = Math.max(0.5, Math.min(
        MAX_PIXEL_RATIO,
        window.devicePixelRatio || 1,
        Math.sqrt(MAX_PIXELS / Math.max(1, nextWidth * nextHeight))
      ));
      const key = `${nextWidth}x${nextHeight}@${ratio.toFixed(3)}`;
      if (key === size) return;
      size = key;
      width = nextWidth;
      height = nextHeight;
      dpr = ratio;
      for (const { id, made } of stage.layers) {
        try {
          made?.instance.resize?.(width, height, dpr);
        } catch (error) {
          console.warn("VoltViz: resize failed", id, error);
        }
      }
    },
    destroy(): void {
      destroyed = true;
      listener = null;
      window.clearInterval(idle);
      choice.dispose();
      stage.clear();
      engine.dispose();
      stage.element.remove();
    }
  };
}
