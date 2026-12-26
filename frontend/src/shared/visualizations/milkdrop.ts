import { formatCount } from "../format";
import { t } from "../i18n";
import { showToast } from "../toast";
import { AUTO, NothingToPlay, PresetChoice } from "./choice";
import { failedPresets, type FailedPresets } from "./failed-presets";
import { fetchJson, FILE_LIMIT_MS } from "./fetching";
import type { DoublePreset, PackInfo, PackPreset } from "./milkdrop-packs";
import { readStored, writeStored } from "./storage";
import type {
  CatalogFetch, ExternalOptions, ExternalVisualizer, PresetGroup, PresetPool, VisualizerPlugin
} from "./types";

/**
 * MilkDrop — Ryan Geiss's Winamp visualizer — through butterchurn, its WebGL 2
 * reimplementation (MIT), with the community preset packs it ships.
 *
 * Presets are compiled to WebAssembly (`onlyUseWASM`). butterchurn's other path
 * builds every preset equation with `new Function`, which this site's
 * `script-src 'self'` rightly refuses; WebAssembly needs only
 * `'wasm-unsafe-eval'`, which lets a page compile wasm and nothing else.
 *
 * Everything here is fetched on first use: the engine and ~3.4 MB of presets
 * (butterchurn-presets' base, extra, md1 and image packs) stay out of every
 * page that never opens it, and the service worker caches them only once they
 * have been asked for.
 *
 * The textures presets name are handed over as each preset loads
 * (milkdrop-textures.ts): the build's own (vendor/milkdrop-textures), else
 * the few butterchurn-presets carries, else butterchurn's clouds2 as before.
 *
 * "Auto" is what Winamp did: a preset plays for a while, then blends into the
 * next one (choice.ts deals them).
 *
 * A build may also carry packs of its own (projectM's, converted from
 * vendor/milkdrop-presets — see milkdrop-packs.ts). They sit beside
 * butterchurn's presets, never in place of them: the panel then offers a pack
 * choice, butterchurn's presets stay the default, and a pack's list and its
 * presets are fetched only once somebody picks it.
 */

type PresetMap = Record<string, object>;

/** Seconds a preset plays in auto mode, and seconds two presets blend. */
const AUTO_SECONDS = 24;
const BLEND_SECONDS = 2.7;
/**
 * A sharper picture costs fill rate and memory: butterchurn keeps half a dozen
 * full-size textures, so the internal picture is capped at 1440p — the device's
 * pixel ratio up to 2 below that.
 */
const MAX_PIXEL_RATIO = 2;
const MAX_PIXELS = 2560 * 1440;
/** How long a picture may stay black while music plays before auto mode moves on. */
const DARK_SECONDS = 5;

let presetsPromise: Promise<PresetMap> | null = null;

/** The preset packs are UMD bundles of an ES module; the map sits under one or two `default`s. */
function unwrap(module: unknown): PresetMap {
  let value: unknown = module;
  for (let depth = 0; depth < 3 && value && typeof value === "object" && "default" in value; depth += 1) {
    value = (value as { default: unknown }).default;
  }
  return (value && typeof value === "object" ? value : {}) as PresetMap;
}

function loadPresets(): Promise<PresetMap> {
  // The image pack first: 29 of its names are in the others too, whose version is kept.
  presetsPromise ??= Promise.all([
    import("butterchurn-presets/dist/image.min.js"),
    import("butterchurn-presets/dist/base.min.js"),
    import("butterchurn-presets/dist/extra.min.js"),
    import("butterchurn-presets/dist/md1.min.js")
  ])
    .then((packs) => Object.assign({}, ...packs.map(unwrap)) as PresetMap)
    .catch((error: unknown) => {
      presetsPromise = null;
      throw error;
    });
  return presetsPromise;
}

/** butterchurn's presets of a pool, in the list's order. */
export function builtinPresets(names: readonly string[], pool: (name: string) => boolean): string[] {
  return names.filter(pool).sort((left, right) => left.localeCompare(right));
}

