/** Waits between attempts, in seconds, while the server does not answer; the last one repeats. */
const RECONNECT_SECONDS = [1, 3, 8, 15];
/** Streams that stop in one place before the film is said to stop there. */
const BREAKS_IN_PLACE = 3;
/** How far the film has to get, in seconds, for a break to count as a new one. */
const PLACE_SECONDS = 30;
/** Decoder errors within DECODE_WINDOW_MS after which trying again makes no sense. */
const DECODE_ERRORS = 3;
const DECODE_WINDOW_MS = 60_000;

/**
 * What to do about a film stream that stopped: wait and ask again, ask at once, or give up.
 *
 * A server that does not answer is asked for as long as it takes. One that answers with streams
 * breaking off in the same place would start FFmpeg on a damaged file for ever.
 */
export class StreamRecovery {
  private attempts = 0;
  private breaks = 0;
  private place = 0;
  private decodeErrors: number[] = [];

  /** Nobody has answered since the last stream. */
  public get unanswered(): boolean {
    return this.attempts > 0;
  }

  /** Streams keep stopping in one place: the last of them is played to its end, and none follows. */
  public get exhausted(): boolean {
    return this.breaks >= BREAKS_IN_PLACE;
  }

  /** Nobody answered: how many seconds to wait before asking again. */
  public reconnectDelay(): number {
    const delay = RECONNECT_SECONDS[Math.min(this.attempts, RECONNECT_SECONDS.length - 1)]!;
    this.attempts += 1;
    return delay;
  }

  /** Waits before the next attempt: as long as it is time to, or until the browser says the network is back. */
  public pause(): Promise<void> {
    return new Promise((resolve) => {
      const done = (): void => {
        window.clearTimeout(timer);
        window.removeEventListener("online", done);
        resolve();
      };
      const timer = window.setTimeout(done, this.reconnectDelay() * 1000);
      window.addEventListener("online", done);
    });
  }

  public answered(): void {
    this.attempts = 0;
  }

  /** The stream stopped short at this second of the film: whether another one is worth asking for. */
  public brokeAt(second: number): boolean {
    if (this.breaks === 0 || Math.abs(second - this.place) >= PLACE_SECONDS) {
      this.breaks = 0;
      this.place = second;
    }
    this.breaks += 1;
    return !this.exhausted;
  }

  /** The decoder gave up at this moment (performance.now()): whether to try again. */
  public decoderFailed(now: number): boolean {
    this.decodeErrors = this.decodeErrors.filter((at) => now - at < DECODE_WINDOW_MS);
    this.decodeErrors.push(now);
    return this.decodeErrors.length < DECODE_ERRORS;
  }

  /** Another film, another place chosen by the viewer, or "try again" pressed. */
  public reset(): void {
    this.attempts = 0;
    this.breaks = 0;
    this.decodeErrors = [];
  }
}
