import loadApePorts from "virtual:avs-apes";
import presetsInfo from "virtual:avs-presets";

import { formatCount } from "../../format";
import { t } from "../../i18n";
import { NothingToPlay, PresetChoice } from "../choice";
import { failedPresets } from "../failed-presets";
import { quality } from "../quality";
import { isHidden } from "../rude-names";
import { fetchJson, FILE_LIMIT_MS } from "../fetching";
import { FRAME_MS, FrameLimit } from "../frame-limit";
import { chunkLoader, packPool, poolGroups, type PackInfo, type PackPreset } from "../milkdrop-packs";
import { readStored, writeStored } from "../storage";
import type { ExternalOptions, ExternalVisualizer, PresetGroup } from "../types";
import { NodeAnalyser } from "./analyser";
import { debug } from "./debug";
import { WORK, workLeft } from "./eel";
import { ALL_POOL, avsPackPresets, avsPool, avsPoolOptions } from "./packs";
import Main from "./webvs/Main";
import { registerVendorPorts } from "./webvs/ape/apeHost";
import { loadExactGrain } from "./webvs/trans/Native";

/**
 * Winamp AVS through webvs (MIT), vendored in ./webvs with its expression
 * compiler replaced (./eel.ts), driven frame by frame from the visualizer
 * engine. Presets come from the build (scripts/avs-presets.mjs): an index of
 * every pack, and chunks of presets fetched when one of them is about to play.
 *
 * "Auto" (choice.ts) changes the preset every 20 seconds through a short fade —
 * AVS's own transitions blended two live presets, which would mean running two
 * renderers at once.
 */

const AUTO_SECONDS = 20;
const FADE_MS = 260;
/**
 * AVS presets were made for windows a few hundred lines tall: blurs, edge
 * filters, scatter and water work pixel by pixel. Rendered at 4K those are a
 * fine dust; at up to 720 lines (scaled smoothly to the screen) they look as
 * meant, and lines and sprites are scaled by `avsScale` in the fork.
 */
const MAX_HEIGHT = 720;
/** In the saving quality: AVS's own window. */
const SAVING_HEIGHT = 480;
const STORAGE_KEY = "media-visualizer-preset:avs";
const POOL_KEY = "media-visualizer-pack:avs";
/** The preset whose code runs for the first time right now. Found when the page opens: it froze the page last time. */
const TRYING_KEY = "media-visualizer-trying:avs";

const sleep = (ms: number): Promise<void> => new Promise((resolve) => window.setTimeout(resolve, ms));

let portsReady: Promise<void> | null = null;
/** The owner's ports of AVS plug-ins (vendor/avs-apes), registered once before any preset loads. */
function vendorPorts(): Promise<void> {
  if (!portsReady) {
    portsReady = loadApePorts
      ? loadApePorts().then((module) => registerVendorPorts(module as Parameters<typeof registerVendorPorts>[0]), () => undefined)
      : Promise.resolve();
  }
  return portsReady;
}

