import { t } from "../../i18n";
import { calmMode } from "../calm";
import { PresetChoice } from "../choice";
import type { ExternalOptions, ExternalVisualizer, PresetGroup } from "../types";
import { AudioFeed } from "./audio";
import { PRESETS, soundformsPresetGroups, type PresetDef } from "./catalog";
import { createPlanet, createRings } from "./dots";
import { createLines } from "./lines";
import { createMesh } from "./mesh";
import { createParticles } from "./particles";
import { type Outputs, Pipeline } from "./pipeline";
import type { FrameInfo, Scene } from "./scene";
import { createSphere } from "./sphere";
import { createSpectrum } from "./spectrum";

/**
 * Formy dźwięku (Sound Forms): 3D music visualizations in plain WebGL 2 — spiked spheres, fields
 * and tunnels of lines, the spectrum as sheets and columns, grids of points, swarms, a dotted
 * planet, rings — each a preset of one visualizer (catalog.ts), as Internal's are.
 *
 * One canvas and one WebGL context for all of them. A preset draws into an off-screen picture that
 * the pipeline finishes (glow, lens, mirror, trails) into the preset's own output; the next preset
 * draws a frame unseen, then fades in over the one on screen for 1.2 s. "Auto" (choice.ts) shows a
 * new one every 30 seconds. No `eval`, no styles, nothing fetched: it runs under the page's
 * strictest policy.
 */

const AUTO_SECONDS = 30;
const FADE_MS = 1200;
const STORAGE_KEY = "media-visualizer-preset:soundforms";
/** The picture is the panel × devicePixelRatio, up to 2, and never above ~2.4 Mpx (fill rate). */
const MAX_PIXEL_RATIO = 2;
const MAX_PIXELS = 2048 * 1152;

function createScene(pipeline: Pipeline, preset: PresetDef): Scene {
  switch (preset.scene) {
    case "sphere": return createSphere(pipeline, preset.settings);
    case "lines": return createLines(pipeline, preset.settings);
    case "spectrum": return createSpectrum(pipeline, preset.settings);
    case "mesh": return createMesh(pipeline, preset.settings);
    case "particles": return createParticles(pipeline, preset.settings);
    case "dots": return createPlanet(pipeline, preset.settings);
    case "rings": return createRings(pipeline, preset.settings);
  }
}

/** One preset on screen, or coming. */
interface Layer {
  preset: PresetDef;
  scene: Scene;
  outputs: Outputs;
  /** Seconds it has run, and the time of its last frame (ms, 0 before the first). */
  clock: number;
  previous: number;
  /** When it began to fade in (ms); 0 before. */
  fadeAt: number;
  /** Frames in a row that failed. */
  bad: number;
}

/** Frames in a row the preset on screen may fail before it counts as broken. */
const BAD_FRAMES = 30;

