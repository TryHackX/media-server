/** Sixty frames a second: what the originals of the visualizers were made for. */
export const FRAME_MS = 1000 / 60;

/**
 * For a picture that moves by the frame, not by the clock: at most sixty frames a second, on
 * average, on a screen of any rate. A screen of about sixty shows every frame: held to a deadline
 * it would miss one every few seconds.
 */
export class FrameLimit {
  private due = 0;
  private last = 0;
  /** The screen's own interval, measured. */
  private interval = FRAME_MS;

  /** Whether to draw at `time` (ms); `every`: the time between two frames, where a preset wants them farther apart. */
  public passes(time: number, every = FRAME_MS): boolean {
    const passed = time - this.last;
    this.last = time;
    if (passed > 2 && passed < 100) this.interval += (passed - this.interval) * 0.1;
    if (time < this.due - 1 && !(every === FRAME_MS && this.interval > 1000 / 62)) return false;
    this.due = Math.min(time + every + 1, Math.max(this.due + every, time - every));
    return true;
  }
}