/** Where a visualizer's list and presets come from: butterchurn's alone, or with the build's packs. */
interface PresetSource {
  pools(): readonly PresetPool[];
  pool(): string;
  /** Another pool; resolves once its list is there, and the one before stays in use until then. */
  setPool(id: string): Promise<void>;
  /** The pool's presets in list order. */
  members(): readonly string[];
  groups(): readonly PresetGroup[] | null;
  has(id: string): boolean;
  /** The pool a preset is at home in, or null for one nobody has. */
  home(id: string): string | null;
  /** Changes with the list. */
  revision(): number;
  data(id: string): Promise<object>;
}

/** butterchurn's presets alone — the visualizer as it always was. */
function builtinSource(names: readonly string[], all: PresetMap): PresetSource {
  const known = new Set(names);
  return {
    pools: () => [],
    pool: () => "",
    setPool: () => Promise.resolve(),
    members: () => names,
    groups: () => null,
    has: (id) => known.has(id),
    home: () => null,
    revision: () => 0,
    data: (id) => Promise.resolve(all[id]!)
  };
}

/** What the interface calls the packs it knows; any other pack keeps its folder's name. */
export function packLabel(pack: Pick<PackInfo, "id" | "name">, t: (text: string) => string): string {
  if (pack.id.includes("milkdrop-original")) return t("Oryginalny MilkDrop 2 (klasyka)");
  if (pack.id.includes("cream-of-the-crop")) return t("projectM — Cream of the Crop");
  if (pack.id.includes("projectm-classic")) return t("projectM — klasyczne presety");
  if (pack.id === "en-d" || pack.id.endsWith("-en-d")) return "projectM — En D";
  if (pack.id.includes("beatdrop")) return "BeatDrop";
  if (pack.id.includes("milkdrop3")) return "MilkDrop 3";
  return pack.name;
}

/**
 * butterchurn's presets and the build's packs, one pool at a time. The pool
 * chosen last is remembered; butterchurn's presets are the pool until then.
 * A pack's index is fetched when a pool needs it, and its presets a chunk at
 * a time when one of them is about to play. `wanted`: a preset to start on,
 * which the pool has to have (the panel's search found it in another pack).
 */