export async function createSoundForms(analyser: AnalyserNode, options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  const canvas = document.createElement("canvas");
  canvas.className = "visualizer-panel__canvas visualizer-panel__canvas--webgl";
  const gl = canvas.getContext("webgl2", {
    alpha: false, antialias: false, depth: false, stencil: false, preserveDrawingBuffer: false
  });
  if (!gl) throw new Error("WebGL 2 is not available");
  const pipeline = new Pipeline(gl);
  const pointRange = gl.getParameter(gl.ALIASED_POINT_SIZE_RANGE) as Float32Array | null;
  const maxPoint = Math.max(1, Math.min(256, pointRange?.[1] ?? 64));
  const feed = new AudioFeed(analyser);

  const all = new Map<string, PresetDef>(PRESETS.map((preset) => [preset.id, preset]));
  const ids = PRESETS.map((preset) => preset.id);
  let listener: (() => void) | null = null;
  let base: Layer | null = null;
  let incoming: Layer | null = null;
  let width = 0;
  let size = "";
  let destroyed = false;
  let audioTime = 0;
  const lost = (): boolean => destroyed || gl.isContextLost();
  const choice = new PresetChoice({
    visualizer: "soundforms", key: STORAGE_KEY, options, seconds: AUTO_SECONDS, members: () => ids, doubtful: true, lost,
    changed: () => listener?.()
  });

  const drop = (layer: Layer): void => {
    try {
      layer.scene.dispose();
    } catch (error) {
      console.warn("Formy dźwięku: disposing failed", layer.preset.id, error);
    }
    pipeline.deleteOutputs(layer.outputs);
  };

  const fail = (id: string, error: unknown): void => {
    console.warn("Formy dźwięku: preset unavailable", id, error);
    choice.fail(id);
  };

  /** The incoming preset takes the screen; the one under it goes. */
  const settle = (): void => {
    if (!incoming) return;
    if (base) drop(base);
    base = incoming;
    incoming = null;
  };

  /** Starts a preset above the one on screen. A change cut short: what already fades in stays, what is still unseen goes. */
  const show = (id: string): void => {
    if (incoming?.fadeAt) settle();
    else if (incoming) drop(incoming);
    incoming = null;
    const preset = all.get(id)!;
    try {
      incoming = { preset, scene: createScene(pipeline, preset), outputs: pipeline.createOutputs(), clock: 0, previous: 0, fadeAt: 0, bad: 0 };
    } catch (error) {
      fail(id, error);
    }
  };

  /** One frame of one preset: the scene, then the finish into its next output. */
  const paint = (layer: Layer, now: number): boolean => {
    // The calm mode here is slow motion: none of these scenes flashes.
    const calm = calmMode();
    const dt = (layer.previous ? Math.min(0.1, Math.max(0, (now - layer.previous) / 1000)) : 1 / 60) * (calm ? 0.5 : 1);
    layer.previous = now;
    layer.clock += dt;
    // A 1920×1080 picture is 1; a phone held upright, whose scenes are seen wider, gets thinner
    // lines than its height alone would give.
    const px = Math.max(0.5, Math.sqrt(pipeline.width * pipeline.height) / 1440);
    const frame: FrameInfo = {
      gl, width: pipeline.width, height: pipeline.height, aspect: pipeline.width / Math.max(1, pipeline.height),
      time: layer.clock, dt, audio: feed, px, maxPoint, calm
    };
    try {
      pipeline.resizeOutputs(layer.outputs);
      pipeline.begin(layer.preset.background, layer.preset.pattern ?? false, px);
      layer.scene.draw(frame);
      const post = layer.preset.post ?? {};
      pipeline.finish(calm ? { ...post, zoomBlur: Math.min(0.05, post.zoomBlur ?? 0) } : post, layer.preset.background, layer.outputs, dt);
      layer.bad = 0;
      return true;
    } catch (error) {
      gl.bindVertexArray(null);
      layer.bad += 1;
      if (layer === incoming || layer.bad === BAD_FRAMES) fail(layer.preset.id, error);
      return false;
    }
  };

  return {
    canvas,
    calmsItself: true,
    presets: () => choice.list(),
    presetGroups: (): readonly PresetGroup[] => soundformsPresetGroups((id) => choice.offers(id), t),
    chosen: () => choice.chosen,
    current: () => choice.current,
    setListener(next: (() => void) | null): void {
      listener = next;
    },
    setAutoFilter: (favourites) => choice.setFavorites(favourites),
    choose: (id) => choice.choose(id),
    next: () => choice.next(),
    lost,
    announce: () => undefined,
    render(time: number): void {
      if (lost() || !width) return;
      // The music is read once a frame, whichever presets are drawing.
      feed.update(audioTime ? Math.min(0.1, Math.max(0, (time - audioTime) / 1000)) : 1 / 60);
      audioTime = time;
      const next = choice.due(time);
      if (incoming && !incoming.fadeAt && !choice.wants(incoming.preset.id)) {
        drop(incoming);
        incoming = null;
      }
      if (next !== null) show(next);
      if (base && base.bad < BAD_FRAMES) paint(base, time);
      const coming = incoming as Layer | null;
      let fade = 0;
      if (coming) {
        const firstFrame = coming.previous === 0;
        if (!paint(coming, time)) {
          drop(coming);
          incoming = null;
        } else if (!base) {
          choice.shown(coming.preset.id);
          settle();
        } else if (!coming.fadeAt && !firstFrame) {
          // Drawn once unseen (shaders compiled, first frame done): now it fades in.
          coming.fadeAt = time;
          choice.shown(coming.preset.id);
        } else if (coming.fadeAt) {
          const progress = (time - coming.fadeAt) / FADE_MS;
          if (progress >= 1) settle();
          else fade = progress * progress * (3 - 2 * progress);
        }
      }
      const above = incoming as Layer | null;
      pipeline.present(base ? (base as Layer).outputs : null, above?.fadeAt ? above.outputs : null, fade);
    },
    resize(nextWidth: number, nextHeight: number): void {
      const ratio = Math.max(0.5, Math.min(
        MAX_PIXEL_RATIO,
        window.devicePixelRatio || 1,
        Math.sqrt(MAX_PIXELS / Math.max(1, nextWidth * nextHeight))
      ));
      const key = `${nextWidth}x${nextHeight}@${ratio.toFixed(3)}`;
      if (key === size || lost()) return;
      size = key;
      width = nextWidth;
      const pixelWidth = Math.max(1, Math.round(nextWidth * ratio));
      const pixelHeight = Math.max(1, Math.round(nextHeight * ratio));
      canvas.width = pixelWidth;
      canvas.height = pixelHeight;
      pipeline.resize(pixelWidth, pixelHeight);
    },
    destroy(): void {
      if (destroyed) return;
      destroyed = true;
      listener = null;
      choice.dispose();
      for (const layer of [base, incoming]) if (layer) drop(layer);
      pipeline.dispose();
      base = null;
      incoming = null;
      feed.dispose();
      // Free the context now rather than whenever the collector comes (browsers allow few).
      gl.getExtension("WEBGL_lose_context")?.loseContext();
      canvas.remove();
    }
  };
}
