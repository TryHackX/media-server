import { getUpNext, previewUrl } from "../api";
import { el } from "../dom";
import { formatDuration } from "../format";
import { fileTitle } from "../home-model";
import { icon } from "../icons";
import { t } from "../i18n";
import { dismiss } from "../motion";
import type { MediaItem, UpNextEntry } from "../types";

/** How long the credits panel waits before rolling into the next episode. */
const UP_NEXT_SECONDS = 12;
/** After this many episodes in a row without a press, the next one waits to be asked for: everybody may be asleep. */
const UNATTENDED_EPISODES = 3;

interface Host {
  /** The window with the film: a press anywhere in it is somebody watching. */
  root: HTMLElement;
  /** The body's frame: laid over it, the panel covers what is visible and no more. */
  content: HTMLElement;
  /** The film's stage, null when there is none. */
  stage(): HTMLElement | null;
  open(item: MediaItem): void;
  /** Whether the account wants to be asked if it is still watching. */
  asks(): boolean;
}

let sequence = 0;

/** The panel behind the credits: what follows, and what else there is. */
export class UpNext {
  private panel: HTMLElement | null = null;
  private timer = 0;
  /** Everything it listens to outside itself; aborted when it goes. */
  private abort: AbortController | null = null;
  /** Episodes that have ended since the last press. */
  private unattended = 0;

  public constructor(private readonly host: Host) {
    for (const press of ["pointerdown", "keydown"]) host.root.addEventListener(press, () => { this.unattended = 0; }, { capture: true });
  }

  public get open(): boolean {
    return this.panel !== null;
  }

