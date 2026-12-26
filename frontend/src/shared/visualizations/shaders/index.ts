import { t } from "../../i18n";
import { PresetChoice } from "../choice";
import { failedPresets } from "../failed-presets";
import { fetchJson, FILE_LIMIT_MS, Unavailable } from "../fetching";
import { presetDeck } from "../random-next";
import { readStored, writeStored } from "../storage";
import type { ExternalOptions, ExternalVisualizer, PresetGroup, PresetPool } from "../types";
import { ShaderAudio } from "./audio";
import { CROSSFADE_SECONDS, CROSSFADE_VERTEX, type CompiledProgram, type FrameState, Gpu, Graph, limitSize, type Target, texturesAvailable } from "./runner";
import { shaderListing, shaderPresetGroups } from "./listing";
import { TextureBank } from "./textures";
import type { AudioName, CrossfadeShader, Program, ShaderBuildInfo, ShaderEntry, ShaderIndex } from "./types";

/**
 * Shadery: the visualizations of Monkey Hi Hat (Volt's Laboratory) and of music_visualizer, as the
 * presets of one visualizer, drawn by this folder's WebGL 2 runner from what the build converted
 * (scripts/shader-visualizers.mjs, from frontend/vendor/shader-visualizers/).
 *
 * The list groups them by where they come from and what they are: Monkey Hi Hat's visualizers
 * that follow the music, its VertexShaderArt-style ones, those that do not listen, its effects,
 * and music_visualizer's. An effect is shown over a visualization drawn at random from those that
 * follow the music and do not exclude that effect, fading in over it as Monkey Hi Hat fades one in.
 *
 * "Auto" (choice.ts) deals the presets of the chosen source that follow the music, a new one every 30
 * seconds (twice that for those Monkey Hi Hat plays twice as long). The next one compiles while the
 * one on screen plays on, and comes in through one of Volt's Laboratory's crossfades over two
 * seconds, a plain fade without them.
 *
 * The picture is drawn at the screen's pixels (up to twice the CSS size, 1440p at most), at each
 * shader's own resolution limit, and smaller when the device cannot keep up; 60 frames a second at
 * most, as Monkey Hi Hat draws them.
 */

const AUTO_SECONDS = 30;
const STORAGE_KEY = "media-visualizer-preset:shaders";
const POOL_KEY = "media-visualizer-pack:shaders";
const ALL_POOL = "all";
const MAX_PIXEL_RATIO = 2;
const MAX_PIXELS = 2560 * 1440;
/** Monkey Hi Hat's FrameRateLimit: feedback shaders move per frame, not per second. */
const FRAME_MS = 1000 / 60;
/** How long the picture may stay black while music plays before Auto moves on. */
const DARK_SECONDS = 6;
/** The picture may get this much smaller, side by side, when frames come too slowly. */
const MIN_SCALE = 0.35;

/** Visualizations tried under an effect when their files do not come. */
const UNDER_TRIES = 3;

interface Layer {
  entry: ShaderEntry;
  graph: Graph | null;
  /** An effect: the visualization it is drawn over. */
  under: ShaderEntry | null;
  /** When it was ready (0 while it loads). */
  readyAt: number;
}

