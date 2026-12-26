import type { MediaItem } from "./types";

/** How much of a title was really heard or seen, and whether that makes it a play (the threshold is the administrator's). */
export class PlayCounter {
  public seconds = 0;
  public counted = false;
  /** The last look at a running clock; 0 while nothing plays. */
  private looked = 0;

  public constructor(private readonly thresholdPercent: unknown) {}

  public restart(seconds = 0, counted = false): void {
    this.seconds = seconds;
    this.counted = counted;
    this.looked = 0;
  }

  public go(): void {
    this.looked = performance.now();
  }

  /** Paused, waiting or jumping: the time until it goes on does not count. */
  public hold(): void {
    this.looked = 0;
  }

  /** Adds what has played since the last look; true once, when it becomes a play. */
  public measure(media: HTMLMediaElement, item: MediaItem): boolean {
    const running = !media.paused && !media.seeking;
    const now = performance.now();
    // More than a second between two looks is a tab that slept, not a second heard.
    if (this.looked > 0 && running && media.readyState >= 2) this.seconds += Math.min(1, Math.max(0, (now - this.looked) / 1000));
    this.looked = running ? now : 0;
    const duration = item.duration_ms ? item.duration_ms / 1000 : Number.isFinite(media.duration) ? media.duration : 0;
    const percent = Math.max(1, Math.min(100, Number(this.thresholdPercent) || 15));
    if (this.counted || duration <= 0 || this.seconds + 0.05 < duration * percent / 100) return false;
    this.counted = true;
    return true;
  }
}
