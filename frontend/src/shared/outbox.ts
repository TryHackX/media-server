import { randomId } from "./random-id";

/** One thing the server is yet to be told, and when it happened. */
interface Kept {
  id: string;
  /** A later one of the same slot takes its place: of two places in a film only the last matters. */
  slot: string;
  action: string;
  body: object;
  at: number;
}

const MOST_KEPT = 200;
const KEPT_FOR_MS = 30 * 86_400_000;

/**
 * What could not be told to the server waits in this browser, also through a reload, and is told with its age, so
 * that nothing newer is undone (PlaybackActions::happened). `tell` answers whether it is settled: taken, or refused
 * for good; the first that is not leaves the rest for another time.
 */
export class Outbox {
  private telling: Promise<void> | null = null;

  public constructor(private readonly key: () => string, private readonly tell: (action: string, body: object) => Promise<boolean>) {}

  public keep(action: string, body: object, slot: string): string {
    const entry: Kept = { id: randomId(), slot, action, body, at: Date.now() };
    this.write([...this.read().filter((other) => other.slot !== slot), entry].slice(-MOST_KEPT));
    return entry.id;
  }

  public drop(id: string): void {
    this.write(this.read().filter((entry) => entry.id !== id));
  }

  public flush(): Promise<void> {
    const work = (): Promise<void> => this.tellAll();
    // One tab at a time, or each of them would tell the same.
    this.telling ??= (navigator.locks?.request(this.key(), { ifAvailable: true }, (lock) => lock ? work() : undefined) ?? work())
      .then(() => undefined, () => undefined)
      .finally(() => { this.telling = null; });
    return this.telling;
  }

  private async tellAll(): Promise<void> {
    for (const entry of this.read()) {
      const age = Math.max(0, Date.now() - entry.at);
      if (age < KEPT_FOR_MS && !await this.tell(entry.action, { ...entry.body, age_ms: age })) return;
      this.drop(entry.id);
    }
  }

  private read(): Kept[] {
    try {
      return JSON.parse(localStorage.getItem(this.key()) ?? "[]") as Kept[];
    } catch {
      return [];
    }
  }

  private write(entries: Kept[]): void {
    try {
      if (entries.length > 0) localStorage.setItem(this.key(), JSON.stringify(entries));
      else localStorage.removeItem(this.key());
    } catch { /* pamięć przeglądarki może być niedostępna */ }
  }
}
