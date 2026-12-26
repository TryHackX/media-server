import { within } from "./deadline";
import type { MediaItem, UserPreferences } from "./types";

export const RESERVE_MINUTES = [1, 3, 10, 0] as const;
export type ReserveMinutes = (typeof RESERVE_MINUTES)[number];

export const MOST_RESERVE_MB = 50;
const DEFAULT_MINUTES: ReserveMinutes = 3;
const LEAST_MINUTES: ReserveMinutes = 1;
const MP3_BYTES_A_MINUTE = 2_400_000;
const FLAC_BYTES_A_MINUTE = 6_750_000;
const NO_LIMIT_SECONDS = 604_800;
const WAITING_MINUTES = 10;

const LOW_SECONDS = 15;
const TOO_MUCH = 1.3;
const WORD_AGAIN_MS = 10_000;
const WORD_MS = 5000;
const RETRY_MS = 3000;
const AFTER_JUMP_MS = 250;
const DRY_MS = 300;
const DRY_AGAIN_MS = 1000;

interface Network extends EventTarget { type?: string; saveData?: boolean }

export function network(): Network | undefined {
  return (globalThis.navigator as (Navigator & { connection?: Network }) | undefined)?.connection;
}

export function chosenReserve(preferences: Pick<UserPreferences, "music_reserve"> | undefined): ReserveMinutes {
  return RESERVE_MINUTES.find((minutes) => minutes === preferences?.music_reserve) ?? DEFAULT_MINUTES;
}

export function reserveMinutes(preferences: Pick<UserPreferences, "music_reserve"> | undefined, connection = network()): ReserveMinutes {
  return connection?.saveData === true || connection?.type === "cellular" ? LEAST_MINUTES : chosenReserve(preferences);
}

export function reserveMegabytes(minutes: ReserveMinutes): { mp3: number; flac: number } {
  const size = (bytes: number): number => Math.min(MOST_RESERVE_MB, Math.round(minutes * bytes / 1_000_000));
  return { mp3: size(MP3_BYTES_A_MINUTE), flac: size(FLAC_BYTES_A_MINUTE) };
}

function lengthOf(item: Pick<MediaItem, "duration_ms" | "size_bytes" | "bitrate">): number {
  if (item.duration_ms) return item.duration_ms / 1000;
  return (item.size_bytes ?? 0) / (item.bitrate ? item.bitrate / 8 : MP3_BYTES_A_MINUTE / 60);
}

export function loadedAhead(media: Pick<HTMLMediaElement, "buffered" | "currentTime" | "duration">): number | null {
  const { buffered, currentTime } = media;
  if (!buffered?.length) return null;
  for (let index = 0; index < buffered.length; index += 1) {
    if (buffered.start(index) <= currentTime + 0.5 && buffered.end(index) >= currentTime) return buffered.end(index) - currentTime;
  }
  return 0;
}

export function runsLow(media: Pick<HTMLMediaElement, "buffered" | "currentTime" | "duration">): boolean {
  const ahead = loadedAhead(media);
  return ahead !== null && ahead < LOW_SECONDS && !loadedToEnd(media);
}

export function loadedSeconds({ buffered }: Pick<HTMLMediaElement, "buffered">): number {
  let seconds = 0;
  for (let index = 0; index < buffered.length; index += 1) seconds += buffered.end(index) - buffered.start(index);
  return seconds;
}

export function loadedToEnd(media: Pick<HTMLMediaElement, "buffered" | "currentTime" | "duration">): boolean {
  const ahead = loadedAhead(media);
  return ahead !== null && media.currentTime + ahead >= media.duration - 1;
}

export class MusicReserve {
  private address = "";
  private toldAt = 0;
  private wordTimer = 0;
  private dryTimer = 0;
  private held = false;
  private speaking = 0;
  private place = 0;
  private left: number | null = null;
  private stoodAt = 0;

  public constructor(private readonly media: HTMLMediaElement, private readonly minutes: () => ReserveMinutes) {}

  public open(url: string, item: Pick<MediaItem, "duration_ms" | "size_bytes" | "bitrate">, playing: boolean): string {
    this.close();
    const minutes = this.minutes() || (playing ? 0 : WAITING_MINUTES);
    const length = lengthOf(item);
    if (minutes === 0 || length < 1) return url;
    this.address = url.replace(/\/v1\/(?:files|audio)\//, "/v1/reserve/");
    this.toldAt = performance.now();
    return `${url}?reserve=${minutes * 60}&length=${length.toFixed(1)}&playing=${playing ? 1 : 0}`;
  }

  public close(): void {
    window.clearTimeout(this.wordTimer);
    window.clearTimeout(this.dryTimer);
    this.wordTimer = this.dryTimer = 0;
    this.address = "";
    this.held = false;
    this.place = 0;
    this.left = null;
  }

  public hold(held: boolean): void {
    if (this.held === held) return;
    this.held = held;
    this.tell();
  }

  public tell(dry = false): void {
    if (!this.address) return;
    window.clearTimeout(this.wordTimer);
    this.wordTimer = 0;
    this.toldAt = performance.now();
    const { address, media } = this;
    const words = new URLSearchParams({ reserve: String(this.held ? 1 : this.wanted()), playing: media.paused ? "0" : "1" });
    const ahead = loadedAhead(media);
    if (ahead !== null) words.set("ahead", ahead.toFixed(1));
    else if (this.left !== null) words.set("moved", (media.currentTime - this.left).toFixed(1));
    if (dry) words.set("dry", "1");
    this.left = null;
    this.speaking += 1;
    void fetch(`${address}?${words}`, { method: "POST", credentials: "same-origin", keepalive: true, signal: within(WORD_MS) })
      .catch(() => { if (this.address === address && this.wordTimer === 0) this.tellIn(RETRY_MS); })
      .finally(() => { this.speaking -= 1; });
  }

  public jumps(): void {
    this.left ??= this.place;
    this.ranDry();
  }

  public jumped(): void {
    if (this.dryTimer === 0) this.tellIn(AFTER_JUMP_MS);
  }

  public ranDry(): void {
    if (!this.address) return;
    this.stoodAt = this.media.currentTime;
    this.lookIn(DRY_MS);
  }

  public sounds(): void {
    if (this.dryTimer === 0) return;
    window.clearTimeout(this.dryTimer);
    this.dryTimer = 0;
    this.jumped();
  }

  public keep(): void {
    if (this.wordTimer !== 0 || this.dryTimer !== 0) return;
    this.place = this.media.currentTime;
    if (!this.address || performance.now() - this.toldAt < WORD_AGAIN_MS) return;
    const ahead = loadedAhead(this.media);
    if (runsLow(this.media) || (ahead !== null && ahead > this.wanted() * TOO_MUCH && !loadedToEnd(this.media))) this.tell();
  }

  private wanted(): number {
    return this.minutes() * 60 || NO_LIMIT_SECONDS;
  }

  private tellIn(ms: number): void {
    if (!this.address) return;
    window.clearTimeout(this.wordTimer);
    this.wordTimer = window.setTimeout(() => this.tell(), ms);
  }

  private lookIn(ms: number): void {
    window.clearTimeout(this.dryTimer);
    this.dryTimer = window.setTimeout(() => {
      const { currentTime, paused } = this.media;
      const dry = !paused && Math.abs(currentTime - this.stoodAt) < 0.1;
      this.stoodAt = currentTime;
      this.dryTimer = 0;
      if (!dry || this.speaking === 0) this.tell(dry);
      if (dry) this.lookIn(DRY_AGAIN_MS);
    }, ms);
  }
}
