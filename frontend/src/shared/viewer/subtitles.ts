import { el } from "../dom";
import { t } from "../i18n";
import { shiftedStart, subtitlePicturesUrl, subtitlePictureUrl, subtitleUrl } from "./addresses";
import { compatibleTrackLabel, type CompatibleTrack } from "./tracks";

/** A picture that fails this soon after a new ticket is not there at all. */
const SAME_PICTURE_FAULT_MS = 60_000;

interface SubtitlePictureCue {
  start: number;
  end: number;
  frame: string;
}

/** Which cue covers this instant, or -1. Cues are ordered and do not overlap. */
function cueAt(cues: SubtitlePictureCue[], seconds: number): number {
  let low = 0;
  let high = cues.length - 1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    const cue = cues[middle]!;
    if (seconds < cue.start) high = middle - 1;
    else if (seconds >= cue.end) low = middle + 1;
    else return middle;
  }
  return -1;
}

/** The film under the subtitles, as they need it. */
interface SubtitledFilm {
  frame(): HTMLElement | null;
  track(index: number): CompatibleTrack | undefined;
  /** The address of the film's stream, a ticket with an end; "" when there is none. */
  source(): string;
  /** The second its stream begins at, and the one on screen. */
  offset(): number;
  position(): number;
  /** Something that belongs to the film, asked for with its ticket, and with a new one when that has run out. */
  ask(address: (source: string) => string, signal?: AbortSignal): Promise<Response>;
  renew(): Promise<void>;
  say(state: "working" | "error", message: string): void;
  ready(): void;
}

/** Subtitles over a film in compatibility mode: text as a track of the video, PGS and VobSub as the pictures they are. */
export class FilmSubtitles {
  /** The track the viewer chose; none below zero. */
  public chosen = -1;
  /** By how many seconds they come later than the file says, or earlier below zero. */
  public shift = 0;
  private moving = 0;
  /** Bumped by every change: what was asked for before it is not shown any more. */
  private revision = 0;
  private abort: AbortController | null = null;
  private objectUrl = "";
  /** Pictures: the rendered cues, the element showing them, and its clock. */
  private cues: SubtitlePictureCue[] | null = null;
  private overlay: HTMLImageElement | null = null;
  private cueIndex = -1;
  private clock = 0;
  private askAgain = 0;

  public constructor(private readonly film: SubtitledFilm) {}

  /** Moves what is on screen. Text is read again once the presses are over; a picture has only its clock to follow. */
  public move(video: HTMLVideoElement, shift: number): void {
    this.shift = shift;
    window.clearTimeout(this.moving);
    if (this.cues) this.cueIndex = -2;
    else this.moving = window.setTimeout(() => void this.show(video), 300);
  }

  /** Shows the chosen track over this video, or nothing when none is chosen. */
  public async show(video: HTMLVideoElement): Promise<void> {
    this.clear(video);
    const revision = this.revision;
    const track = this.film.track(this.chosen);
    if (this.chosen < 0 || !this.film.source()) return;
    if (track?.image) {
      try {
        await this.showPictures(this.chosen, revision);
      } catch {
        if (revision === this.revision) this.film.say("error", t("Nie udało się wczytać wybranych napisów."));
      }
      return;
    }
    const abortController = new AbortController();
    this.abort = abortController;
    this.film.say("working", t("Przygotowywanie napisów… Film odtwarza się dalej."));
    try {
      const chosen = this.chosen;
      const { start, late } = shiftedStart(this.film.offset(), this.shift);
      const response = await this.film.ask((source) => subtitleUrl(source, chosen, start), abortController.signal);
      if (!response.ok) throw new Error(`subtitle ${response.status}`);
      const content = await response.text();
      if (!content.trimStart().startsWith("WEBVTT")) throw new Error("invalid WebVTT");
      if (revision !== this.revision) return;
      const objectUrl = URL.createObjectURL(new Blob([content], { type: "text/vtt;charset=utf-8" }));
      this.objectUrl = objectUrl;
      const element = document.createElement("track");
      element.kind = "subtitles";
      element.label = track ? compatibleTrackLabel(track, t("Wybrane napisy")) : t("Wybrane napisy");
      element.srclang = track?.language || "und";
      element.default = true;
      element.src = objectUrl;
      element.addEventListener("load", () => {
        for (const cue of late > 0 ? Array.from(element.track.cues ?? []) : []) {
          // The end first: a line may not end before it begins.
          cue.endTime += late;
          cue.startTime += late;
        }
        element.track.mode = "showing";
        this.film.ready();
      }, { once: true });
      element.addEventListener("error", () => this.film.say("error", t("Nie udało się wczytać wybranych napisów.")), { once: true });
      video.append(element);
      window.setTimeout(() => { if (element.track) element.track.mode = "showing"; }, 0);
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      if (revision === this.revision) this.film.say("error", t("Nie udało się wczytać wybranych napisów."));
    } finally {
      if (this.abort === abortController) this.abort = null;
    }
  }