async function packSource(
  packList: readonly PackInfo[],
  names: readonly string[],
  all: PresetMap,
  failed: FailedPresets,
  poolKey: string,
  persist = true,
  wanted?: string
): Promise<PresetSource> {
  const packs = await import("./milkdrop-packs");
  const labels = {
    builtin: t("Wbudowane (butterchurn)"),
    all: t("Wszystkie paczki"),
    allCategories: t("Wszystkie kategorie"),
    pack: (pack: PackInfo) => packLabel(pack, t),
    count: formatCount
  };
  const pools = packs.poolOptions(packList, names.length, labels);
  const loaded = new Map<string, PackPreset[]>();
  const byId = new Map<string, PackPreset>();
  const fetching = new Map<string, Promise<void>>();
  const chunk = packs.chunkLoader((url) => fetchJson(url, FILE_LIMIT_MS));
  const loadPack = (id: string): Promise<void> => {
    let pending = fetching.get(id);
    const pack = packList.find((candidate) => candidate.id === id);
    if (!pending && pack) {
      pending = fetchJson(pack.index).then((index) => {
        const presets = packs.packPresets(pack, index);
        loaded.set(id, presets);
        for (const preset of presets) byId.set(preset.id, preset);
      });
      // A failed fetch is tried again the next time the pool is chosen.
      pending.catch(() => fetching.delete(id));
      fetching.set(id, pending);
    }
    return pending ?? Promise.resolve();
  };
  /** The pool chosen, and the one the list is from: they differ while the pack's index is on its way. */
  let current = packs.BUILTIN_POOL;
  let listed = packs.BUILTIN_POOL;
  let groups: PresetGroup[] = [];
  let members: string[] = [];
  let memberSet = new Set<string>();
  let failures = -1;
  let revision = 0;
  const rebuild = (): void => {
    groups = packs.poolGroups(listed, names, packList, loaded, labels, failed);
    members = groups.flatMap((group) => group.presets.map((preset) => preset.id));
    memberSet = new Set(members);
    failures = failed.size;
    revision += 1;
  };
  const refresh = (): void => {
    if (failures !== failed.size) rebuild();
  };
  const setPool = async (requested: string): Promise<void> => {
    const id = packs.parsePool(requested, packList) ? requested : packs.BUILTIN_POOL;
    current = id;
    if (persist) writeStored(poolKey, id);
    const needed = packs.poolPacks(id, packList);
    const missing = (await Promise.allSettled(needed.map(loadPack))).filter((result) => result.status === "rejected");
    if (current !== id) return;
    if (missing.length) {
      console.warn("MilkDrop packs unavailable", missing.map((result) => result.reason as unknown));
      showToast(t("Nie udało się pobrać części presetów. Spróbuj ponownie."), "error");
    }
    // Without its only pack the list stays as it was; the choice is remembered for the next visit.
    if (missing.length && missing.length === needed.length && id !== packs.ALL_POOL) current = listed;
    else listed = id;
    rebuild();
  };
  // Not remembering (a favourite from any pack): every pack at once, the saved pool untouched.
  await setPool(persist ? readStored(poolKey) ?? packs.BUILTIN_POOL : packs.ALL_POOL);
  const home = (id: string): string | null => packs.presetPool(id, names, packList);
  // A preset to start on that this pool does not have: the pool becomes its pack (or
  // butterchurn's presets), remembered as a pool chosen in the list would be.
  if (wanted !== undefined && !memberSet.has(wanted) && !failed.has(wanted)) {
    const other = home(wanted);
    if (other && other !== current) await setPool(other);
  }
  return {
    pools: () => pools,
    pool: () => current,
    setPool,
    members() {
      refresh();
      return members;
    },
    groups() {
      refresh();
      return groups;
    },
    has(id) {
      refresh();
      return memberSet.has(id);
    },
    home,
    revision() {
      refresh();
      return revision;
    },
    async data(id) {
      const preset = byId.get(id);
      if (!preset) {
        if (Object.hasOwn(all, id)) return all[id]!;
        throw new Error(`Unknown MilkDrop preset ${id}`);
      }
      const presets = await chunk(preset.chunk);
      if (!(preset.key in presets)) throw new Error(`MilkDrop preset missing from its chunk: ${id}`);
      return packs.hydratePreset(presets[preset.key]);
    }
  };
}

type BuildInfo = Exclude<(typeof import("virtual:milkdrop-presets"))["default"], null>;

/** What the build added — packs, textures — or null: without either, MilkDrop is exactly what it was. */
async function buildInfo(): Promise<BuildInfo | null> {
  try {
    const { default: info } = await import("virtual:milkdrop-presets");
    return info ?? null;
  } catch {
    return null;
  }
}

/** Which of butterchurn's presets a visualizer plays, where it keeps its choice, and whether the build's packs belong to it. */
interface MilkdropKind {
  id: string;
  pool: (name: string) => boolean;
  storageKey: string;
  withPacks: boolean;
}

function milkdrop(kind: MilkdropKind) {
  return async (analyser: AnalyserNode, options: ExternalOptions = {}): Promise<ExternalVisualizer> => {
    /** What has been taken so far, to be let go of at the end or when the start fails half-way. */
    const taken: (() => void)[] = [];
    const release = (): void => {
      for (const letGo of taken.splice(0).reverse()) {
        try {
          letGo();
        } catch { /* already gone with the graphics card or the sound */ }
      }
    };
    try {
      return await openMilkdrop(kind, analyser, options, taken, release);
    } catch (error) {
      release();
      throw error;
    }
  };
}

