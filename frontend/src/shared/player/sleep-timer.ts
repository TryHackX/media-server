/** The last stretch before the music stops, over which it grows quieter. */
const FADE_MS = 60_000;
const KEY = "media-sleep";

/** When the music is to stop: with the track that plays, or this many minutes from now. */
export type SleepChoice = "track" | number;

/**
 * The music stops by itself. The time is one of the clock's, looked at while something plays (audio-player.ts), and
 * never a timer's: a phone with its screen off holds those back. A page loaded again goes on counting.
 */
export class SleepTimer {
  public choice: SleepChoice | null = null;
  private at = Infinity;

  public constructor() {
    try {
      const [choice, at] = JSON.parse(sessionStorage.getItem(KEY) ?? "[]") as [SleepChoice?, number?];
      if (choice === "track") this.choice = choice;
      else if (typeof choice === "number" && typeof at === "number" && at > Date.now()) [this.choice, this.at] = [choice, at];
    } catch { /* pamięć przeglądarki może być niedostępna */ }
  }

  public set(choice: SleepChoice | null): void {
    this.choice = choice;
    this.at = typeof choice === "number" ? Date.now() + choice * 60_000 : Infinity;
    try { sessionStorage.setItem(KEY, JSON.stringify(choice === null ? [] : [choice, this.at])); } catch { /* pamięć przeglądarki może być niedostępna */ }
  }

  public get due(): boolean {
    return Date.now() >= this.at;
  }

  /** Whole minutes still to go; null when it is not a matter of minutes. */
  public get minutes(): number | null {
    return typeof this.choice === "number" ? Math.max(1, Math.ceil((this.at - Date.now()) / 60_000)) : null;
  }

  /** How much of its volume the music still has, 1 to 0. */
  public get loudness(): number {
    return Math.min(1, Math.max(0, (this.at - Date.now()) / FADE_MS));
  }
}
