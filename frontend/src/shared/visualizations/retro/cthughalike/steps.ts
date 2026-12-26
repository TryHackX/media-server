/** Seconds a step covers: both Cthughas move thirty times a second, whatever the screen. */
export const STEP = 1 / 30;
/** Milliseconds a step may take on average before a late frame stops catching up, and when it may again. */
const TOO_LONG = 20;
const SHORT_AGAIN = 13;
/** How long that has to last (ms). */
const FOR = 2000;

/**
 * The steps that are due. A late frame makes up for up to three at once; on a machine a step is too
 * much for, that made the next frame later still. There it does one a frame: slower, and even.
 */
export class Steps {
  /** One step a frame: whatever else costs time may do with less too. */
  public slow = false;
  private pending = 0;
  private mean = 0;
  /** When it was last as it should be for the present pace. */
  private since = performance.now();

  /** Runs what is due after `dt` seconds and then `draw`; false when nothing was due. `first`: draws all the same. */
  public run(dt: number, step: () => void, draw: () => void, first = false): boolean {
    this.pending = Math.min(this.pending + dt, STEP * (this.slow ? 1 : 3));
    const started = performance.now();
    let steps = 0;
    for (; this.pending >= STEP; this.pending -= STEP) {
      step();
      steps += 1;
    }
    if (!steps && !first) return false;
    draw();
    if (steps) this.weigh((performance.now() - started) / steps, started);
    return true;
  }

  private weigh(cost: number, now: number): void {
    this.mean += (cost - this.mean) * 0.1;
    if (this.slow ? this.mean >= SHORT_AGAIN : this.mean <= TOO_LONG) this.since = now;
    if (now - this.since < FOR) return;
    this.slow = !this.slow;
    this.since = now;
  }
}
