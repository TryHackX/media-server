import { quality } from "./quality";

/** A 1440p screen's: a larger one gets the picture enlarged. */
const MOST_PIXELS = 2560 * 1440;
/** In the saving quality: 720p, and a pixel for each CSS pixel at most. */
const SAVING_PIXELS = 1280 * 720;

/** Pixels of a picture for each CSS pixel of its place: as dense as the screen, up to two, and `most` in all. */
export function pixelRatio(width: number, height: number, most = MOST_PIXELS): number {
  const area = Math.max(1, width * height);
  if (quality() === "low") return Math.min(1, Math.sqrt(Math.min(most, SAVING_PIXELS) / area));
  return Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(most / area));
}

/** Seconds after a change before the size may go down, and before it may go up again. */
const SETTLE = 0.6;
const PROBE = 2.5;
const LONGEST_PROBE = 60;
/** A frame this long (ms), alone: the tab was hidden or something else held the page up. */
const PAUSE_MS = 200;
/** How many steps down may bring nothing before they are taken back. */
const TRIES = 3;

/** A mean of the newest values that is right from the first one on. */
class Mean {
  private sum = 0;
  private weight = 0;
  public constructor(private readonly share: number) {}
  public add(value: number): void {
    this.sum += (value - this.sum) * this.share;
    this.weight += (1 - this.weight) * this.share;
  }
  /** 0 before the first value. */
  public get value(): number {
    return this.weight ? this.sum / this.weight : 0;
  }
  public clear(): void {
    this.sum = this.weight = 0;
  }
}

/**
 * Adaptive resolution: the share of its full size a picture is drawn at, lowered when frames run
 * long and raised again, carefully, when there is room. One for each preset: what one costs says
 * nothing of the next.
 *
 * It goes by the GPU time of a frame where the browser gives it (EXT_disjoint_timer_query_webgl2),
 * which says what the picture costs whatever the display's rate is. Elsewhere it goes by the time
 * between frames, and that has two traps: a display or a power-saving mode that gives 30 frames a
 * second whatever is drawn, and a processor that cannot keep up. So steps down that did not make
 * frames shorter are taken back, and their pace is what this machine gives from then on. A step up
 * that turns out too dear is taken back, and nothing larger is tried again for a while, longer each time.
 */
export class AdaptiveScale {
  private readonly frame = new Mean(0.08);
  private readonly gpu = new Mean(0.15);
  private sinceChange = 0;
  private lastGood: number;
  /** The largest size known to fit, once a larger one did not, and how long to wait before trying one again. */
  private fits = Infinity;
  private probeAfter = PROBE;
  private paused = false;
  /** The frame time (ms) that is not the picture's doing. */
  private pace = 0;
  /** Before the present run of steps down. */
  private before: { scale: number; frameMs: number; steps: number } | null = null;

  /**
   * `budget`: 16.7 ms for 60 frames a second, 33.3 for 30 (phones). `steps`: the only sizes there
   * are, smallest first, where a change of size costs something (trails lost).
   */
  public constructor(private readonly budget = 1000 / 60, private readonly minimum = 0.35, public scale = 1, private readonly steps?: readonly number[]) {
    this.lastGood = scale;
  }

  /** Once a frame: the time since the last one (ms), and the frame's GPU time when it is known. */
  public update(deltaMs: number, gpuMs: number | null = null): number {
    if (quality() === "full") {
      if (this.scale !== 1) this.change(1);
      return 1;
    }
    this.paused = deltaMs > PAUSE_MS && !this.paused;
    if (this.paused) return this.scale;
    const delta = Math.min(250, Math.max(1, deltaMs));
    this.frame.add(delta);
    if (gpuMs !== null) this.gpu.add(gpuMs);
    this.sinceChange += delta / 1000;
    const frameMs = this.frame.value;
    const cost = this.gpu.value;
    if (frameMs < this.pace * 0.85) this.pace = 0;
    const wanted = Math.max(this.budget, this.pace);
    // How far over (or under) the budget a frame is: by the GPU's own time, else by the clock.
    const load = cost ? cost / (this.budget * 0.8) : frameMs / (wanted * 1.22);
    if (load > 1) {
      if (this.sinceChange > SETTLE) this.lower(load, frameMs, cost > 0);
      return this.scale;
    }
    if (this.sinceChange > SETTLE) this.before = null;
    if (this.sinceChange <= PROBE) return this.scale;
    const next = this.steps ? this.steps.find((step) => step > this.scale) ?? this.scale : Math.min(1, this.scale * 1.1);
    // A whole step more than fitted before holds: what stood in the way is gone.
    if (this.scale > this.fits * 1.09) {
      this.fits = Infinity;
      this.probeAfter = PROBE;
    } else this.fits = Math.max(this.fits, this.scale);
    if (next === this.scale || (next > this.fits && load >= 0.3 && this.sinceChange <= this.probeAfter)) return this.scale;
    if (cost ? cost < this.budget * 0.5 : frameMs < wanted * 1.06) {
      this.lastGood = this.scale;
      this.change(next);
    }
    return this.scale;
  }

  private lower(load: number, frameMs: number, timed: boolean): void {
    const helped = !this.before || frameMs < this.before.frameMs * 0.9;
    if (!timed && this.before && !helped && (this.before.steps === TRIES || this.scale <= this.minimum)) {
      this.pace = frameMs;
      const { scale } = this.before;
      this.before = null;
      this.change(scale);
      return;
    }
    if (this.scale <= this.minimum) return;
    if (!this.before || (helped && this.before.steps === TRIES)) this.before = { scale: this.scale, frameMs, steps: 0 };
    this.before.steps += 1;
    if (this.scale > this.lastGood) {
      this.fits = this.lastGood;
      this.probeAfter = Math.min(LONGEST_PROBE, this.probeAfter * 2);
    }
    const smaller = Math.max(this.minimum, this.scale * Math.max(0.7, Math.min(0.92, 1 / Math.sqrt(load))));
    this.change(this.steps ? this.steps.filter((step) => step <= smaller).at(-1) ?? this.steps[0]! : smaller);
    this.lastGood = this.scale;
  }

  /** The measurements were of the old size. */
  private change(scale: number): void {
    this.scale = scale;
    this.sinceChange = 0;
    this.frame.clear();
    this.gpu.clear();
  }
}