async function openMilkdrop(
  { id: visualizerId, pool, storageKey, withPacks }: MilkdropKind,
  analyser: AnalyserNode,
  options: ExternalOptions,
  taken: (() => void)[],
  release: () => void
): Promise<ExternalVisualizer> {
  const [{ default: butterchurn }, all, info, { textureBinder }, { atRate, rateFactor, stereoTap }] = await Promise.all([
    import("butterchurn"),
    loadPresets(),
    buildInfo(),
    import("./milkdrop-textures"),
    import("./audio-rate")
  ]);
  const packList = withPacks && info?.packs.length ? info.packs : null;
  const failed = failedPresets(visualizerId);
  const names = builtinPresets(Object.keys(all), pool);
  let source = builtinSource(names, all);
  if (packList) {
    try {
      source = await packSource(packList, names, all, failed, storageKey.replace("-preset:", "-pack:"), options.persist !== false, options.preset);
    } catch (error) {
      console.warn("MilkDrop packs unavailable", error);
    }
  }
  let destroyed = false;
  let listener: (() => void) | null = null;
  taken.push(() => {
    destroyed = true;
    listener = null;
  });
  const canvas = document.createElement("canvas");
  canvas.className = "visualizer-panel__canvas visualizer-panel__canvas--webgl";
  // Above 48 kHz butterchurn is handed samples read down to 48 kHz, and told that rate
  // (its bass, mid and treble bands are set from it); at 44.1/48 it reads its own.
  const factor = rateFactor(analyser.context.sampleRate);
  const tap = factor > 1 ? stereoTap(analyser, BUTTERCHURN_SAMPLES, factor) : null;
  if (tap) taken.push(() => tap.disconnect());
  const audioLevels = tap
    ? (): { timeByteArray: Uint8Array; timeByteArrayL: Uint8Array; timeByteArrayR: Uint8Array } => {
        const { mono, left, right } = tap.read();
        return { timeByteArray: mono, timeByteArrayL: left, timeByteArrayR: right };
      }
    : null;
  const visualizer = butterchurn.createVisualizer(tap ? atRate(analyser.context, factor) : analyser.context, canvas, {
    width: 960,
    height: 540,
    pixelRatio: 1,
    onlyUseWASM: true
  });
  const gl = visualizer.gl;
  const lost = (): boolean => destroyed || (gl?.isContextLost?.() ?? false);
  taken.push(() => {
    canvas.remove();
    if (!gl?.isContextLost?.()) visualizer.loseGLContext?.();
  });
  if (!tap) {
    visualizer.connectAudio(analyser);
    taken.push(() => visualizer.disconnectAudio(analyser));
  }
  const choice = new PresetChoice({
    visualizer: visualizerId, key: storageKey, options, seconds: AUTO_SECONDS, lost,
    members: () => source.members(), has: (name) => source.has(name), changed: () => listener?.()
  });
  taken.push(() => choice.dispose());
  // The patched engine (scripts/butterchurn-patches.mjs) asks for these: float samples for
  // BeatDrop's get_fft()/get_wave() textures, once a preset reads them, and the pointer.
  const engine = (visualizer as { renderer?: EngineInputs }).renderer ?? null;
  const shaderAudio = shaderAudioSource(analyser, factor);
  const pointer = pointerInput(canvas);
  taken.push(() => shaderAudio.disconnect(), () => pointer.detach());
  if (engine) {
    engine.mdShaderAudio = shaderAudio.read;
    engine.mdPointer = pointer.state;
    // A preset loaded with a blend is applied after eight more frames of the old one, as MilkDrop
    // 2 and 3 load it (LoadPresetTick); loadPreset resolves then.
    engine.mdStageLoads = true;
    // MilkDrop's `progress`: through the preset's auto turn, 0 → 1; a preset picked by hand
    // is MilkDrop's locked preset, whose progress stays 0.
    engine.mdProgress = () => choice.progress();
  }
  // A pack's shader that this GPU will not compile draws nothing, and
  // butterchurn never asks: the context it draws with tells us instead, and a
  // pack preset whose shader failed is dropped like one that throws.
  // butterchurn's own presets are left to the checks they always had.
  let shaderFailed = false;
  if (gl && typeof gl.compileShader === "function") {
    const compile = gl.compileShader.bind(gl);
    gl.compileShader = (shader: WebGLShader): void => {
      compile(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) shaderFailed = true;
    };
  }
  // Each preset is given the textures it names before it loads (a random
  // slot drawn anew each time); one that is slow to arrive shows up the
  // frame it is there.
  const textures = textureBinder(visualizer, info?.textures ?? null, () => import("butterchurn-presets/dist/imageData.min.js"));

  /** Puts a preset on screen, blended over the one there; throws when it will not play. */
  const apply = async (name: string, preset: object, blend: number): Promise<void> => {
    const double = (preset as Partial<DoublePreset>).double;
    const halves = double
      ? [await textures.prepare(double.first), (await textures.prepare(double.second)) as { md?: object }] as const
      : null;
    const ready = halves ? halves[0] : await textures.prepare(preset);
    // Leaving a double preset blends it out as MilkDrop 3 does: its first half goes into the
    // second, then the next preset comes in as usual.
    const releasing = blend > 0 ? engine?.mdReleaseDouble?.(blend) ?? 0 : 0;
    if (releasing > 0) await sleep(releasing);
    if (destroyed) return;
    const load = async (value: object): Promise<void> => {
      shaderFailed = false;
      await visualizer.loadPreset(value, blend);
      if (shaderFailed && !Object.hasOwn(all, name)) throw new Error(`MilkDrop shader did not compile: ${name}`);
    };
    await load(ready);
    if (destroyed) return;
    choice.shown(name);
    if (!halves || !double) return;
    // MilkDrop 3's double preset: the first half, then the second blended over it — a
    // transition the patched engine moves to the file's progress, in its pattern, and holds.
    // The file is staged as one (the first half's load waits its eight frames); the second
    // half is part of what was read, so it goes in at once.
    if (blend > 0) await sleep(blend);
    if (destroyed) return;
    await load({ ...halves[1], md: { ...halves[1].md, blend: double.blend }, mdLoadAtOnce: true });
  };

  /** One preset at a time goes into the engine; those nobody waits for any more are passed over. */
  let turn: Promise<void> = Promise.resolve();
  const load = (name: string): void => {
    turn = turn.then(async () => {
      if (destroyed || !choice.wants(name)) return;
      let preset: object;
      try {
        preset = await source.data(name);
      } catch (error) {
        console.warn("MilkDrop preset unavailable", name, error);
        if (!destroyed) choice.miss(name);
        return;
      }
      if (destroyed || !choice.wants(name)) return;
      try {
        await apply(name, preset, choice.current ? BLEND_SECONDS : 0);
      } catch (error) {
        console.warn("MilkDrop preset failed", name, error);
        choice.fail(name);
      }
    });
  };

  // The first preset is compiled before the visualizer counts as mounted. A
  // page whose policy refuses WebAssembly fails here — and the panel says so —
  // instead of mounting a canvas that stays black. That test is made with one
  // of butterchurn's presets: a pack's preset that will not load says nothing
  // about the page, so it is dropped and one of butterchurn's tried instead.
  const first = choice.due(performance.now());
  if (first !== null) {
    const preset = await source.data(first).catch((error: unknown) => {
      console.warn("MilkDrop preset unavailable", first, error);
      choice.miss(first);
      return null;
    });
    if (preset) {
      await apply(first, preset, 0).catch((error: unknown) => {
        if (Object.hasOwn(all, first)) throw error;
        console.warn("MilkDrop preset failed", first, error);
        choice.fail(first);
      });
    }
  }
  if (!choice.current) {
    const working = names.filter((name) => !failed.has(name));
    const name = working[Math.floor(Math.random() * working.length)];
    if (name === undefined) throw new NothingToPlay("No MilkDrop preset left");
    await apply(name, all[name]!, 0);
  }

  // Black while the music plays: auto mode moves on rather than waiting out
  // the preset's turn. Silence is left alone — fading out with it is what many
  // presets are meant to do.
  const probe = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  let samples = new Uint8Array(new ArrayBuffer(analyser.fftSize));
  let probedAt = 0;
  let darkSince = 0;
  const watchForDark = (time: number): void => {
    if (!probe || !choice.auto || time - probedAt < 1000) return;
    probedAt = time;
    probe.canvas.width = 16;
    probe.canvas.height = 9;
    probe.drawImage(canvas, 0, 0, 16, 9);
    const pixels = probe.getImageData(0, 0, 16, 9).data;
    let brightest = 0;
    for (let index = 0; index < pixels.length; index += 4) {
      brightest = Math.max(brightest, pixels[index]!, pixels[index + 1]!, pixels[index + 2]!);
    }
    if (samples.length !== analyser.fftSize) samples = new Uint8Array(new ArrayBuffer(analyser.fftSize));
    analyser.getByteTimeDomainData(samples);
    let loudest = 0;
    for (const sample of samples) loudest = Math.max(loudest, Math.abs(sample - 128));
    if (brightest < 24 && loudest > 6) {
      darkSince ||= time;
      if (time - darkSince > DARK_SECONDS * 1000) {
        darkSince = 0;
        choice.hurry();
      }
    } else {
      darkSince = 0;
    }
  };

  /** A preset chosen in another pack, until that pack's list is there. */
  let wish: string | null = null;
  let size = "";
  return {
    canvas,
    presets: () => choice.list(),
    presetGroups: () => source.groups(),
    presetsRevision: () => source.revision(),
    pools: () => source.pools(),
    pool: () => source.pool(),
    choosePool(id: string): void {
      if (id === source.pool()) return;
      wish = null;
      void source.setPool(id).then(() => {
        if (!destroyed) choice.relist();
      });
    },
    chosen: () => wish ?? choice.chosen,
    current: () => choice.current,
    setListener(next: (() => void) | null): void {
      listener = next;
    },
    setAutoFilter: (ids) => choice.setFavorites(ids),
    choose(id: string): void {
      const home = id === AUTO || choice.offers(id) || failed.has(id) ? null : source.home(id);
      wish = home === null ? null : id;
      if (home === null) {
        choice.choose(id);
        return;
      }
      void source.setPool(home).then(() => {
        if (destroyed || wish !== id) return;
        wish = null;
        if (choice.offers(id)) choice.choose(id);
        listener?.();
      });
    },
    next: () => choice.next(),
    lost,
    announce(text: string): void {
      try {
        visualizer.launchSongTitleAnim?.(text);
      } catch { /* napis to ozdoba */ }
    },
    render(time: number): void {
      if (lost()) return;
      const next = choice.due(time);
      if (next !== null) load(next);
      try {
        visualizer.render(audioLevels ? { audioLevels: audioLevels() } : undefined);
      } catch (error) {
        if (choice.current) console.warn("MilkDrop frame failed", choice.current, error);
        choice.fail(choice.current);
        return;
      }
      pointer.frame();
      watchForDark(time);
    },
    resize(width: number, height: number): void {
      const ratio = Math.min(
        MAX_PIXEL_RATIO,
        window.devicePixelRatio || 1,
        Math.sqrt(MAX_PIXELS / Math.max(1, width * height))
      );
      const key = `${width}x${height}@${ratio.toFixed(3)}`;
      if (key === size) return;
      size = key;
      // butterchurn 3 draws into a canvas of its own and copies the frame
      // here, so this canvas's buffer is ours to size; left alone it stays
      // 300 × 150 and the picture is stretched from that.
      const pixelWidth = Math.max(1, Math.round(width * ratio));
      const pixelHeight = Math.max(1, Math.round(height * ratio));
      canvas.width = pixelWidth;
      canvas.height = pixelHeight;
      // Its own canvas takes the size given here as it is; pixelRatio only
      // scales the textures inside, and the frame is copied over 1 : 1. So it
      // is given this canvas's pixels and a ratio of 1. Given the panel's CSS
      // size and the ratio, a phone (ratio 2) saw a quarter of the picture in
      // the top left corner, and a 4K screen (ratio below 1) the top left of
      // a picture too big for the canvas. The textures come out the same size.
      visualizer.setRendererSize(pixelWidth, pixelHeight, { pixelRatio: 1 });
    },
    destroy: release
  };
}

