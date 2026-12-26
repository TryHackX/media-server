import { randomId } from "./random-id";

type Message =
  | { type: "playing"; from: string }
  | { type: "who"; from: string }
  | { type: "me"; to: string };

/** How long a tab that has just opened waits to hear that another one plays. */
const ANSWER_MS = 150;

/**
 * The tabs of one browser: they share its storage and its name on the server,
 * so only one of them may sound, and only that one may write either.
 */
export class PlayerTabs {
  private readonly id = randomId();
  private readonly channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("media-player") : null;
  /** What is remembered is this tab's to write: it played last, or none did when it opened. */
  private leading = this.channel === null;
  private heard: (() => void) | null = null;

  public constructor(private readonly tab: { isPlaying(): boolean; silence(): void }) {
    this.channel?.addEventListener("message", (event: MessageEvent<Message>) => {
      const message = event.data;
      if (message.type === "playing") {
        this.leading = false;
        this.tab.silence();
      } else if (message.type === "who") {
        if (this.tab.isPlaying()) this.send({ type: "me", to: message.from });
      } else if (message.to === this.id) this.heard?.();
    });
  }

  public leads(): boolean {
    return this.leading;
  }

  /** This tab plays now; the others fall silent. */
  public play(): void {
    this.leading = true;
    this.send({ type: "playing", from: this.id });
  }

  /** Asked once, by a tab that has just opened. */
  public anotherPlays(): Promise<boolean> {
    if (!this.channel) return Promise.resolve(false);
    return new Promise((resolve) => {
      const done = (answer: boolean): void => {
        window.clearTimeout(timer);
        this.heard = null;
        if (!answer) this.leading = true;
        resolve(answer);
      };
      const timer = window.setTimeout(() => done(false), ANSWER_MS);
      this.heard = () => done(true);
      this.send({ type: "who", from: this.id });
    });
  }

  private send(message: Message): void {
    this.channel?.postMessage(message);
  }
}