  /** Takes them down, and gives up whatever was on its way. */
  public clear(video: HTMLVideoElement): void {
    this.revision += 1;
    window.clearTimeout(this.moving);
    this.abort?.abort();
    this.abort = null;
    for (const textTrack of Array.from(video.textTracks)) {
      textTrack.mode = "disabled";
      for (const cue of Array.from(textTrack.cues ?? [])) {
        try { textTrack.removeCue(cue); } catch { /* cue may already be detached */ }
      }
    }
    for (const track of Array.from(video.querySelectorAll("track"))) track.remove();
    if (this.objectUrl) URL.revokeObjectURL(this.objectUrl);
    this.objectUrl = "";
    this.clearPictures();
  }

  /** Show a picture subtitle by showing the picture. PGS and VobSub hold no text — they hold the bitmap the author drew. */
  private async showPictures(track: number, revision: number): Promise<void> {
    this.film.say("working", t("Przygotowywanie napisów… Film odtwarza się dalej."));
    const response = await this.film.ask((source) => subtitlePicturesUrl(source, track));
    if (revision !== this.revision) return;
    // 202: the track is being rendered. Tens of seconds for a whole film, so the
    // film keeps playing and this asks again instead of blocking on it.
    if (response.status === 202) {
      this.film.say("working", t("Przygotowywanie napisów obrazkowych… Film odtwarza się dalej."));
      this.askAgain = window.setTimeout(() => {
        if (revision === this.revision) void this.showPictures(track, revision);
      }, 4000);
      return;
    }
    if (!response.ok) throw new Error(`subtitle pictures ${response.status}`);
    const manifest = await response.json() as { cues?: SubtitlePictureCue[] };
    const cues = manifest.cues ?? [];
    if (revision !== this.revision || cues.length === 0) return;
    this.cues = cues;
    this.cueIndex = -1;
    const overlay = el("img", {
      className: "viewer__subtitle-picture",
      attrs: { alt: "", decoding: "async", "aria-hidden": "true" }
    }) as HTMLImageElement;
    this.overlay = overlay;
    this.film.frame()?.append(overlay);
    // The pictures are read one by one to the end of the film, which may outlive its ticket.
    let renewedAt = -Infinity;
    overlay.addEventListener("error", () => {
      const index = this.cueIndex;
      if (index < 0 || this.overlay !== overlay) return;
      if (performance.now() - renewedAt < SAME_PICTURE_FAULT_MS) {
        this.film.say("error", t("Nie udało się wczytać wybranych napisów."));
        return;
      }
      renewedAt = performance.now();
      void this.film.renew().then(() => {
        if (this.overlay !== overlay || this.cueIndex !== index) return;
        overlay.src = subtitlePictureUrl(this.film.source(), track, cues[index]!.frame);
      }).catch(() => undefined);
    });
    // Ten times a second: finer than a viewer can notice, coarse enough to cost nothing. A timer rather than the
    // video's own events, because `timeupdate` fires about four times a second and would show cues visibly late.
    this.clock = window.setInterval(() => this.drawCue(track), 100);
    this.drawCue(track);
    this.film.ready();
  }

  /** Put the cue for this instant on screen, and warm the next few. */
  private drawCue(track: number): void {
    const cues = this.cues;
    const overlay = this.overlay;
    if (!cues || !overlay) return;
    const source = this.film.source();
    const index = cueAt(cues, this.film.position() - this.shift);
    if (index === this.cueIndex) return;
    this.cueIndex = index;
    if (index < 0) {
      overlay.removeAttribute("src");
      overlay.classList.remove("is-visible");
      return;
    }
    overlay.src = subtitlePictureUrl(source, track, cues[index]!.frame);
    overlay.classList.add("is-visible");
    // Fetched before they are needed, so a cue appears the moment it should
    // rather than a network round trip afterwards.
    for (const ahead of cues.slice(index + 1, index + 4)) {
      new Image().src = subtitlePictureUrl(source, track, ahead.frame);
    }
  }

  /** Take down the picture overlay and everything driving it. */
  private clearPictures(): void {
    window.clearInterval(this.clock);
    window.clearTimeout(this.askAgain);
    this.clock = 0;
    this.askAgain = 0;
    this.cues = null;
    this.cueIndex = -1;
    this.overlay?.remove();
    this.overlay = null;
  }
}