/** What the patched butterchurn's renderer reads from the page, and offers it (scripts/butterchurn-patches.mjs). */
interface EngineInputs {
  mdShaderAudio?: () => { left: Float32Array; right: Float32Array } | null;
  mdPointer?: PointerState;
  mdProgress?: () => number;
  /** A double preset showing: its first half starts blending into the second; seconds until it is gone, else 0. */
  mdReleaseDouble?: (seconds: number) => number;
  /** Blended loads are staged over eight frames, as MilkDrop's LoadPresetTick does. */
  mdStageLoads?: boolean;
}

const sleep = (seconds: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, seconds * 1000));

/** BeatDrop's mouse: 0–1 from the bottom left, -1 outside; held, clicked (2 frames), and where the last press was (y from the top). */
interface PointerState {
  x: number;
  y: number;
  down: boolean;
  clicked: boolean;
  lastX: number;
  lastY: number;
}

/** Samples a channel BeatDrop's shader FFT is made from (MY_FFT_SHADER_WINDOW). */
const SHADER_FFT_WINDOW = 2048;

/**
 * Left and right as floats, SHADER_FFT_WINDOW of them at the visualizers' rate, newest last —
 * from analysers made the first time a preset's shader reads the FFT or the waveform, as
 * BeatDrop reads its audio for them (butterchurn's own are 1024 samples of 8 bits).
 */