export async function createShaders(
  analyser: AnalyserNode,
  options: ExternalOptions = {},
  info: ShaderBuildInfo
): Promise<ExternalVisualizer> {
  const index = await fetchJson(info.index) as ShaderIndex;
  const canvas = document.createElement("canvas");
  canvas.className = "visualizer-panel__canvas visualizer-panel__canvas--webgl";
  const created = canvas.getContext("webgl2", {
    alpha: false, antialias: false, depth: false, stencil: false, premultipliedAlpha: false,
    preserveDrawingBuffer: false, powerPreference: "high-performance"
  });
  if (!created) throw new Error("WebGL 2 is not available");
  const gl: WebGL2RenderingContext = created;
  const crossfadeSources = (index.crossfades
    ? await fetchJson(index.crossfades, FILE_LIMIT_MS).catch((error: unknown) => {
        console.warn("Shaders: crossfades unavailable", error);
        return [];
      })
    : []) as CrossfadeShader[];

  const gpu = new Gpu(gl);
  const bank = new TextureBank(gl, { images: index.images });
  const audio = new ShaderAudio(gl, analyser);

  // ---- the list (listing.ts, which the panel's search reads too)
  const { entries, ordered } = shaderListing(index);
  const failed = failedPresets("shaders");
  const sources = [...new Set(ordered.map((entry) => entry.source))];
  const pools: PresetPool[] = sources.length > 1 ? [
    { id: ALL_POOL, label: t("Wszystkie źródła") },
    { id: "volts", label: "Monkey Hi Hat (Volt's Laboratory)" },
    { id: "mv", label: "music_visualizer" }
  ] : [];
  const persist = options.persist !== false;
  let pool = persist ? readStored(POOL_KEY) ?? ALL_POOL : ALL_POOL;
  let members: string[] = [];
  const setPool = (id: string): void => {
    pool = pools.some((candidate) => candidate.id === id) ? id : ALL_POOL;
    members = ordered.filter((entry) => pool === ALL_POOL || entry.source === pool).map((entry) => entry.id);
  };
  setPool(pool);
  const remember = (): void => {
    if (persist) writeStored(POOL_KEY, pool);
  };
  // One outside the source chosen (the panel's search found it there): every source, remembered as a
  // source chosen in the list would be.
  const reach = (id: string | undefined): void => {
    if (id === undefined || !entries.has(id) || members.includes(id)) return;
    setPool(ALL_POOL);
    remember();
  };
  reach(options.preset);

  // ---- what is on screen
  let base: Layer | null = null;
  let incoming: Layer | null = null;
  let transition: { startedAt: number; program: CompiledProgram | null } | null = null;
  let listener: (() => void) | null = null;
  let destroyed = false;
  const lost = (): boolean => destroyed || gl.isContextLost();
  const choice = new PresetChoice({
    visualizer: "shaders", key: STORAGE_KEY, options, seconds: AUTO_SECONDS, lost,
    members: () => members, dealt: (id) => entries.get(id)!.audio, changed: () => listener?.()
  });
  let cssWidth = 0;
  let cssHeight = 0;
  let ratio = 1;
  let scale = 1;
  const scales = new Map<string, number>();
  let lastFrame = 0;
  const intervals: number[] = [];
  let adaptedAt = 0;
  const seed = Math.random();
  let darkSince = 0;
  let probedAt = 0;
  const samples = new Uint8Array(new ArrayBuffer(2048));
  const programs = new Map<string, Promise<Program>>();
  const fadeDeck = presetDeck(crossfadeSources.map((_, at) => String(at)));
  let nextFade: CompiledProgram | null = null;
  let nextFadeIndex = -1;
  const brokenFades = new Set<number>();
  const fadeRandom = { random: Math.random(), random4: [Math.random(), Math.random(), Math.random(), Math.random()] };
  let transitionFrame = 0;

  const loadProgram = (url: string): Promise<Program> => {
    let pending = programs.get(url);
    if (!pending) {
      pending = fetchJson(url, FILE_LIMIT_MS) as Promise<Program>;
      pending.catch(() => programs.delete(url));
      programs.set(url, pending);
    }
    return pending;
  };

  /** A preset that did not come in: tried again later when its files did not come, out of the list when it failed. */
  const refuse = (entry: ShaderEntry, error: unknown): void => {
    const missing = error instanceof Unavailable;
    console.warn(missing ? "Shader visualization unavailable" : "Shader visualization failed", entry.id, error);
    if (missing) choice.miss(entry.id);
    else choice.fail(entry.id);
  };

  /** A visualization to put under an effect: one that follows the music and does not exclude it. */
  const underFor = (effect: ShaderEntry, avoid: ReadonlySet<string>): ShaderEntry | undefined => {
    const name = effect.file.toLowerCase();
    const candidates = ordered.filter((entry) => entry.source === "volts" && entry.kind === "viz" && entry.audio
      && !failed.has(entry.id) && choice.reachable(entry.id) && !avoid.has(entry.id) && !(entry.blacklist ?? []).includes(name));
    return candidates[Math.floor(Math.random() * candidates.length)];
  };

  const loadUnder = async (effect: ShaderEntry): Promise<{ entry: ShaderEntry; program: Program }> => {
    const tried = new Set<string>();
    for (;;) {
      const entry = tried.size < UNDER_TRIES ? underFor(effect, tried) : undefined;
      if (!entry) throw new Unavailable("no visualization to draw the effect over");
      tried.add(entry.id);
      try {
        return { entry, program: await loadProgram(entry.url) };
      } catch (error) {
        console.warn("Shader visualization unavailable", entry.id, error);
      }
    }
  };

  /** The sizes a layer draws at: the canvas's (made smaller by `scale`), within each shader's limit. */
  const resizeLayer = (layer: Layer): void => {
    const graph = layer.graph;
    if (!graph || !canvas.width) return;
    const width = canvas.width * scale;
    const height = canvas.height * scale;
    graph.resize(...limitSize(width, height, graph.program.limit));
    const under = graph.primary;
    if (under) {
      const limit = graph.program.applyPrimaryLimit && under.program.fxLimit ? under.program.fxLimit : under.program.limit;
      under.resize(...limitSize(width, height, limit));
    }
  };

  const build = async (layer: Layer): Promise<void> => {
    const entry = layer.entry;
    const program = await loadProgram(entry.url);
    if (layer !== incoming) return;
    if (!texturesAvailable(program, bank)) throw new Error("textures this build does not have");
    const graph = new Graph(gpu, program, bank);
    layer.graph = graph;
    if (entry.kind === "fx") {
      const under = await loadUnder(entry);
      if (layer !== incoming) return;
      graph.primary = new Graph(gpu, under.program, bank);
      graph.setFxUniforms(under.program.fxUniforms?.[entry.file.toLowerCase()]);
      layer.under = under.entry;
    }
    resizeLayer(layer);
  };

  const dropLayer = (layer: Layer | null): void => {
    layer?.graph?.destroy();
    if (layer) layer.graph = null;
  };

  /** Load a preset above the one on screen; it comes in once it has compiled. */
  const show = (id: string): void => {
    const entry = entries.get(id);
    if (!entry || lost()) return;
    if (incoming) {
      // A change cut short: what already comes in stays, what still loads goes.
      if (incoming.readyAt && transition) settle();
      else dropLayer(incoming);
      incoming = null;
    }
    const layer: Layer = { entry, graph: null, under: null, readyAt: 0 };
    incoming = layer;
    scale = scales.get(id) ?? 1;
    void build(layer).catch((error: unknown) => {
      if (layer !== incoming) return;
      dropLayer(layer);
      incoming = null;
      refuse(entry, error);
    });
  };

  /** The incoming preset takes the screen; the one under it goes. */
  const settle = (): void => {
    if (!incoming) return;
    if (base && base !== incoming) dropLayer(base);
    base = incoming;
    incoming = null;
    if (transition?.program) gpu.release(transition.program);
    transition = null;
    intervals.length = 0;
    prepareFade();
  };

  /** The next crossfade, compiling while the preset on screen plays; none this browser refused. */
  const prepareFade = (): void => {
    if (nextFade || brokenFades.size >= crossfadeSources.length) return;
    for (let attempt = 0; attempt < crossfadeSources.length * 2; attempt += 1) {
      const at = Number(fadeDeck());
      const source = crossfadeSources[at];
      if (!source || brokenFades.has(at)) continue;
      nextFade = gpu.acquire(CROSSFADE_VERTEX, source.fragment);
      nextFadeIndex = at;
      return;
    }
  };

  /** One frame of a layer: the effect over its visualization, or the visualization. */
  const renderLayer = (layer: Layer, state: FrameState): Target | null => {
    const graph = layer.graph;
    if (graph?.state !== "ready") return null;
    const under = graph.primary ? graph.primary.render(state, audio, null) : null;
    if (graph.primary && !under) return null;
    return graph.render(state, audio, under);
  };

  const audioNeeds = (): { eyecandy: Set<AudioName>; stereo: boolean } => {
    const eyecandy = new Set<AudioName>();
    let stereo = false;
    for (const layer of [base, incoming]) {
      for (const graph of [layer?.graph, layer?.graph?.primary]) {
        if (!graph || graph.state !== "ready") continue;
        for (const name of graph.eyecandy) eyecandy.add(name);
        stereo ||= graph.stereo;
      }
    }
    return { eyecandy, stereo };
  };

  /** Frames that come too slowly make the picture smaller; a long run of fast ones, larger again. */
  const adapt = (now: number): void => {
    if (!lastFrame) return;
    intervals.push(now - lastFrame);
    if (intervals.length > 90) intervals.shift();
    if (transition || incoming || now - adaptedAt < 1500 || intervals.length < 45) return;
    const sorted = [...intervals].sort((a, b) => a - b);
    const median = sorted[Math.floor(sorted.length / 2)]!;
    let next = scale;
    if (median > 30 && scale > MIN_SCALE) next = Math.max(MIN_SCALE, scale * 0.8);
    else if (median < 19 && scale < 1 && intervals.length >= 90) next = Math.min(1, scale * 1.12);
    if (next === scale) return;
    scale = next;
    adaptedAt = now;
    intervals.length = 0;
    if (base) {
      scales.set(base.entry.id, scale);
      resizeLayer(base);
    }
  };

  /** Black while music plays: Auto moves on rather than wait out the preset's turn. */
  const watchForDark = (now: number, picture: Target): void => {
    if (!choice.auto || now - probedAt < 1000) return;
    probedAt = now;
    const brightest = gpu.brightness(picture);
    analyser.getByteTimeDomainData(samples.subarray(0, Math.min(samples.length, analyser.fftSize)));
    let loudest = 0;
    for (const sample of samples) loudest = Math.max(loudest, Math.abs(sample - 128));
    if (brightest <= 2 && loudest > 6) {
      darkSince ||= now;
      if (now - darkSince > DARK_SECONDS * 1000) {
        darkSince = 0;
        choice.hurry();
      }
    } else darkSince = 0;
  };

  return {
    canvas,
    presets: () => choice.list(),
    presetGroups: (): readonly PresetGroup[] => shaderPresetGroups(ordered, new Set(choice.list())),
    pools: () => pools,
    pool: () => pool,
    choosePool(id: string): void {
      if (id === pool) return;
      setPool(id);
      remember();
      choice.relist();
    },
    chosen: () => choice.chosen,
    current: () => choice.current,
    setListener(next: (() => void) | null): void {
      listener = next;
    },
    setAutoFilter: (favourites) => choice.setFavorites(favourites),
    choose(id: string): void {
      reach(id);
      choice.choose(id);
    },
    next: () => choice.next(),
    lost,
    announce: () => undefined,
    render(time: number): void {
      if (lost() || !cssWidth) return;
      // At most 60 frames a second: a faster display shows each frame for two of its own.
      if (lastFrame && time - lastFrame < FRAME_MS - 2) return;
      adapt(time);
      lastFrame = time;
      const next = choice.due(time);
      if (incoming && !incoming.readyAt && !choice.wants(incoming.entry.id)) {
        dropLayer(incoming);
        incoming = null;
      }
      if (next !== null) show(next);
      // The incoming preset: compiled yet? Not if it failed.
      const coming = incoming;
      if (coming?.graph && (coming.entry.kind !== "fx" || coming.under)) {
        if (coming.graph.poll()) {
          if (!coming.readyAt) {
            coming.readyAt = time;
            choice.shown(coming.entry.id, coming.entry.switchHint?.toLowerCase() === "double" ? 2 : 1);
            if (!base) settle();
            else {
              transition = { startedAt: time, program: nextFade && gpu.poll(nextFade) && nextFade.state === "ready" ? nextFade : null };
              if (transition.program) nextFade = null;
              transitionFrame = 0;
            }
          }
        } else if (coming.graph.state === "failed") {
          const under = coming.graph.primary?.state === "failed" ? coming.under : null;
          const { error } = coming.graph;
          dropLayer(coming);
          incoming = null;
          refuse(under ?? coming.entry, error);
          // Only the visualization under an effect failed: the effect comes in over another.
          if (under && choice.wants(coming.entry.id)) show(coming.entry.id);
        }
      }
      if (nextFade && gpu.poll(nextFade) && nextFade.state === "failed") {
        // A crossfade this browser will not compile: the next one in the deck instead.
        console.warn("Shader crossfade failed", crossfadeSources[nextFadeIndex]?.name, nextFade.error);
        brokenFades.add(nextFadeIndex);
        gpu.release(nextFade);
        nextFade = null;
        prepareFade();
      }
      const state: FrameState = { now: time, fxActive: base?.entry.kind === "fx", seed, randomNumber: Math.random() };
      audio.update(time, audioNeeds());
      const shownLayer = base;
      const older = shownLayer ? renderLayer(shownLayer, state) : null;
      if (transition && incoming?.readyAt) {
        const newer = renderLayer(incoming, { ...state, fxActive: incoming.entry.kind === "fx" });
        const level = (time - transition.startedAt) / (CROSSFADE_SECONDS * 1000);
        if (newer && older) {
          if (transition.program) {
            gpu.crossfade(transition.program, older.texture, newer.texture, level, {
              seconds: (time - transition.startedAt) / 1000, frame: transitionFrame, ...fadeRandom, seed, randomNumber: state.randomNumber
            }, canvas.width, canvas.height);
          } else if (!gpu.mixInto(null, older.texture, newer.texture, level, canvas.width, canvas.height)) {
            gpu.show(newer.texture, canvas.width, canvas.height);
          }
        } else if (newer) gpu.show(newer.texture, canvas.width, canvas.height);
        transitionFrame += 1;
        if (level >= 1) settle();
        return;
      }
      if (older) {
        gpu.show(older.texture, canvas.width, canvas.height);
        watchForDark(time, older);
      }
    },
    resize(width: number, height: number): void {
      const nextRatio = Math.max(0.5, Math.min(MAX_PIXEL_RATIO, window.devicePixelRatio || 1,
        Math.sqrt(MAX_PIXELS / Math.max(1, width * height))));
      if (width === cssWidth && height === cssHeight && nextRatio === ratio) return;
      cssWidth = width;
      cssHeight = height;
      ratio = nextRatio;
      // The canvas's own pixels: the CSS size times the device's ratio, so a phone is sharp too.
      canvas.width = Math.max(1, Math.round(width * ratio));
      canvas.height = Math.max(1, Math.round(height * ratio));
      for (const layer of [base, incoming]) if (layer) resizeLayer(layer);
    },
    destroy(): void {
      destroyed = true;
      listener = null;
      choice.dispose();
      dropLayer(base);
      dropLayer(incoming);
      base = null;
      incoming = null;
      if (nextFade) gpu.release(nextFade);
      if (transition?.program) gpu.release(transition.program);
      transition = null;
      bank.destroy();
      audio.destroy();
      gpu.destroy();
      // The context itself, at once: browsers allow only a few.
      gl.getExtension("WEBGL_lose_context")?.loseContext();
      canvas.remove();
    }
  };
}