export async function createAvs(analyser: AnalyserNode, options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  if (!presetsInfo) throw new NothingToPlay("This build has no AVS presets");
  const indexUrl = presetsInfo.index;
  const packList: PackInfo[] = presetsInfo.packs.filter((pack) => !isHidden(pack.name)).map((pack) => ({ ...pack, index: indexUrl }));
  const [index] = await Promise.all([fetchJson(indexUrl), vendorPorts()]);
  if (debug.__avsTestRandom || debug.__avsGrainExact) await loadExactGrain();
  const loaded = avsPackPresets(packList, index, indexUrl);
  const byId = new Map<string, PackPreset>();
  for (const presets of loaded.values()) for (const preset of presets) byId.set(preset.id, preset);
  const failed = failedPresets("avs");
  const frozen = readStored(TRYING_KEY);
  if (frozen) failed.add(frozen);
  writeStored(TRYING_KEY, null);
  const labels = {
    builtin: "",
    all: t("Wszystkie paczki"),
    allCategories: t("Wszystkie kategorie"),
    pack: (pack: PackInfo) => pack.name,
    count: formatCount
  };
  const pools = avsPoolOptions(packList, labels);
  const persist = options.persist !== false;
  let pool = "";
  let groups: PresetGroup[] = [];
  let members: string[] = [];
  let memberSet = new Set<string>();
  let failures = -1;
  const setPool = (id: string): void => {
    pool = id;
    groups = poolGroups(pool, [], packList, loaded, labels, failed);
    members = groups.flatMap((group) => group.presets.map((preset) => preset.id));
    memberSet = new Set(members);
    failures = failed.size;
  };
  /** The list without what has failed since it was made. */
  const refresh = (): void => {
    if (failures !== failed.size) setPool(pool);
  };
  // Not remembering (a favourite opened from "Ulubione"): every pack, the saved pack untouched.
  setPool(avsPool(persist ? readStored(POOL_KEY) : null, packList));
  if (!members.length) setPool(ALL_POOL);
  const choosePool = (id: string): void => {
    setPool(id);
    if (persist) writeStored(POOL_KEY, pool);
  };
  // A preset this pack does not have (the panel's search found it in another, or ‹ goes back to it):
  // the pool becomes its pack, remembered as a pack chosen in the list would be.
  const reach = (id: string | undefined): void => {
    const preset = id === undefined ? undefined : byId.get(id);
    if (preset && !memberSet.has(preset.id) && !failed.has(preset.id)) choosePool(avsPool(packPool(preset.pack), packList));
  };
  reach(options.preset);
  const chunk = chunkLoader((url) => fetchJson(url, FILE_LIMIT_MS), 8);
  const data = async (id: string): Promise<object> => {
    const preset = byId.get(id);
    if (!preset) throw new Error(`Unknown AVS preset ${id}`);
    const presets = await chunk(preset.chunk);
    const value = presets[preset.key];
    if (!value || typeof value !== "object") throw new Error(`AVS preset missing from its chunk: ${id}`);
    return value;
  };

  const canvas = document.createElement("canvas");
  canvas.className = "visualizer-panel__canvas visualizer-panel__canvas--webgl";
  canvas.style.transition = `opacity ${FADE_MS}ms ease`;
  let pending: (() => void) | null = null;
  // Left and right for AVS come from taps on the player's node (analyser.ts); let go of them at the end.
  const nodeAnalyser = new NodeAnalyser(analyser);
  let main: Main;
  try {
    main = new Main({
      canvas,
      analyser: nodeAnalyser,
      // The engine owns the animation loop: webvs asks for a frame, the engine's
      // next frame runs it.
      requestAnimationFrame: (callback: () => void) => {
        pending = callback;
        return 1;
      },
      cancelAnimationFrame: () => {
        pending = null;
      }
    });
  } catch (error) {
    nodeAnalyser.disconnect();
    throw error;
  }
  // The comparison and audit pages read the engine's state and step it frame by frame; nothing else sets this.
  if (debug.__avsExpose) {
    debug.__avsMain = main;
    debug.__avsStep = (time: number): boolean => {
      const frame = pending;
      pending = null;
      main.avsFrameTime = time;
      frame?.();
      return Boolean(frame);
    };
  }
  // gettime(-1) / gettime(-2): the track's position and length (Echolot stops on pause by them).
  if (options.playback) main.setPlayback(options.playback);
  if (options.track) main.setTrack(options.track);

  let listener: (() => void) | null = null;
  let destroyed = false;
  const lost = (): boolean => destroyed || Boolean(canvas.getContext("webgl")?.isContextLost());
  const choice = new PresetChoice({
    visualizer: "avs", key: STORAGE_KEY, options, seconds: AUTO_SECONDS, lost, changed: () => listener?.(),
    members() {
      refresh();
      return members;
    },
    has: (id) => memberSet.has(id)
  });

  /**
   * A frame that threw half-way can leave an off-screen target bound; every
   * preset after it drew there and the screen stayed white.
   */
  const resetGl = (): void => {
    const gl = canvas.getContext("webgl");
    if (!gl) return;
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.useProgram(null);
    gl.disable(gl.BLEND);
    gl.viewport(0, 0, gl.drawingBufferWidth, gl.drawingBufferHeight);
  };

  /** Runs a preset's code with a frame's worth of work for its loops; one that uses it all up is no good. */
  const run = (work: () => void): void => {
    workLeft.value = WORK;
    work();
    if (workLeft.value === 0) throw new Error("The preset's loops take too long");
  };
  /** The same for the first time: until it comes back, the browser remembers which preset it is. */
  const tryOut = (id: string, work: () => void): void => {
    writeStored(TRYING_KEY, id);
    try {
      run(work);
    } finally {
      writeStored(TRYING_KEY, null);
    }
  };
  let untried = false;

  /**
   * Puts a preset on screen, on the picture the one before left, as in Winamp (webvs/Main.ts
   * loadPreset). When webvs cannot build it, the one before is gone all the same.
   */
  const apply = (id: string, preset: object): void => {
    try {
      tryOut(id, () => {
        main.stop();
        main.loadPreset(preset, { carryFrame: true });
        main.start();
      });
      untried = true;
      choice.shown(id);
    } catch (error) {
      if (lost()) return;
      console.warn("AVS preset failed to load", id, error);
      main.stop();
      choice.reset();
      choice.fail(id);
    }
  };

  let turn = 0;
  /** The preset's chunk first, then out, the swap and in again: the picture is never dark for longer than the fade. */
  const change = async (id: string): Promise<void> => {
    const mine = ++turn;
    canvas.style.opacity = "1";
    let preset: object;
    try {
      preset = await data(id);
    } catch (error) {
      console.warn("AVS preset unavailable", id, error);
      if (!destroyed) choice.miss(id);
      return;
    }
    // Nobody sees a fade in a hidden tab, and its timer would be throttled there.
    if (mine === turn && choice.current && choice.wants(id) && !document.hidden) {
      canvas.style.opacity = "0";
      await sleep(FADE_MS);
    }
    if (mine !== turn || lost()) return;
    if (choice.wants(id)) apply(id, preset);
    canvas.style.opacity = "1";
  };

  // The first preset is on screen before the visualizer counts as mounted.
  const first = choice.due(performance.now());
  if (first !== null) await change(first);

  let size = "";
  const limit = new FrameLimit();
  return {
    canvas,
    presets: () => choice.list(),
    presetGroups: () => {
      refresh();
      return groups;
    },
    pools: () => pools,
    pool: () => pool,
    choosePool(id: string): void {
      const next = avsPool(id, packList);
      if (next === pool) return;
      choosePool(next);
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
    render(time: number): void | false {
      if (lost()) return;
      const next = choice.due(time);
      if (next !== null) void change(next);
      // Fewer frames when the preset's Framerate Limiter ran in its last one (webvs/trans/Extras.ts).
      if (!limit.passes(time, Math.max(FRAME_MS, Number(main.avsFrameInterval) || 0))) return false;
      const frame = pending;
      pending = null;
      if (!frame) return;
      main.avsFrameTime = time;
      try {
        if (untried) tryOut(choice.current, frame);
        else run(frame);
        untried = false;
      } catch (error) {
        // A component that throws mid-frame ends webvs's loop; the next preset starts it again.
        if (lost()) return;
        console.warn("AVS frame failed", choice.current, error);
        main.stop();
        resetGl();
        choice.fail(choice.current);
      }
    },
    resize(width: number, height: number): void {
      const most = quality() === "low" ? Math.min(1, SAVING_HEIGHT / Math.max(1, height)) : MAX_HEIGHT / Math.max(1, height);
      const ratio = Math.min(1.5, window.devicePixelRatio || 1, most);
      const pixelWidth = Math.max(1, Math.round(width * ratio));
      const pixelHeight = Math.max(1, Math.round(height * ratio));
      const key = `${pixelWidth}x${pixelHeight}`;
      if (key === size) return;
      size = key;
      canvas.width = pixelWidth;
      canvas.height = pixelHeight;
      main.notifyResize();
    },
    destroy(): void {
      destroyed = true;
      listener = null;
      choice.dispose();
      try {
        main.stop();
        main.destroy();
      } catch { /* its context may be gone */ }
      nodeAnalyser.disconnect();
      canvas.remove();
    }
  };
}