function shaderAudioSource(source: AnalyserNode, factor: number): {
  read: () => { left: Float32Array; right: Float32Array } | null;
  disconnect: () => void;
} {
  let nodes: { splitter: ChannelSplitterNode; left: AnalyserNode; right: AnalyserNode; raw: [Float32Array<ArrayBuffer>, Float32Array<ArrayBuffer>] } | null = null;
  const out = { left: new Float32Array(SHADER_FFT_WINDOW), right: new Float32Array(SHADER_FFT_WINDOW) };
  return {
    read() {
      try {
        if (!nodes) {
          const context = source.context;
          const span = Math.min(32768, SHADER_FFT_WINDOW * factor);
          const splitter = context.createChannelSplitter(2);
          const channel = (): AnalyserNode => {
            const node = context.createAnalyser();
            node.fftSize = span;
            node.smoothingTimeConstant = 0;
            return node;
          };
          nodes = { splitter, left: channel(), right: channel(), raw: [new Float32Array(span), new Float32Array(span)] };
          source.connect(splitter);
          splitter.connect(nodes.left, 0);
          splitter.connect(nodes.right, 1);
        }
        nodes.left.getFloatTimeDomainData(nodes.raw[0]);
        nodes.right.getFloatTimeDomainData(nodes.raw[1]);
        // Read down to the visualizers' rate: every factor-th sample, the newest at the end.
        const step = nodes.raw[0].length / SHADER_FFT_WINDOW;
        for (let index = 0; index < SHADER_FFT_WINDOW; index += 1) {
          const at = Math.min(nodes.raw[0].length - 1, Math.round((index + 1) * step) - 1);
          out.left[index] = nodes.raw[0][at]!;
          out.right[index] = nodes.raw[1][at]!;
        }
        return out;
      } catch {
        return null;
      }
    },
    disconnect() {
      if (!nodes) return;
      try {
        source.disconnect(nodes.splitter);
        nodes.splitter.disconnect();
      } catch { /* już odłączony */ }
      nodes = null;
    }
  };
}