  public async show(item: MediaItem, video: HTMLVideoElement, stillOn: () => boolean): Promise<void> {
    this.unattended += 1;
    let data;
    try {
      data = await getUpNext(item.id, 8);
    } catch {
      return;
    }
    if (!stillOn()) return;
    if (!data.next && data.suggestions.length === 0) return;

    // The native player puts the <video> itself in full screen, and nothing the page draws shows over that: the
    // picture comes back into the page first.
    const native = video as HTMLVideoElement & { webkitDisplayingFullscreen?: boolean; webkitExitFullscreen?: () => void };
    if (document.fullscreenElement === video) await document.exitFullscreen().catch(() => undefined);
    if (native.webkitDisplayingFullscreen) native.webkitExitFullscreen?.();
    if (!stillOn()) return;

    this.dismiss();
    const asks = this.unattended >= UNATTENDED_EPISODES && this.host.asks();
    const abort = new AbortController();
    this.abort = abort;
    const card = (entry: UpNextEntry, primary: boolean, turn = 0): HTMLButtonElement => {
      const thumb = el("span", { className: "viewer__up-next-thumb" });
      const image = el("img", { attrs: { alt: "", loading: "lazy", decoding: "async", src: previewUrl(entry.item.id, entry.item.artwork_revision) } });
      // A film with no still yet (or one the server could not draw) keeps its
      // place with the film glyph rather than the browser's broken-image mark.
      image.addEventListener("error", () => image.replaceWith(icon("film")), { once: true });
      thumb.append(image);
      // The episode that follows carries the play disc, and around it the ring
      // that empties while the countdown runs (styles/viewer.css).
      if (primary) {
        thumb.append(el("span", { className: "viewer__up-next-play", attrs: { "aria-hidden": "true" } },
          el("span", { className: "viewer__up-next-ring" }),
          icon("play")));
      }
      const button = el(
        "button",
        {
          className: `viewer__up-next-card${primary ? " is-primary" : ""}`,
          attrs: { type: "button" }
        },
        thumb,
        el("span", { className: "viewer__up-next-copy" },
          primary ? el("span", { className: "viewer__up-next-badge", text: t("Następny odcinek") }) : null,
          // A film is named after its file as often as not: underscores read as spaces, as on the cards.
          el("span", { className: "viewer__up-next-title", text: fileTitle(entry.item.title) }),
          el("span", { className: "viewer__up-next-meta", text: formatDuration(entry.item.duration_ms) }))
      ) as HTMLButtonElement;
      button.addEventListener("click", () => {
        this.cancel();
        this.host.open(entry.item);
      });
      // Its turn among the suggestions, which arrive one after another.
      button.style.setProperty("--turn", String(turn));
      return button;
    };
    // The next episode stands on its own above the rest.
    const featured = data.next ? card(data.next, true) : null;
    const grid = el("div", { className: "viewer__up-next-grid" });
    data.suggestions.forEach((entry, index) => grid.append(card(entry, false, index)));

    const headingId = `up-next-${++sequence}`;
    const countdown = el("p", { className: "viewer__up-next-countdown" });
    // Said once, when the panel appears and when the countdown stops — a number
    // changing every second is not something to read out twelve times.
    const announce = el("p", { className: "sr-only", attrs: { role: "status", "aria-live": "polite" } });
    const close = el(
      "button",
      { className: "button button--secondary", attrs: { type: "button" } },
      icon("close"),
      el("span", { text: t("Zamknij") })
    );
    close.addEventListener("click", () => this.dismiss());
    const panel = el(
      "section",
      // `countdown` is what the ring goes by: running, stopped by a sign of somebody in the room, or none at all.
      { className: "viewer__up-next", attrs: { "aria-labelledby": headingId }, dataset: { countdown: data.next && !asks ? "running" : "none" } },
      el("div", { className: "viewer__up-next-head" },
        el("h3", { text: !featured ? t("Co dalej") : asks ? t("Czy nadal oglądasz?") : t("Za chwilę następny odcinek"), attrs: { id: headingId } }),
        countdown,
        close),
      announce,
      featured,
      data.suggestions.length > 0 ? grid : null
    );
    panel.style.setProperty("--up-next-time", `${UP_NEXT_SECONDS}s`);
    this.panel = panel;
    this.place();
    // Entering or leaving full screen moves the panel to where it can be seen.
    document.addEventListener("fullscreenchange", () => this.place(), { signal: abort.signal });
    // The keyboard goes to what the panel is about: the episode that follows,
    // or the first suggestion. Enter plays it, Tab walks the rest.
    (featured ?? grid.querySelector<HTMLElement>("button") ?? close).focus({ preventScroll: true });

    if (!data.next) return;
    if (asks) {
      countdown.textContent = announce.textContent = t("Następny odcinek czeka, aż go wybierzesz.");
      return;
    }
    const target = data.next;
    let remaining = UP_NEXT_SECONDS;
    const paint = (): void => {
      countdown.textContent = t("Odtworzenie za {seconds} s — dotknij, aby zatrzymać", { seconds: remaining });
    };
    paint();
    announce.textContent = t("Następny odcinek za {seconds} s. Dowolny klawisz zatrzymuje odliczanie.", { seconds: remaining });
    this.timer = window.setInterval(() => {
      remaining -= 1;
      if (remaining > 0) {
        paint();
        return;
      }
      this.cancel();
      this.host.open(target.item);
    }, 1000);
    // Any sign of a person in the room stops the roll-on.
    const stop = (): void => {
      if (this.timer === 0) return;
      this.cancel();
      panel.dataset.countdown = "stopped";
      countdown.textContent = t("Odliczanie zatrzymane. Wybierz, co dalej.");
      announce.textContent = countdown.textContent;
    };
    panel.addEventListener("pointerdown", stop, { once: true, signal: abort.signal });
    document.addEventListener("keydown", stop, { once: true, signal: abort.signal });
  }

  /** Put the "what next" panel where it can be seen. In our own full screen that is the stage, the one element on screen. */
  private place(): void {
    const panel = this.panel;
    if (!panel) return;
    const stage = this.host.stage();
    const host = stage && document.fullscreenElement === stage ? stage : this.host.content;
    if (panel.parentElement !== host) host.append(panel);
  }

  private cancel(): void {
    window.clearInterval(this.timer);
    this.timer = 0;
  }

  public dismiss(): void {
    this.cancel();
    this.abort?.abort();
    this.abort = null;
    // It leaves as it came, with a fade (shared/motion.ts waits for it); at once under reduced motion.
    if (this.panel) dismiss(this.panel);
    this.panel = null;
  }
}
