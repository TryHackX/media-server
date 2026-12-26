import { StreamRecovery } from "./stream-recovery";

/** A failure this soon after a new address is not the address's. */
const SAME_FAULT_MS = 60_000;
/** MediaError.MEDIA_ERR_NETWORK: the connection broke, which says nothing about the file. */
const NETWORK = 2;

export interface RenewedSourceOptions {
  /** A new address of the file being played. */
  address(): Promise<string>;
  /** It fails with a new address too: this browser cannot play it. */
  unplayable(): void;
  /** A video element that plays has no picture: for a codec it does not know the browser plays the sound and reports nothing. */
  pictureless?(): void;
  /** The server answered, and not with an address: the right is gone, or the link has run out. */
  refused(error: unknown): void;
  /** Nobody answers; asked again until somebody does. */
  unreachable(): void;
  /** The file has a new address. */
  resumed(): void;
}

/**
 * A file played straight from its address, which is a ticket with an end.
 *
 * The browser asks for a new piece of the file with the ticket it was given: after a jump, or a pause
 * long enough for the connection to be closed. Once the ticket has run out the element fails and never
 * recovers by itself, so a new one is taken and the file goes on from the same second.
 */
export class RenewedSource {
  private recovery = new StreamRecovery();
  /** Bumped with every file: what was being arranged for the one before is dropped. */
  private file = 0;
  private active = false;
  private renewedAt = -Infinity;
  private wanted = false;
  /** Where the file goes on once the element knows it. */
  private goal = 0;

  private readonly media: HTMLMediaElement;
  private readonly options: RenewedSourceOptions;

  public constructor(media: HTMLMediaElement, options: RenewedSourceOptions) {
    this.media = media;
    this.options = options;
    media.addEventListener("play", () => { this.wanted = true; });
    // The browser pauses a file that broke by itself; that is nobody's wish.
    media.addEventListener("pause", () => { if (media.error === null) this.wanted = false; });
    media.addEventListener("loadedmetadata", () => {
      if (this.goal > 0 && Number.isFinite(media.duration)) media.currentTime = Math.min(this.goal, Math.max(0, media.duration - 0.25));
      this.goal = 0;
    });
    media.addEventListener("loadeddata", () => {
      if (this.active && (media as Partial<HTMLVideoElement>).videoWidth === 0) this.options.pictureless?.();
    });
    media.addEventListener("error", () => { if (this.active) void this.renew(); });
  }

  /** Where the file stands, also while the element has nothing of it. */
  public get second(): number {
    return this.goal > 0 ? this.goal : this.media.currentTime;
  }

  public start(url: string, second = 0): void {
    this.file += 1;
    this.active = true;
    this.recovery = new StreamRecovery();
    this.renewedAt = -Infinity;
    this.goal = second;
    this.media.src = url;
  }

  public stop(): void {
    this.file += 1;
    this.active = false;
  }

  private async renew(): Promise<void> {
    const { file } = this;
    this.goal = this.second;
    if (performance.now() - this.renewedAt < SAME_FAULT_MS) {
      if (this.media.error?.code !== NETWORK || !this.recovery.brokeAt(this.goal)) {
        this.options.unplayable();
        return;
      }
      this.options.unreachable();
      await this.recovery.pause();
    } else {
      this.recovery.reset();
    }
    let url: string | null = null;
    while (url === null) {
      if (file !== this.file) return;
      try {
        url = await this.options.address();
      } catch (error) {
        if (file !== this.file) return;
        if (!(error instanceof TypeError)) {
          this.options.refused(error);
          return;
        }
        this.options.unreachable();
        await this.recovery.pause();
      }
    }
    if (file !== this.file) return;
    this.recovery.answered();
    this.renewedAt = performance.now();
    this.media.src = url;
    this.options.resumed();
    if (this.wanted) await this.media.play().catch(() => undefined);
  }
}
