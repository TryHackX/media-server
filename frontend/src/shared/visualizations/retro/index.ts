import { t } from "../../i18n";
import { calmMode } from "../calm";
import { NothingToPlay, PresetChoice } from "../choice";
import { Unavailable } from "../fetching";
import { FadingStage, startedLayer, type StartedLayer } from "../stage";
import { trackLine } from "../track";
import type { ExternalOptions, ExternalVisualizer, PresetGroup } from "../types";
import { RetroAudioFeed } from "./audio";
import { retroPresetGroups, retroPresets, type RetroPreset } from "./catalog";
import { PixelPresenter } from "./presenter";
import type { RetroScene, RetroTrack } from "./types";

/**
 * Klasyka retro (Retro classics): the looks of the first music visualizers, recreated — the
 * Atari Video Music of 1977, VSG+, Cthugha98 and Cthugha-4-Winamp, the screens of the music trackers
 * of the Amiga and DOS and, when the owner added the ports to frontend/vendor/cthugha, Cthugha's own
 * programs — each one a preset of one visualizer.
 *
 * Every preset is a scene (types.ts) that draws its original's low-resolution picture; the
 * presenter scales it to the panel with sharp, even pixels. "Auto" (choice.ts) shows a new one
 * every 30 seconds, and the next fades in over the one on screen (stage.ts). A scene's code is a
 * chunk of its own, fetched the first time it is shown.
 */

const AUTO_SECONDS = 30;
/** The fade between two presets. */
const FADE_MS = 1200;
const STORAGE_KEY = "media-visualizer-preset:retro";

/** A scene and the canvas it is shown on. */
interface Playing {
  scene: RetroScene;
  presenter: PixelPresenter;
}

export async function createRetro(analyser: AnalyserNode, options: ExternalOptions = {}): Promise<ExternalVisualizer> {
  const presets = retroPresets();
  if (!presets.length) throw new NothingToPlay("No retro presets");
  const all = new Map<string, RetroPreset>(presets.map((preset) => [preset.id, preset]));
  const ids = presets.map((preset) => preset.id);
  const feed = new RetroAudioFeed(analyser);
  let listener: (() => void) | null = null;
  let width = 0;
  let height = 0;
  let audioTime = 0;
  let destroyed = false;

  const choice = new PresetChoice({
    visualizer: "retro", key: STORAGE_KEY, options, seconds: AUTO_SECONDS, members: () => ids,
    dealt: (id) => !(calmMode() && all.get(id)?.flashing), doubtful: true, changed: () => listener?.()
  });
  const stage = new FadingStage<StartedLayer<Playing>>("retro-stage", FADE_MS, (id, error) => {
    console.warn("Klasyka retro: preset unavailable", id, error);
    if (error instanceof Unavailable) choice.miss(id);
    else choice.fail(id);
  });

  const track = (): RetroTrack => {
    const playback = options.playback?.() ?? null;
    const playing = options.track?.() ?? { title: "", artist: "" };
    return {
      title: trackLine(playing),
      name: playing.title,
      artist: playing.artist,
      position: playback && Number.isFinite(playback.position) ? playback.position : 0,
      duration: playback && Number.isFinite(playback.duration) ? playback.duration : 0
    };
  };

  const show = (id: string): void => {
    const preset = all.get(id)!;
    const presenter = new PixelPresenter();
    presenter.resize(width, height);
    let clock = 0;
    let previous = 0;
    const start = async (): Promise<Playing> => {
      const make = await preset.load().catch((error: unknown) => {
        throw new Unavailable(String(error));
      });
      const scene = await make();
      try {
        scene.resize?.(width, height);
      } catch (error) {
        scene.dispose?.();
        throw error;
      }
      return { scene, presenter };
    };
    stage.enter(startedLayer(id, presenter.canvas, start(), {
      paint({ scene }, time): true | "same" {
        const dt = previous ? Math.min(0.1, Math.max(0, (time - previous) / 1000)) : 1 / 60;
        previous = time;
        clock += dt;
        const image = presenter.frame(scene.width, scene.height);
        scene.render({ audio: feed.analysis, track: track(), time: clock, dt }, image);
        return presenter.present(scene) || "same";
      },
      close({ scene }): void {
        presenter.dispose();
        scene.dispose?.();
      }
    }));
  };

  return {
    canvas: stage.element,
    calmsItself: true,
    presets: () => choice.list(),
    presetGroups: (): readonly PresetGroup[] => retroPresetGroups(presets, (id) => choice.offers(id), t),
    chosen: () => choice.chosen,
    current: () => choice.current,
    setListener(next: (() => void) | null): void {
      listener = next;
    },
    setAutoFilter: (favourites) => choice.setFavorites(favourites),
    choose: (id) => choice.choose(id),
    next: () => choice.next(),
    announce: () => undefined,
    render(time: number): void {
      if (destroyed || !width) return;
      // The music is read once a frame, whichever presets are drawing.
      feed.update(audioTime ? Math.min(0.1, Math.max(0, (time - audioTime) / 1000)) : 1 / 60);
      audioTime = time;
      stage.play(choice, time, show);
    },
    resize(nextWidth: number, nextHeight: number): void {
      const moved = nextWidth !== width || nextHeight !== height;
      width = nextWidth;
      height = nextHeight;
      // The same size in CSS pixels, and devicePixelRatio may still have changed (zoom).
      for (const { made } of stage.layers) {
        if (moved) made?.scene.resize?.(width, height);
        made?.presenter.resize(width, height);
      }
    },
    destroy(): void {
      if (destroyed) return;
      destroyed = true;
      listener = null;
      choice.dispose();
      stage.clear();
      feed.dispose();
      stage.element.remove();
    }
  };
}