/** The pointer over the picture, as BeatDrop gives its mouse to presets that read it. */
function pointerInput(canvas: HTMLCanvasElement): { state: PointerState; frame: () => void; detach: () => void } {
  const state: PointerState = { x: -1, y: -1, down: false, clicked: false, lastX: 0, lastY: 0 };
  let clickedFrames = 0;
  const place = (event: PointerEvent): void => {
    const box = canvas.getBoundingClientRect();
    if (box.width <= 0 || box.height <= 0) return;
    state.x = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width));
    state.y = Math.min(1, Math.max(0, 1 - (event.clientY - box.top) / box.height));
  };
  const move = (event: PointerEvent): void => place(event);
  const leave = (): void => {
    state.x = -1;
    state.y = -1;
  };
  const press = (event: PointerEvent): void => {
    place(event);
    state.down = true;
    clickedFrames = 2;
    state.clicked = true;
    state.lastX = state.x;
    state.lastY = 1 - state.y;
  };
  const release = (): void => {
    state.down = false;
  };
  canvas.addEventListener("pointermove", move);
  canvas.addEventListener("pointerleave", leave);
  canvas.addEventListener("pointerdown", press);
  window.addEventListener("pointerup", release);
  return {
    state,
    frame() {
      if (clickedFrames > 0) clickedFrames -= 1;
      state.clicked = clickedFrames > 0;
    },
    detach() {
      canvas.removeEventListener("pointermove", move);
      canvas.removeEventListener("pointerleave", leave);
      canvas.removeEventListener("pointerdown", press);
      window.removeEventListener("pointerup", release);
    }
  };
}

