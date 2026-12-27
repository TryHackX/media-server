import { loadedAhead, loadedSeconds, runsLow } from "./loaded";

export const LOOK_MS = 500;

const LOST_MS = 6000;
const LOST_OPENING_MS = 30_000;
const MOST_DOUBLINGS = 5;
const NOTHING_SECONDS = 0.5;

export class StreamWatch {
  private fedAt = 0;
  private loaded = 0;
  private losses = 0;
  private place = -1;

  public constructor(private readonly media: () => HTMLMediaElement) {}

  public get stands(): boolean {
    return this.media().currentTime === this.place;
  }

  public remember(): void {
    this.place = this.media().currentTime;
  }

  public reset(): void {
    this.losses = 0;
  }

  public fed(): void {
    this.fedAt = performance.now();
  }

  public feeds(): void {
    const media = this.media();
    const loaded = loadedSeconds(media);
    if (media.buffered.length > 0) {
      const plenty = !runsLow(media) && (loadedAhead(media) ?? 0) > NOTHING_SECONDS;
      if (!plenty && Math.abs(loaded - this.loaded) < 0.05) return;
      this.reset();
    }
    this.loaded = loaded;
    this.fed();
  }

  public lost(soon = false): boolean {
    const opened = this.media().readyState >= HTMLMediaElement.HAVE_METADATA;
    const patience = (opened || soon ? LOST_MS : LOST_OPENING_MS) * 2 ** Math.min(this.losses, MOST_DOUBLINGS);
    if (!this.stands || performance.now() - this.fedAt <= patience) return false;
    this.losses += 1;
    return true;
  }
}
