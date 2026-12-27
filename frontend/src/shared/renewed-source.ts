import { within } from "./deadline";
import { isAborted } from "./failure";
import { StreamRecovery } from "./stream-recovery";
import { LOOK_MS, StreamWatch } from "./stream-watch";

/** A failure this soon after a new address is not the address's. */
const SAME_FAULT_MS = 60_000;
/** MediaError.MEDIA_ERR_NETWORK: the connection broke, which says nothing about the file. */
const NETWORK = 2;
const ADDRESS_MS = 10_000;

interface RenewedSourceOptions {
  /** A new address of the file being played. */
  address(signal: AbortSignal): Promise<string>;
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
  private renewing = false;
  private lookTimer = 0;

  private readonly watch: StreamWatch;
  private readonly media: HTMLMediaElement;
  private readonly options: RenewedSourceOptions;

  public constructor(media: HTMLMediaElement, options: RenewedSourceOptions) {
    this.media = media;
    this.options = options;
    this.watch = new StreamWatch(() => media);
    media.addEventListener("play", () => {
      this.wanted = true;
      this.watch.fed();
      this.lookOn();
    });
    for (const name of ["seeking", "loadedmetadata"]) media.addEventListener(name, () => this.watch.fed());
    media.addEventListener("progress", () => { if (media.readyState < HTMLMediaElement.HAVE_METADATA) this.watch.fed(); });
    media.addEventListener("timeupdate", () => this.watch.feeds());
    // The browser pauses a file that broke by itself; that is nobody's wish.
    media.addEventListener("pause", () => { if (media.error === null) this.wanted = false; });
    media.addEventListener("loadedmetadata", () => {
      if (this.goal > 0 && Number.isFinite(media.duration)) media.currentTime = Math.min(this.goal, Math.max(0, media.duration - 0.25));
      this.goal = 0;
    });
    media.addEventListener("loadeddata", () => {
      if (this.active && (media as Partial<HTMLVideoElement>).videoWidth === 0) this.options.pictureless?.();
    });
    media.addEventListener("error", () => { if (this.active && !this.renewing) void this.renew(); });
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
    this.renewing = false;
    this.goal = second;
    this.watch.reset();
    this.watch.fed();
    this.media.defaultPlaybackRate = 1;
    this.media.src = url;
  }

  public stop(): void {
    this.file += 1;
    this.active = false;
  }

  private lookOn(): void {
    if (this.lookTimer !== 0 || !this.active || !this.wanted) return;
    this.watch.remember();
    this.lookTimer = window.setTimeout(() => {
      this.lookTimer = 0;
      this.look();
      this.lookOn();
    }, LOOK_MS);
  }

  private look(): void {
    const { media, watch } = this;
    if (!this.active || media.paused || media.ended || media.error !== null) return;
    if (!watch.stands && !media.seeking) {
      watch.reset();
      if (this.renewing) this.revive();
    } else if (!this.renewing) {
      if (media.buffered.length > 0) watch.feeds();
      if (watch.lost()) void this.renew(true);
    }
  }

  private revive(): void {
    this.file += 1;
    this.renewing = false;
    this.goal = 0;
    this.options.resumed();
  }

  private async renew(lost = false): Promise<void> {
    const { file } = this;
    this.renewing = true;
    this.goal = this.second;
    if (!lost && performance.now() - this.renewedAt < SAME_FAULT_MS) {
      if (this.media.error?.code !== NETWORK || !this.recovery.brokeAt(this.goal)) {
        this.renewing = false;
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
        url = await this.options.address(within(ADDRESS_MS));
      } catch (error) {
        if (file !== this.file) return;
        if (!(error instanceof TypeError) && !isAborted(error)) {
          this.renewing = false;
          this.options.refused(error);
          return;
        }
        this.options.unreachable();
        await this.recovery.pause();
      }
    }
    if (file !== this.file) return;
    this.recovery.answered();
    this.renewing = false;
    this.renewedAt = performance.now();
    this.watch.fed();
    this.media.defaultPlaybackRate = this.media.playbackRate;
    this.media.src = url;
    this.options.resumed();
    if (this.wanted) await this.media.play().catch(() => undefined);
  }
}