/**
 * The samples butterchurn takes a frame, per channel: 23 ms at 44.1 kHz, but 5 ms at 192 kHz,
 * where every wave came out a nearly flat line and the bass band was two bins. Above 48 kHz it
 * is handed them read down to 48 kHz instead (audio-rate.ts, stereoTap).
 */
const BUTTERCHURN_SAMPLES = 1024;

/** Presets Ryan Geiss made, alone or leading — his own warps, reaction-diffusion and cauldrons. */
const isGeiss = (name: string): boolean => /^geiss\b/i.test(name);

/**
 * Every preset the visualizer can play, for the panel's search across visualizers, named as its list
 * names them where it lists every pack ("Wszystkie paczki"): butterchurn's under their own names —
 * read from butterchurn-presets' list of names, not its 3.4 MB of presets — and each pack's from its
 * index, under "pack · category · group"; a pack whose index cannot be had lists nothing.
 */
function milkdropCatalog({ pool, withPacks }: MilkdropKind) {
  return async (read: CatalogFetch): Promise<PresetGroup[]> => {
    const [meta, info, packs] = await Promise.all([
      import("butterchurn-presets/dist/presetPackMeta.min.js"),
      withPacks ? buildInfo() : Promise.resolve(null),
      import("./milkdrop-packs")
    ]);
    const names = builtinPresets(packs.builtinPresetNames(meta), pool);
    const packList = info?.packs ?? [];
    const loaded = new Map<string, PackPreset[]>();
    await Promise.all(packList.map(async (pack) => {
      try {
        loaded.set(pack.id, packs.packPresets(pack, await read(pack.index)));
      } catch (error) {
        console.warn("MilkDrop pack index unavailable", pack.id, error);
      }
    }));
    const labels = { builtin: t("Wbudowane (butterchurn)"), pack: (pack: PackInfo) => packLabel(pack, t) };
    return packs.poolGroups(packs.ALL_POOL, names, packList, loaded, labels);
  };
}

// butterchurn's presets, and the build's own packs beside them when it has any.
const MILKDROP: MilkdropKind = { id: "milkdrop", pool: () => true, storageKey: "media-visualizer-preset:milkdrop", withPacks: true };
const GEISS: MilkdropKind = { id: "geiss", pool: isGeiss, storageKey: "media-visualizer-preset:geiss", withPacks: false };

export const milkdropVisualizers: VisualizerPlugin[] = [
  { id: MILKDROP.id, label: "MilkDrop", external: milkdrop(MILKDROP), catalog: milkdropCatalog(MILKDROP), render: () => undefined },
  { id: GEISS.id, label: "Geiss (MilkDrop)", external: milkdrop(GEISS), catalog: milkdropCatalog(GEISS), render: () => undefined }
];
