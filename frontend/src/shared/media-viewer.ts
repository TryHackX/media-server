import { PlayCounter } from "./play-counter";
import { ApiError, createFileTransfer, createOriginalFilm, createStereoTransfer, failureText, getUpNext, previewUrl, recordPlayback, rememberShift, rememberTracks } from "./api";
import { within } from "./deadline";
import { isTelevision } from "./device-label";
import { el } from "./dom";
import { saveFile } from "./download";
import { isAborted } from "./failure";
import { listenForFilmKeys, type FilmAction, type FilmControls } from "./film-keys";
import { formatBytes, formatClock } from "./format";
import { enterFullscreen } from "./fullscreen";
import { fileTitle } from "./home-model";
import { icon } from "./icons";
import { t, tn } from "./i18n";
import { SystemMedia } from "./media-session";
import { openModal } from "./modal";
import { dismiss } from "./motion";
import { can, canStreamCompat } from "./permissions";
import { storedLevel } from "./player-state";
import { randomId } from "./random-id";
import { RenewedSource } from "./renewed-source";
import { announcePlace, PROGRESS_SECONDS } from "./saved-place";
import { StreamBuffer } from "./stream-buffer";
import { StreamRecovery } from "./stream-recovery";
import { LOOK_MS, StreamWatch } from "./stream-watch";
import { decodeText } from "./text-encoding";
import { showToast } from "./toast";
import type { MediaItem, SessionResponse } from "./types";
import { compatibleCancelUrl, compatibleInfoUrl, compatibleKeyframeUrl, compatibleUrl } from "./viewer/addresses";
import { FILM_BUTTON, filmControls, SEEK_FAILED_EVENT, type SteeredFilm } from "./viewer/controls";
import { PlaybackState } from "./viewer/playback-state";
import { ratingRow } from "./viewer/rating-row";
import { restCursor } from "./viewer/resting-cursor";
import { FilmSubtitles } from "./viewer/subtitles";
import { technicalDetails } from "./viewer/technical-details";
import { addSubtitlesBeside, type OriginalFilm } from "./viewer/beside";
import { anythingToChoose, shiftOf, startingTracks, wordsOf, type RememberedTracks, type SubtitleShift } from "./viewer/track-choice";
import type { CompatibleInfo, CompatibleTrack } from "./viewer/tracks";
import { UpNext } from "./viewer/up-next";

const textExtensions = new Set(["ass", "cue", "nfo", "srt", "txt", "vtt"]);
/** What a browser may play straight from the file; every other film needs compatibility mode. */
const originalExtensions = new Set(["3gp", "m4v", "mov", "mp4", "ogv", "webm"]);

type VideoMode = "original" | "compatible";
/** A film whose stream ends this many seconds before its length has not ended: the stream broke. */
const ENDING_SECONDS = 5;
/** What is left to play of an interrupted stream when the next one is asked for, in seconds. */
const REFILL_SECONDS = 5;
const TICKET_MS = 10_000;
/** Watched from the beginning for this long, a resumed film gives up the place it was resumed from. */
const PLACE_KEPT_SECONDS = 120;
/** A film resumed from its first seconds says nothing about it. */
const RESUME_NOTE_FROM_SECONDS = 10;
const RESUME_NOTE_MS = 15_000;
/** How long a film may wait to hear which tracks it has; it starts with the first ones then. */
const TRACKS_WAIT_MS = 5000;

/** The answer to a request for a stream when it was not a stream; null when there was no answer. */
class StreamRefused extends Error {
  public constructor(public readonly status: number | null) {
    super(`stream refused: ${status ?? "no answer"}`);
  }
}

interface RestartRequest {
  item: MediaItem;
  /** Null: wherever the film is by the time its new stream is ready to take over. */
  targetSeconds: number | null;
  /** A new stream even when that second is loaded (another sound track, a broken stream), landing on it exactly. */
  fresh: boolean;
  /** The film still plays meanwhile: nothing is said and nothing is laid over it. */
  quiet: boolean;
  /** Milliseconds to wait before asking. */
  delay: number;
}

const folderOf = (item: MediaItem): string => item.relative_path.slice(0, item.relative_path.lastIndexOf("/") + 1);

let viewerSequence = 0;

export class MediaViewer {
  private compatibleStreamId = randomId();
  private readonly root: HTMLElement;
  private readonly title: HTMLElement;
  private readonly body: HTMLElement;
  /** The body's frame: what the "what next" panel is laid over, so it covers what is visible and no more. */
  private readonly content: HTMLElement;
  private readonly compatibilityButton: HTMLButtonElement;
  private readonly compatibilityLabel: HTMLElement;
  private activeVideo: HTMLVideoElement | null = null;
  private activeFrame: HTMLElement | null = null;
  private freezeFrame: HTMLCanvasElement | null = null;
  private activeStage: HTMLElement | null = null;
  private compatibilityStatus: HTMLElement | null = null;
  private current: MediaItem | null = null;
  private videoMode: VideoMode = "original";
  private videoRevision = 0;
  private compatibleOffset = 0;
  private compatibleSource = "";
  private sourceRenewal: Promise<void> | null = null;
  /** The original file on the element, whose address is renewed when it runs out. */
  private originalSource: RenewedSource | null = null;
  private compatibleInfo: CompatibleInfo | null = null;
  private audioTrack = 0;
  /** The tracks chosen on this page, for the films that follow in the folder: also those of a shared account, which keeps none. */
  private remembered: { folder: string; tracks: Partial<RememberedTracks> } | null = null;
  private lastProgressSent = 0;
  /** Writes about what is played, one after another: "complete" has to arrive last. */
  private playbackWrites: Promise<void> = Promise.resolve();
  /** How many of them the server has not confirmed: a page that leaves takes them with it. */
  private unwritten = 0;
  /** The place a film was resumed from and then left for its beginning: kept until PLACE_KEPT_SECONDS of it are watched. */
  private placeKept: { seconds: number; listened: number } | null = null;
  private resumeNote: HTMLElement | null = null;
  private resumeNoteTimer = 0;
  private readonly plays: PlayCounter;
  private playbackState: PlaybackState | null = null;
  private frameRevealTimer = 0;
  private frameRevealGeneration = 0;
  private restartTimer = 0;
  private readonly recovery = new StreamRecovery();
  /** The stream broke off; what is loaded still plays (followInterruptedStream). */
  private streamInterrupted = false;
  private watched: HTMLVideoElement | null = null;
  /** A stream is taking over from one that ran out: the last picture stands for a moment, with no spinner over it. */
  private quietSwap = false;
  /** The element was paused to wait for its next stream, not by anybody's wish. */
  private holding = false;
  /** Where the film goes on once the stream being started gets there; the timeline shows it meanwhile. */
  private restartGoal: number | null = null;
  /** What stands over a film that stopped: why, and a button to go on. */
  private stopNote: HTMLElement | null = null;
  private forceH264Fallback = false;
  /** The compatibility stream loaded ahead through Media Source (stream-buffer.ts), when it is. */
  private streamBuffer: StreamBuffer | null = null;
  /** This film's stream was one Media Source could not take: plain src until another film opens. */
  private streamBufferRefused = false;
  private restartInFlight = false;
  private desiredVideoPlaying = false;
  private pendingRestart: RestartRequest | null = null;
  private suppressVideoErrors = false;
  private original: OriginalFilm = {};
  /** How many subtitle files lie beside the film that is played as it is. */
  private besides = 0;
  /** How this account moved the subtitles of the film `shiftsOf`, as the server said and as it did since. */
  private shifts: SubtitleShift[] = [];
  private shiftsOf = 0;
  private shiftSaving = 0;
  private readonly subtitles = new FilmSubtitles({
    frame: () => this.activeFrame,
    track: (index) => this.compatibleInfo?.subtitle_tracks.find((track) => track.index === index),
    source: () => this.compatibleSource,
    offset: () => this.compatibleOffset,
    position: () => this.activeVideo ? this.globalVideoTime(this.activeVideo) : 0,
    ask: (address, signal) => this.fetchFromFilm(address, signal),
    renew: () => this.renewCompatibleSource(),
    say: (state, message) => this.setCompatibilityStatus(state, message),
    ready: () => this.describeMode()
  });
  private releaseModal: (() => void) | null = null;
  /** The film on screen, for its keys and for the system's own buttons. */
  private film: FilmControls | null = null;
  private system: SystemMedia | null = null;
  private compatDeniedNote: string | null = null;
  private readonly upNext: UpNext;
  /** The listeners a stage's controls hang on it; a stage kept for the next episode sheds them. */
  private stageAbort: AbortController | null = null;
  /** Bumped by every open and every close, synchronously, before either waits. An open that finds this changed after its wait gives up. */
  private openIntent = 0;

  public constructor(
    private readonly session: SessionResponse,
    private readonly onVideoOpen?: () => void,
    /** A film was closed, and what was to be remembered of it is stored. */
    private readonly onVideoClosed?: () => void
  ) {
    this.plays = new PlayCounter(session.settings.playback_threshold_percent);
    const titleId = `viewer-title-${++viewerSequence}`;
    this.title = el("h2", { text: t("Podgląd"), attrs: { id: titleId } });
    this.body = el("div", { className: "viewer__body" });
    this.content = el("div", { className: "viewer__content" }, this.body);
    const close = el("button", { className: "icon-button", attrs: { type: "button", "aria-label": t("Zamknij podgląd") } }, icon("close"));
    close.addEventListener("click", () => void this.close());
    // On a phone the words go and the icons stay (styles/viewer.css): the name
    // has to be on the button itself then.
    const download = el("button", {
      className: "button button--secondary",
      attrs: { type: "button", "aria-label": t("Pobierz"), title: t("Pobierz") }
    }, icon("download"), el("span", { text: t("Pobierz") }));
    download.addEventListener("click", () => void this.download());
    download.classList.toggle("hidden", !this.canDownload());
    this.compatibilityLabel = el("span", { className: "button__label", text: t("Tryb zgodny") });
    this.compatibilityButton = el(
      "button",
      { className: "button button--secondary viewer__mode-button hidden", attrs: { type: "button" } },
      icon("volume"),
      this.compatibilityLabel
    );
    this.compatibilityButton.addEventListener("click", () => void this.toggleCompatibility());
    this.root = el(
      "div",
      { className: "viewer", attrs: { role: "dialog", "aria-modal": "true", "aria-hidden": "true", "aria-labelledby": titleId } },
      el("button", { className: "viewer__backdrop", attrs: { type: "button", tabindex: "-1", "aria-label": t("Zamknij") } }),
      el(
        "section",
        { className: "viewer__panel" },
        el("header", { className: "viewer__header" }, this.title, el("div", { className: "viewer__actions" }, this.compatibilityButton, download, close)),
        this.content
      )
    );
    this.root.querySelector(".viewer__backdrop")?.addEventListener("click", () => void this.close());
    this.upNext = new UpNext({
      root: this.root, content: this.content, stage: () => this.activeStage, open: (item) => void this.open(item),
      asks: () => this.session.preferences?.still_watching !== false
    });
    document.body.append(this.root);
  }

  /**
   * ``startSeconds`` resumes a film where it was left: where its card says, unless told
   * otherwise. Compatibility mode gets it as the stream's starting point (the server cuts
   * from there), while a natively played file seeks once its metadata is known.
   */
  public async open(item: MediaItem, startSeconds = (item.position_ms ?? 0) / 1000): Promise<void> {
    const intent = ++this.openIntent;
    if (item.media_kind === "video") this.onVideoOpen?.();
    this.upNext.dismiss();
    // Compatibility mode is a group right (it costs FFmpeg time on the server).
    const compatAllowed = canStreamCompat(this.session);
    const wantsCompat = item.media_kind === "video" && !originalExtensions.has(item.file_extension ?? "");
    const mode: VideoMode = wantsCompat && compatAllowed ? "compatible" : "original";
    // An episode that follows another in full screen stays in full screen: the browser leaves it the moment the stage is taken out of the page.
    const shown = this.activeStage;
    const keptStage = shown !== null && mode === "compatible" && this.videoMode === "compatible"
      && document.fullscreenElement === shown ? shown : null;
    await this.stopVideo(keptStage !== null);
    // Closed (or another title chosen) while the previous film was stopping.
    if (intent !== this.openIntent) return;
    this.compatibleStreamId = randomId();
    const revision = ++this.videoRevision;
    this.current = item;
    this.compatibleInfo = null;
    this.recovery.reset();
    this.forceH264Fallback = false;
    this.streamBufferRefused = false;
    this.audioTrack = 0;
    this.subtitles.chosen = -1;
    this.plays.restart();
    this.placeKept = null;
    this.title.textContent = item.media_kind === "video" ? fileTitle(item.title) : item.title;
    // The heading shows two lines of it at most (styles/viewer.css); the whole name is here.
    this.title.title = item.title;
    this.compatibilityButton.classList.toggle("hidden", item.media_kind !== "video" || !compatAllowed);
    this.compatibilityButton.disabled = false;
    this.compatibilityStatus = null;
    this.compatDeniedNote = null;
    this.root.classList.toggle("viewer--film", item.media_kind === "video");
    this.shapeWindow(item.video_width ?? 0, item.video_height ?? 0);
    this.root.setAttribute("aria-hidden", "false");
    document.documentElement.classList.add("has-open-viewer");
    // Modal: background inert, focus inside, Escape closes (after leaving fullscreen).
    this.releaseModal?.();
    this.releaseModal = openModal(this.root, { onEscape: () => void this.close() });
    const loading = el("div", { className: "viewer__loading", attrs: { role: "status" }, text: t("Przygotowywanie podglądu…") });
    if (keptStage && keptStage.isConnected) {
      // Emptied, not replaced: the element stays in the page, so full screen stays on.
      keptStage.className = "viewer__video-stage";
      keptStage.replaceChildren(loading);
    } else {
      this.body.replaceChildren(loading);
    }
    try {
      if (item.media_kind === "video") {
        if (wantsCompat && !compatAllowed) {
          this.compatDeniedNote = t("Ten format zwykle wymaga trybu zgodnego, który jest wyłączony dla Twojej grupy — odtwarzanie może się nie udać.");
        }
        // Never resume within the last stretch of a film: a request past the end
        // yields an empty stream, and three minutes left is not worth resuming.
        const duration = (item.duration_ms ?? 0) / 1000;
        const resume = duration > 0 ? Math.min(Math.max(0, startSeconds), Math.max(0, duration - 5)) : Math.max(0, startSeconds);
        const film = await this.prepare(item, mode, resume);
        if (!film) return;
        this.mountVideo(item, film.url, mode, film.start, true, film.seek, keptStage);
        if (resume >= RESUME_NOTE_FROM_SECONDS) this.showResumeNote(item, resume);
        return;
      }
      const transfer = await createFileTransfer(item.id, true);
      if (revision !== this.videoRevision) return;
      if (item.media_kind === "image") {
        this.body.replaceChildren(el("img", { className: "viewer__image", attrs: { src: transfer.url, alt: item.title } }));
        return;
      }
      if (textExtensions.has(item.file_extension ?? "") && (item.size_bytes ?? 0) <= 2 * 1024 * 1024) {
        const response = await fetch(transfer.url, { credentials: "same-origin" });
        if (!response.ok) throw new Error("preview failed");
        const text = decodeText(new Uint8Array(await response.arrayBuffer()));
        // The fetch and text read are slow for large files; if the viewer moved
        // on to another item meanwhile, this content must not overwrite it.
        if (revision !== this.videoRevision) return;
        this.body.replaceChildren(el("pre", { className: "viewer__text", text }));
        return;
      }
      this.body.replaceChildren(el("div", { className: "file-inspector" },
        icon(item.file_extension === "torrent" ? "magnet" : "file"),
        el("h3", { text: item.title }),
        el("p", { text: item.relative_path }),
        el("p", { text: `${(item.file_extension ?? t("plik")).toUpperCase()} · ${formatBytes(item.size_bytes)}` })
      ));
    } catch (error) {
      if (revision === this.videoRevision) {
        const reason = error instanceof ApiError ? ` ${error.message}` : "";
        this.body.replaceChildren(el("div", { className: "notice notice--error", attrs: { role: "alert" }, text: t("Nie udało się otworzyć podglądu.{reason}", { reason }) }));
      }
    }
  }

  public async close(): Promise<void> {
    const watched = this.current?.media_kind === "video";
    this.openIntent += 1;
    this.upNext.dismiss();
    this.root.setAttribute("aria-hidden", "true");
    document.documentElement.classList.remove("has-open-viewer");
    this.releaseModal?.();
    this.releaseModal = null;
    this.system?.release();
    this.system = null;
    this.body.replaceChildren();
    await this.stopVideo();
    if (watched) void this.playbackWrites.then(this.onVideoClosed);
  }

  public async destroy(): Promise<void> {
    await this.close();
    this.root.remove();
  }

  /** The window takes the film's own proportions, so the picture is as large as the screen allows (styles/viewer.css). */
  private shapeWindow(width: number, height: number): void {
    if (width > 0 && height > 0) this.root.style.setProperty("--film-ratio", String(Math.round((width / height) * 1000) / 1000));
    else this.root.style.removeProperty("--film-ratio");
  }

  private act(action: FilmAction): void {
    const film = this.film;
    const video = this.activeVideo;
    if (action === "next") {
      void this.playNext();
      return;
    }
    // Behind the panel with the next episode there is nothing left to pause or to wind.
    if (!film || !video || (this.upNext.open && action !== "fullscreen")) return;
    if (action === "toggle") film.toggle();
    else if (action === "back") film.seekBy(-10);
    else if (action === "forward") film.seekBy(10);
    else if (action === "louder") film.setVolume(Math.min(1, video.volume + 0.05));
    else if (action === "quieter") film.setVolume(Math.max(0, video.volume - 0.05));
    else if (action === "mute") film.toggleMute();
    else film.toggleFullscreen();
  }

  /** The next episode at once, without waiting for the end of this one. */
  private async playNext(): Promise<void> {
    const item = this.current;
    if (item?.media_kind !== "video") return;
    const data = await getUpNext(item.id, 1).catch(() => null);
    if (this.current !== item || this.root.getAttribute("aria-hidden") !== "false") return;
    if (data?.next) await this.open(data.next.item);
    else showToast(data ? t("Nie ma następnego odcinka.") : t("Nie udało się sprawdzić, co jest dalej."));
  }

  /**
   * ``startSeconds`` is where playback really begins and drives the timeline.
   * ``seekSeconds`` is the request that produces it, which for a copied stream is
   * a different number and must reach the server unchanged.
   */
  private mountVideo(
    item: MediaItem,
    source: string,
    mode: VideoMode,
    startSeconds: number,
    autoplay: boolean,
    seekSeconds: number = startSeconds,
    /** A stage that is full screen right now and stays (see open()); otherwise a new one is built. */
    keptStage: HTMLElement | null = null
  ): void {
    this.clearStopNote();
    this.clearResumeNote();
    this.quietSwap = false;
    this.holding = false;
    this.restartGoal = null;
    const video = el("video", { className: "viewer__video", attrs: { controls: mode === "original", playsinline: true } });
    const playbackState = new PlaybackState();
    this.playbackState = playbackState;
    this.videoMode = mode;
    this.compatibleOffset = mode === "compatible" ? Math.max(0, startSeconds) : 0;
    this.compatibleSource = mode === "compatible" ? source : "";
    if (mode === "compatible") {
      this.attachCompatibleStream(
        item,
        video,
        compatibleUrl(source, Math.max(0, seekSeconds), this.audioTrack, this.session.settings.compatibility_audio_profile, this.activeVideoProfile(), this.compatibleStreamId),
        (error) => this.streamFailed(item, video, startSeconds, error)
      );
    } else {
      this.originalSource = new RenewedSource(video, {
        address: (signal) => createFileTransfer(item.id, true, signal).then((transfer) => transfer.url),
        unplayable: () => this.originalUnplayable(item, video),
        // A file that was read and has no picture is only heard anywhere.
        pictureless: () => { if (!item.probe || item.video_codec) this.originalUnplayable(item, video); },
        refused: (error) => this.showStopNote(failureText(error, t("Nie udało się otworzyć podglądu.{reason}", { reason: "" }))),
        unreachable: () => this.showStopNote(t("Brak połączenia z serwerem. Próbuję ponownie…")),
        resumed: () => this.clearStopNote()
      });
      this.originalSource.start(source, startSeconds);
      const waits = this.rememberedFor(item, this.original.tracks ?? { audio: null, subtitles: null });
      void addSubtitlesBeside(video, this.original, waits, this.languages(), (track) => this.remember(item, { subtitles: track ? wordsOf(track) : { off: true } }), this.leaving(video))
        .then((count) => {
          this.besides = count;
          if (count > 0 && this.activeVideo === video && !this.compatDeniedNote) this.describeMode();
        })
        .catch(() => undefined);
    }
    video.preload = mode === "compatible" ? "auto" : "metadata";
    let storedVolume: string | null = null;
    try { storedVolume = localStorage.getItem("media-video-volume"); } catch { storedVolume = null; }
    video.volume = storedLevel(storedVolume, 0.9);
    // Whichever controls changed it, the browser's own included.
    video.addEventListener("volumechange", () => {
      try { localStorage.setItem("media-video-volume", String(video.volume)); } catch { /* pamięć przeglądarki może być niedostępna */ }
    });
    this.desiredVideoPlaying = autoplay;
    this.lastProgressSent = this.compatibleOffset;
    this.system ??= new SystemMedia({
      play: () => { if (!this.desiredVideoPlaying) this.film?.toggle(); },
      pause: () => { if (this.desiredVideoPlaying) this.film?.toggle(); },
      next: () => void this.playNext(),
      seekBy: (seconds) => this.film?.seekBy(seconds),
      seekTo: (seconds) => this.film?.seekTo(seconds)
    });
    this.system.describe({ title: fileTitle(item.title), artist: item.artist, album: item.album }, new URL(previewUrl(item.id, item.artwork_revision), window.location.href).href);
    const report = (): void => {
      this.system?.setPlaying(this.desiredVideoPlaying);
      this.system?.setPosition({
        duration: mode === "compatible" ? (item.duration_ms ?? 0) / 1000 : video.duration,
        playbackRate: video.playbackRate,
        currentTime: this.globalVideoTime(video)
      });
    };
    for (const name of ["playing", "pause", "ended", "seeked", "ratechange", "loadedmetadata"]) video.addEventListener(name, report);
    video.addEventListener("loadedmetadata", () => {
      if (this.activeVideo === video) this.shapeWindow(video.videoWidth, video.videoHeight);
    });
    const setVolume = (level: number): void => {
      video.volume = level;
      if (level > 0) video.muted = false;
    };
    this.film = {
      toggle: () => {
        if (video.paused) void video.play().catch(() => undefined);
        else video.pause();
      },
      seekBy: (seconds) => { video.currentTime = Math.max(0, video.currentTime + seconds); },
      seekTo: (seconds) => { video.currentTime = seconds; },
      setVolume,
      toggleMute: () => { video.muted = !video.muted; },
      toggleFullscreen: () => {
        const target = mode === "compatible" ? this.activeStage : video;
        if (document.fullscreenElement === target) void document.exitFullscreen().catch(() => undefined);
        else if (target) enterFullscreen(target, video);
      }
    };
    video.addEventListener("play", () => {
      if (!this.restartInFlight) this.desiredVideoPlaying = true;
      this.plays.go();
      if (!this.restartInFlight) this.playbackState?.show("play");
      this.followInterruptedStream(item, video);
    });
    video.addEventListener("playing", () => {
      this.plays.go();
      if (!this.freezeFrame) this.playbackState?.arrived();
    });
    video.addEventListener("pause", () => {
      this.plays.hold();
      // The browser pauses a film by itself when it breaks and when it ends; that is nobody's wish.
      if (this.restartInFlight || this.holding || video.error !== null || video.ended) return;
      this.desiredVideoPlaying = false;
      this.playbackState?.show("pause");
      this.saveProgress(item, video, 5);
    });
    video.addEventListener("waiting", () => {
      this.plays.hold();
      if (!this.quietSwap) this.playbackState?.show("loading", true);
      if (this.recovery.unanswered) this.showStopNote(t("Brak połączenia z serwerem. Próbuję ponownie…"));
      this.followInterruptedStream(item, video);
    });
    video.addEventListener("seeking", () => {
      this.plays.hold();
      if (!this.quietSwap) this.playbackState?.show("loading", true);
    });
    video.addEventListener("seeked", () => {
      if (!this.restartInFlight && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) this.playbackState?.arrived();
    });
    video.addEventListener("timeupdate", () => {
      this.countPlay(video, item);
      this.followInterruptedStream(item, video);
      this.saveProgress(item, video, PROGRESS_SECONDS);
    });
    video.addEventListener("ended", () => {
      this.countPlay(video, item);
      const duration = (item.duration_ms ?? 0) / 1000;
      const position = this.globalVideoTime(video);
      if (mode === "compatible" && position < duration - ENDING_SECONDS) {
        this.streamBroke(item, video, position);
        return;
      }
      this.desiredVideoPlaying = false;
      if (position >= duration - ENDING_SECONDS) {
        this.lastProgressSent = 0;
        this.record(item, "complete", 0);
      }
      const revision = this.videoRevision;
      void this.upNext.show(item, video, () => revision === this.videoRevision && this.activeVideo === video && this.activeStage !== null);
    });
    this.compatibilityStatus = el(
      "div",
      { className: `viewer__compatibility${mode === "compatible" || this.compatDeniedNote ? " is-ready" : ""}`, attrs: { role: "status" } },
      icon("info"),
      el("p", { text: this.compatDeniedNote ?? this.modeDescription(mode) })
    );
    this.activeVideo = video;
    video.addEventListener("error", () => {
      if (this.suppressVideoErrors || this.restartInFlight || this.videoMode !== "compatible" || this.activeVideo !== video) return;
      const position = this.globalVideoTime(video);
      if (video.error?.code === MediaError.MEDIA_ERR_NETWORK) {
        this.streamBroke(item, video, position);
        return;
      }
      this.decoderFailed(item, video, position);
    });
    this.updateCompatibilityButton();
    const frame = el("div", { className: "viewer__video-frame" }, video, playbackState.element);
    const reused = keptStage !== null && keptStage.isConnected && keptStage.parentElement === this.body;
    const stage = reused ? keptStage : el("div", { className: "viewer__video-stage" });
    // The controls of the film before hung their listeners on this element.
    this.stageAbort?.abort();
    this.stageAbort = new AbortController();
    stage.className = "viewer__video-stage";
    stage.replaceChildren(frame);
    this.activeStage = stage;
    this.activeFrame = frame;
    // The page is closed, or put away on a phone, which may never come back to it: the last moment there is.
    const leaving = (): void => {
      if (document.visibilityState === "hidden") this.saveProgress(item, video, 5, true);
    };
    restCursor(stage, this.stageAbort.signal);
    listenForFilmKeys(this.root, (action) => {
      this.act(action);
      stage.dispatchEvent(new Event("pointermove"));
    }, this.stageAbort.signal);
    window.addEventListener("pagehide", () => this.saveProgress(item, video, 5, true), { signal: this.stageAbort.signal });
    document.addEventListener("visibilitychange", leaving, { signal: this.stageAbort.signal });
    if (mode === "compatible") {
      window.addEventListener("online", () => this.reconnectNow(), { signal: this.stageAbort.signal });
      stage.append(filmControls(this.steered(item, video), item, video, stage, this.stageAbort.signal));
      const closeFullscreen = el("button", { className: "viewer__fullscreen-close icon-button", attrs: { type: "button", "aria-label": t("Zamknij pełny ekran") }, dataset: { navDown: FILM_BUTTON } }, icon("close"));
      closeFullscreen.addEventListener("click", () => void document.exitFullscreen().catch(() => undefined));
      stage.append(closeFullscreen);
    }
    // The stars under the picture, then the facts, then the note about how the
    // film is being delivered: the note explains the picture, so it reads last.
    const rating = ratingRow(item, this.session);
    if (rating) stage.append(rating);
    const details = technicalDetails(item);
    if (details) stage.append(details);
    stage.append(this.compatibilityStatus);
    // A kept stage is already in place — and must not be taken out and put back,
    // which is all it takes for the browser to leave full screen.
    if (!reused) this.body.replaceChildren(stage);
    else stage.classList.add("is-controls-visible");
    // Give the keyboard to the film, not to the dialog around it. Only if nothing inside the stage holds focus
    // already — a reader who tabbed somewhere keeps their place.
    if (!stage.contains(document.activeElement)) {
      const focusTarget = mode === "original"
        ? video
        : stage.querySelector<HTMLElement>(".player-control--primary");
      focusTarget?.focus({ preventScroll: true });
    }
    if (mode === "compatible" && this.subtitles.chosen >= 0) void this.subtitles.show(video);
    // On a television a film is the whole screen, while the press that opened it still allows that.
    if (autoplay && isTelevision() && !document.fullscreenElement) this.film.toggleFullscreen();
    if (autoplay) {
      // A browser that refuses autoplay leaves the button claiming the film is
      // running, and the next press would then try to pause a paused video.
      void video.play().catch(() => {
        if (this.activeVideo === video) this.desiredVideoPlaying = false;
      });
    }
  }

  /** What a film is mounted from: its address and where it begins there. Null when it is no longer wanted. */
  private async prepare(item: MediaItem, mode: VideoMode, seconds: number): Promise<{ url: string; seek: number; start: number } | null> {
    const revision = this.videoRevision;
    if (mode === "original") {
      const film = await createOriginalFilm(item.id);
      if (revision !== this.videoRevision) return null;
      this.original = film;
      this.besides = 0;
      return { url: film.transfer.url, seek: seconds, start: seconds };
    }
    const { transfer: { url }, tracks, shifts = [] } = await createStereoTransfer(item.id);
    if (revision !== this.videoRevision) return null;
    if (this.shiftsOf !== item.id) {
      this.shiftsOf = item.id;
      this.shifts = shifts;
    }
    const remembered = this.rememberedFor(item, tracks);
    const languages = this.languages();
    // Known before the film starts, so it starts with the right sound instead of starting twice.
    const [plan, info] = await Promise.all([
      this.resolveCompatiblePlan(url, seconds),
      !this.compatibleInfo && anythingToChoose(remembered, languages) ? this.readTracks(url) : null
    ]);
    if (revision !== this.videoRevision) return null;
    if (info) {
      this.compatibleInfo = info;
      ({ audio: this.audioTrack, subtitles: this.subtitles.chosen } = startingTracks(info, remembered, languages));
      this.subtitles.shift = shiftOf(this.shifts, this.subtitleTrack());
    }
    return { url, ...plan };
  }

  private async readTracks(source: string): Promise<CompatibleInfo | null> {
    try {
      const response = await fetch(compatibleInfoUrl(source), { credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(TRACKS_WAIT_MS) });
      return response.ok ? (await response.json()) as CompatibleInfo : null;
    } catch {
      return null;
    }
  }

  /** The next film of the folder starts the same: on this page at once, and wherever else the account watches it. */
  private remember(item: MediaItem, chosen: Partial<RememberedTracks>): void {
    const folder = folderOf(item);
    this.remembered = { folder, tracks: { ...(this.remembered?.folder === folder ? this.remembered.tracks : {}), ...chosen } };
    void rememberTracks(item.id, chosen).catch(() => undefined);
  }

  /** What this page remembers of the folder is newer than what the server said. */
  private rememberedFor(item: MediaItem, tracks: RememberedTracks): RememberedTracks {
    return this.remembered?.folder === folderOf(item) ? { ...tracks, ...this.remembered.tracks } : tracks;
  }

  private languages(): { audio: string; subtitles: string } {
    return this.session.preferences?.tracks ?? { audio: "", subtitles: "" };
  }

  /** Over when the element is emptied for another film or another mode. */
  private leaving(video: HTMLVideoElement): AbortSignal {
    const over = new AbortController();
    video.addEventListener("emptied", () => { if (!video.isConnected) over.abort(); });
    return over.signal;
  }

  private subtitleTrack(): CompatibleTrack | undefined {
    return this.compatibleInfo?.subtitle_tracks.find(({ index }) => index === this.subtitles.chosen);
  }

  private steered(item: MediaItem, video: HTMLVideoElement): SteeredFilm {
    return {
      position: () => this.globalVideoTime(video),
      goal: () => this.restartGoal,
      wanted: () => this.desiredVideoPlaying,
      want: (playing) => { this.desiredVideoPlaying = playing; },
      expecting: () => this.pendingRestart !== null,
      changing: () => this.restartInFlight,
      stopped: () => this.stopNote !== null,
      goTo: (seconds, how) => {
        this.recovery.reset();
        this.scheduleCompatibleRestart(item, seconds, how);
      },
      beginAgain: () => this.plays.restart(),
      sound: () => this.audioTrack,
      chooseSound: (track) => {
        this.audioTrack = track;
        this.scheduleCompatibleRestart(item, null, { fresh: true });
        this.setCompatibilityStatus("working", t("Zmiana ścieżki dźwiękowej…"));
        const chosen = this.compatibleInfo?.audio_tracks.find(({ index }) => index === track);
        if (chosen) this.remember(item, { audio: wordsOf(chosen) });
      },
      subtitles: () => this.subtitles.chosen,
      shift: () => this.subtitles.shift,
      shiftSubtitles: (seconds) => {
        const track = this.subtitleTrack();
        if (!track) return;
        const moved = { ...wordsOf(track), shift_ms: Math.round(seconds * 1000) };
        this.shifts = [...this.shifts.filter((one) => shiftOf([{ ...one, shift_ms: 1000 }], track) === 0), moved];
        this.subtitles.move(video, seconds);
        window.clearTimeout(this.shiftSaving);
        this.shiftSaving = window.setTimeout(() => void rememberShift(item.id, wordsOf(track), moved.shift_ms).catch(() => undefined), 800);
      },
      chooseSubtitles: (track) => {
        this.subtitles.chosen = track;
        this.subtitles.shift = shiftOf(this.shifts, this.subtitleTrack());
        void this.subtitles.show(video);
        const chosen = this.compatibleInfo?.subtitle_tracks.find(({ index }) => index === track);
        this.remember(item, { subtitles: chosen ? wordsOf(chosen) : { off: true } });
      },
      setVolume: (level) => this.film?.setVolume(level),
      info: () => this.compatibleInfo,
      learn: (info) => { this.compatibleInfo = info; },
      ask: (address) => this.fetchFromFilm(address),
      ready: () => this.describeMode(),
      steer: (controls) => { if (this.film) Object.assign(this.film, controls); }
    };
  }

  /** A new ticket for the film being watched; asked for once however many need it. */
  private renewCompatibleSource(): Promise<void> {
    const item = this.current;
    if (!item) return Promise.resolve();
    const revision = this.videoRevision;
    this.sourceRenewal ??= createStereoTransfer(item.id)
      .then(({ transfer }) => { if (revision === this.videoRevision) this.compatibleSource = transfer.url; })
      .finally(() => { this.sourceRenewal = null; });
    return this.sourceRenewal;
  }

  /** Something that belongs to the film, asked for with its ticket, and again with a new one when that has run out. */
  private async fetchFromFilm(address: (source: string) => string, signal?: AbortSignal): Promise<Response> {
    const ask = (): Promise<Response> => fetch(address(this.compatibleSource), {
      credentials: "same-origin", cache: "no-store", ...(signal ? { signal } : {})
    });
    const response = await ask();
    if (response.status !== 403) return response;
    await this.renewCompatibleSource();
    return ask();
  }

  /**
   * Ask which seek request to send and where the picture will actually begin. ``seek`` has to be replayed
   * verbatim, because asking the server for the resolved instant would step back to the previous index point and
   * desynchronise the timeline from the picture.
   */
  private async resolveCompatiblePlan(source: string, targetSeconds: number): Promise<{ seek: number; start: number }> {
    const fallback = { seek: targetSeconds, start: targetSeconds };
    if (targetSeconds <= 0) return { seek: 0, start: 0 };
    try {
      const response = await fetch(compatibleKeyframeUrl(source, targetSeconds, this.activeVideoProfile()), {
        credentials: "same-origin", signal: within(TICKET_MS)
      });
      if (!response.ok) return fallback;
      const payload = (await response.json()) as { seek_seconds?: number; start_seconds?: number };
      const seek = Number(payload.seek_seconds);
      const start = Number(payload.start_seconds);
      if (!Number.isFinite(seek) || !Number.isFinite(start) || seek < 0 || start < 0) return fallback;
      return { seek, start };
    } catch {
      return fallback;
    }
  }

  private scheduleCompatibleRestart(
    item: MediaItem,
    targetSeconds: number | null,
    { delay = 360, fresh = false, quiet = false }: Partial<Omit<RestartRequest, "item" | "targetSeconds">> = {}
  ): void {
    if (targetSeconds !== null && !Number.isFinite(targetSeconds)) return;
    // A jump asked for right after another sound track was chosen must not lose the track.
    this.pendingRestart = { item, targetSeconds, fresh: fresh || (this.pendingRestart?.fresh ?? false), quiet, delay };
    window.clearTimeout(this.restartTimer);
    if (!quiet) {
      window.clearTimeout(this.frameRevealTimer);
      this.frameRevealGeneration += 1;
      this.clearStopNote();
      this.activeStage?.classList.add("is-seeking", "is-controls-visible");
      this.playbackState?.show("loading", true);
      if (targetSeconds !== null) this.setCompatibilityStatus("working", t("Przewijanie do {time}…", { time: formatClock(targetSeconds) }), false);
    }
    if (this.restartInFlight) return;
    this.restartTimer = window.setTimeout(() => void this.restartCompatible(), delay);
  }

  /** The network is back: no need to sit out the rest of the wait. */
  private reconnectNow(): void {
    if (!this.pendingRestart || this.restartInFlight) return;
    window.clearTimeout(this.restartTimer);
    void this.restartCompatible();
  }

  /**
   * The rest of a stream whose connection broke is played before another one is asked for. A pause longer than the
   * web server's patience breaks every connection, and most of a minute is loaded by then: asked for at once, the
   * next stream would only be broken by the same pause.
   */
  private followInterruptedStream(item: MediaItem, video: HTMLVideoElement): void {
    if (!this.streamInterrupted || !this.desiredVideoPlaying || this.restartInFlight || this.pendingRestart || this.activeVideo !== video) return;
    const left = this.streamBuffer?.ahead() ?? 0;
    if (this.recovery.exhausted ? this.stillPlaying(video) : left > REFILL_SECONDS * Math.max(1, video.playbackRate)) return;
    this.streamBroke(item, video, this.globalVideoTime(video) + left);
  }

  /** Whether the film still runs on what is loaded; the last half a second of a broken stream never plays. */
  private stillPlaying(video: HTMLVideoElement): boolean {
    return !video.paused && video.readyState >= HTMLMediaElement.HAVE_FUTURE_DATA && (this.streamBuffer?.ahead() ?? 0) > 0.5;
  }

  /** The stream stopped before the end of the film. Another follows, unless they keep stopping there. */
  private streamBroke(item: MediaItem, video: HTMLVideoElement, position: number): void {
    const playing = this.stillPlaying(video);
    if (this.recovery.exhausted || !this.recovery.brokeAt(position)) {
      if (!playing) this.stopFilm(item, video, this.globalVideoTime(video), t("Film urwał się w tym miejscu."));
      return;
    }
    this.streamInterrupted = false;
    this.scheduleCompatibleRestart(item, playing ? null : this.globalVideoTime(video), { fresh: true, quiet: playing, delay: 0 });
  }

  /** The browser could not decode what came: H.264 next time, and the third failure in a minute is the last. */
  private decoderFailed(item: MediaItem, video: HTMLVideoElement, position: number): void {
    if (!this.recovery.decoderFailed(performance.now())) {
      this.stopFilm(item, video, position, t("Tej przeglądarce nie udaje się odtworzyć tego filmu."));
      return;
    }
    this.forceH264Fallback = true;
    this.scheduleCompatibleRestart(item, position, { fresh: true });
  }

  /**
   * No stream came: asked for again for as long as nobody answers, given up with a word when somebody did.
   * `goal` is the second the film was to go on from, null when that is wherever it is by then.
   */
  private streamFailed(item: MediaItem, video: HTMLVideoElement, goal: number | null, error: unknown): void {
    const status = error instanceof StreamRefused || error instanceof ApiError ? error.status : error instanceof TypeError || isAborted(error) ? null : 0;
    // 502 and 504 are the web server speaking for a service that does not answer (a restart).
    if (status === null || status === 502 || status === 504) {
      this.scheduleCompatibleRestart(item, goal, { fresh: true, quiet: true, delay: this.recovery.reconnectDelay() * 1000 });
      if (goal === null && this.stillPlaying(video)) return;
      this.holdPicture(video);
      this.playbackState?.show("loading", true);
      this.showStopNote(t("Brak połączenia z serwerem. Próbuję ponownie…"));
      return;
    }
    const position = goal ?? this.globalVideoTime(video);
    if (status === 0 && video.error !== null) {
      this.decoderFailed(item, video, position);
      return;
    }
    const limit = this.session.permissions?.max_concurrent_streams ?? 0;
    this.stopFilm(item, video, position, status === 429 && limit > 0
      ? tn(limit, {
          one: "Twoje konto może odtwarzać tylko jeden film naraz. Zamknij inny odtwarzacz i spróbuj ponownie.",
          few: "Twoje konto może odtwarzać najwyżej {count} filmy naraz. Zamknij inny odtwarzacz i spróbuj ponownie.",
          many: "Twoje konto może odtwarzać najwyżej {count} filmów naraz. Zamknij inny odtwarzacz i spróbuj ponownie."
        })
      : status === 503
        ? t("Serwer nie może teraz uruchomić tego filmu. Spróbuj ponownie za chwilę.")
        : failureText(error, t("Nie udało się uruchomić filmu od wybranego miejsca.")));
  }

  /** The film stands still for good: why, and the way on. */
  private stopFilm(item: MediaItem, video: HTMLVideoElement, position: number, reason: string): void {
    window.clearTimeout(this.restartTimer);
    this.pendingRestart = null;
    this.streamInterrupted = false;
    this.quietSwap = false;
    this.holding = true;
    this.restartGoal = null;
    this.playbackState?.hide();
    this.activeStage?.classList.remove("is-seeking");
    this.desiredVideoPlaying = false;
    video.pause();
    // The controls hold the position that was asked for until the new stream can play; this one never will,
    // so they have to let go of it (see compatibleControls) — or the timeline stays frozen on that second.
    video.dispatchEvent(new Event(SEEK_FAILED_EVENT));
    this.setCompatibilityStatus("error", reason);
    this.showStopNote(reason, () => {
      this.recovery.reset();
      this.desiredVideoPlaying = true;
      this.scheduleCompatibleRestart(item, position, { fresh: true, delay: 0 });
    });
  }

  /** A line over the picture, seen in full screen as well, with "try again" when there is something to press. */
  private showStopNote(text: string, retry?: () => void): void {
    this.clearStopNote();
    const again = retry
      ? el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("refresh"), el("span", { text: t("Spróbuj ponownie") }))
      : null;
    again?.addEventListener("click", () => retry?.());
    this.stopNote = el("div", { className: "viewer__note viewer__note--stopped", attrs: { role: "status" } }, el("p", { text }), again);
    this.activeFrame?.append(this.stopNote);
  }

  private clearStopNote(): void {
    this.stopNote?.remove();
    this.stopNote = null;
  }

  /** The last picture stands still while the next stream takes over the element. */
  private holdPicture(video: HTMLVideoElement): void {
    this.suppressVideoErrors = true;
    this.holding = true;
    this.captureFreezeFrame(video);
    this.subtitles.clear(video);
    video.pause();
  }

  private async restartCompatible(): Promise<void> {
    if (this.restartInFlight) return;
    const request = this.pendingRestart;
    const video = this.activeVideo;
    if (!request || !video || this.videoMode !== "compatible") return;
    // Already loaded ahead (or just behind): the element seeks inside it, with no new stream — ±10 s and short jumps are instant.
    const local = (request.targetSeconds ?? this.globalVideoTime(video)) - this.compatibleOffset;
    if (!request.fresh && local >= 0 && this.streamBuffer?.covers(local)) {
      this.pendingRestart = null;
      video.currentTime = local;
      if (this.holding) void this.subtitles.show(video);
      this.holding = false;
      this.removeFreezeFrame();
      this.playbackState?.hide();
      this.describeMode();
      this.activeStage?.classList.remove("is-seeking");
      if (this.desiredVideoPlaying && video.paused) void video.play().catch(() => undefined);
      return;
    }
    this.pendingRestart = null;
    this.restartInFlight = true;
    this.quietSwap = request.quiet && this.stillPlaying(video);
    if (!request.quiet) this.playbackState?.show("loading", true);
    const revision = this.videoRevision;
    this.desiredVideoPlaying = this.desiredVideoPlaying || !video.paused;
    let goal = request.targetSeconds;
    try {
      const { transfer } = await createStereoTransfer(request.item.id, within(TICKET_MS));
      if (revision !== this.videoRevision || this.activeVideo !== video) return;
      this.recovery.answered();
      const latest = this.pendingRestart ?? request;
      this.pendingRestart = null;
      const follows = latest.targetSeconds === null;
      const exact = request.fresh || latest.fresh;
      // A film that goes on from where it is keeps playing until its new stream is known; a jump stops it here.
      if (!follows) this.holdPicture(video);
      const duration = Math.max(0, (latest.item.duration_ms ?? 0) / 1000);
      const inside = (seconds: number): number => Math.max(0, Math.min(seconds, duration > 0 ? duration - 0.25 : seconds));
      goal = latest.targetSeconds;
      const plan = await this.resolveCompatiblePlan(transfer.url, inside(goal ?? this.globalVideoTime(video)));
      if (revision !== this.videoRevision || this.activeVideo !== video) return;
      if (follows) this.holdPicture(video);
      const landing = inside(goal ?? this.globalVideoTime(video));
      goal = landing;
      // The timeline follows where playback really starts; the stream request
      // carries the seek value that produces it.
      this.restartGoal = exact ? Math.max(landing, plan.start) : plan.start;
      this.compatibleOffset = plan.start;
      this.compatibleSource = transfer.url;
      await new Promise<void>((resolve, reject) => {
        let settled = false;
        const finish = (error?: Error): void => {
          if (settled) return;
          settled = true;
          window.clearTimeout(timeout);
          video.removeEventListener("canplay", ready);
          video.removeEventListener("error", failed);
          if (error) reject(error);
          else resolve();
        };
        const ready = (): void => finish();
        const failed = (): void => finish(new Error("compatible stream failed"));
        const timeout = window.setTimeout(() => {
          const silent = this.streamBuffer ? !this.streamBuffer.answered : video.readyState === 0;
          finish(silent ? new StreamRefused(null) : new Error("compatible stream timeout"));
        }, 20000);
        video.addEventListener("canplay", ready, { once: true });
        video.addEventListener("error", failed, { once: true });
        this.attachCompatibleStream(
          latest.item,
          video,
          compatibleUrl(transfer.url, plan.seek, this.audioTrack, this.session.settings.compatibility_audio_profile, this.activeVideoProfile(), this.compatibleStreamId),
          finish
        );
      });
      // A copied picture starts at a key frame before the goal: a film going on from its own second steps over the rest.
      const ahead = landing - plan.start;
      if (exact && ahead > 0.25 && await this.streamBuffer?.whenLoaded(ahead, 8000)) video.currentTime = ahead;
      if (revision !== this.videoRevision || this.activeVideo !== video) return;
      this.restartGoal = null;
      this.holding = false;
      this.clearStopNote();
      this.describeMode();
      this.revealAfterVideoFrame(video, revision);
      void this.subtitles.show(video);
      if (this.desiredVideoPlaying) {
        await video.play().catch(() => undefined);
        if (!this.desiredVideoPlaying) video.pause();
      }
    } catch (error) {
      // A jump asked for in the meantime is what matters now.
      if (revision === this.videoRevision && !this.pendingRestart) this.streamFailed(request.item, video, goal, error);
    } finally {
      this.suppressVideoErrors = false;
      this.restartInFlight = false;
      const queued = this.pendingRestart as RestartRequest | null;
      if (queued && revision === this.videoRevision) {
        this.restartTimer = window.setTimeout(() => void this.restartCompatible(), Math.max(180, queued.delay));
      } else if (revision === this.videoRevision) {
        this.activeStage?.classList.remove("is-seeking");
        // The new stream may have broken off already, and a film standing still raises no more events.
        this.followInterruptedStream(request.item, video);
      }
    }
  }

  private revealAfterVideoFrame(video: HTMLVideoElement, revision: number): void {
    const generation = ++this.frameRevealGeneration;
    window.clearTimeout(this.frameRevealTimer);
    const reveal = (): void => {
      if (generation !== this.frameRevealGeneration || revision !== this.videoRevision || this.activeVideo !== video) return;
      window.clearTimeout(this.frameRevealTimer);
      this.quietSwap = false;
      this.removeFreezeFrame();
      this.playbackState?.hide();
    };
    if (typeof video.requestVideoFrameCallback === "function") {
      let frames = 0;
      let firstFrameAt = 0;
      const stableFrame = (now: number): void => {
        if (generation !== this.frameRevealGeneration || revision !== this.videoRevision || this.activeVideo !== video) return;
        if (firstFrameAt === 0) firstFrameAt = now;
        frames += 1;
        // A paused film shows one new picture and no more.
        if (!this.desiredVideoPlaying || (frames >= 4 && now - firstFrameAt >= 180)) {
          reveal();
          return;
        }
        video.requestVideoFrameCallback(stableFrame);
      };
      video.requestVideoFrameCallback(stableFrame);
      this.frameRevealTimer = window.setTimeout(reveal, 5000);
      return;
    }
    window.requestAnimationFrame(reveal);
  }

  /** The file itself cannot be played here: compatibility mode takes over, or the viewer is told what is left. */
  private originalUnplayable(item: MediaItem, video: HTMLVideoElement): void {
    if (this.activeVideo !== video) return;
    if (item.media_kind === "video" && canStreamCompat(this.session)) {
      showToast(t("Ta przeglądarka nie odtwarza tego pliku wprost, więc włączam tryb zgodny."));
      void this.toggleCompatibility({ second: this.originalSource?.second ?? 0, playing: true });
      return;
    }
    const reason = t("Tej przeglądarce brakuje dekodera tego filmu.");
    this.showStopNote(this.canDownload() ? `${reason} ${t("Możesz go pobrać.")}` : reason);
  }

  /** `from`: where the film goes on in the other mode, and whether by itself; unless told, as it stands in this one. */
  private async toggleCompatibility(from?: { second: number; playing: boolean }): Promise<void> {
    const item = this.current;
    const video = this.activeVideo;
    if (!item || !video || item.media_kind !== "video") return;
    const revision = ++this.videoRevision;
    window.clearTimeout(this.restartTimer);
    this.pendingRestart = null;
    const nextMode: VideoMode = this.videoMode === "original" ? "compatible" : "original";
    const previousSource = this.compatibleSource;
    const previousStreamId = this.compatibleStreamId;
    if (nextMode === "compatible") this.compatibleStreamId = randomId();
    const { second: position, playing } = from ?? { second: this.globalVideoTime(video), playing: !video.paused };
    this.compatibilityButton.disabled = true;
    this.compatibilityLabel.textContent = t("Przełączanie…");
    try {
      const film = await this.prepare(item, nextMode, position);
      if (!film) return;
      this.suppressVideoErrors = true;
      this.captureFreezeFrame(video);
      this.releaseVideo(video);
      if (this.videoMode === "compatible") {
        await this.cancelCompatibleStream(previousSource, previousStreamId);
        if (revision !== this.videoRevision) return;
      }
      this.activeVideo = null;
      this.mountVideo(item, film.url, nextMode, film.start, playing, film.seek);
    } catch (error) {
      if (revision === this.videoRevision) this.setCompatibilityStatus("error", failureText(error, t("Nie udało się uruchomić wybranego trybu.")));
    } finally {
      this.suppressVideoErrors = false;
      if (revision === this.videoRevision) {
        this.compatibilityButton.disabled = false;
        this.updateCompatibilityButton();
      }
    }
  }

  /** The line under the film. In full screen it is out of sight, so what matters there is said over the picture. */
  private setCompatibilityStatus(state: "working" | "ready" | "error", message: string, everywhere = state !== "ready"): void {
    if (!this.compatibilityStatus) return;
    if (everywhere && document.fullscreenElement && !this.stopNote) showToast(message, state === "error" ? "error" : "info");
    this.compatibilityStatus.setAttribute("role", state === "error" ? "alert" : "status");
    this.compatibilityStatus.classList.remove("is-working", "is-ready", "is-error");
    this.compatibilityStatus.classList.add(`is-${state}`);
    const copy = this.compatibilityStatus.querySelector("p");
    if (copy) copy.textContent = message;
  }

  private describeMode(): void {
    this.setCompatibilityStatus("ready", this.modeDescription(this.videoMode, this.compatibleInfo));
  }

  private countPlay(video: HTMLVideoElement, item: MediaItem): void {
    if (this.plays.measure(video, item)) this.record(item, "start", this.globalVideoTime(video));
  }

  private record(item: MediaItem, event: "start" | "progress" | "complete", seconds: number, leaving = false): void {
    const write = (): Promise<void> => recordPlayback(item.id, event, seconds * 1000, leaving)
      .catch(() => undefined)
      .finally(() => { this.unwritten -= 1; });
    this.unwritten += 1;
    // A page that is going away has no time to wait for its turn.
    if (leaving) void write();
    else this.playbackWrites = this.playbackWrites.then(write);
    if (event !== "start") announcePlace(item, seconds * 1000);
  }

  /** Remembers where the film stands once it is `step` seconds away, either way, from what was remembered last. */
  private saveProgress(item: MediaItem, video: HTMLVideoElement, step: number, leaving = false): void {
    if (this.restartGoal !== null || video.ended || video.readyState === HTMLMediaElement.HAVE_NOTHING) return;
    const position = this.globalVideoTime(video);
    if (Math.abs(position - this.lastProgressSent) < step && !(leaving && this.unwritten > 0)) return;
    if (this.placeKept) {
      if (position < this.placeKept.seconds && this.plays.seconds - this.placeKept.listened < PLACE_KEPT_SECONDS) return;
      this.placeKept = null;
    }
    this.lastProgressSent = position;
    this.record(item, "progress", position, leaving);
  }

  /** "Resumed from 1:10:00", with the way back to the beginning, for as long as somebody may want it. */
  private showResumeNote(item: MediaItem, resumedAt: number): void {
    const video = this.activeVideo;
    if (!video) return;
    const restart = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("seek-back"), el("span", { text: t("Od początku") }));
    restart.addEventListener("click", () => {
      this.clearResumeNote();
      // Pressed by mistake, or for a look: the place is given up only for a film really watched anew. Until its
      // beginning comes the film goes on from where it is, and that is no reason to give it up either.
      this.lastProgressSent = this.globalVideoTime(video);
      this.placeKept = { seconds: this.lastProgressSent, listened: this.plays.seconds };
      if (this.videoMode === "compatible") this.scheduleCompatibleRestart(item, 0, { delay: 0 });
      else video.currentTime = 0;
      if (video.paused) void video.play().catch(() => undefined);
    });
    this.resumeNote = el("div", { className: "viewer__note viewer__note--resumed", attrs: { role: "status" } },
      el("p", { text: t("Wznowiono od {time}", { time: formatClock(resumedAt) }) }), restart);
    this.activeFrame?.append(this.resumeNote);
    this.resumeNoteTimer = window.setTimeout(() => this.clearResumeNote(), RESUME_NOTE_MS);
  }

  private clearResumeNote(): void {
    window.clearTimeout(this.resumeNoteTimer);
    if (this.resumeNote) dismiss(this.resumeNote);
    this.resumeNote = null;
  }

  private globalVideoTime(video: HTMLVideoElement): number {
    return (this.videoMode === "compatible" ? this.compatibleOffset : 0) + (video.currentTime || 0);
  }

  private updateCompatibilityButton(): void {
    const label = this.videoMode === "compatible" ? t("Odtwórz oryginał") : t("Tryb zgodny");
    this.compatibilityLabel.textContent = label;
    this.compatibilityButton.setAttribute("aria-label", label);
    this.compatibilityButton.title = label;
  }

  private modeDescription(mode: VideoMode, info: CompatibleInfo | null = null): string {
    if (mode === "original") {
      return this.besides > 0
        ? t("Odtwarzany jest oryginalny plik. Napisy z pliku obok filmu włączysz w menu odtwarzacza.")
        : t("Odtwarzany jest oryginalny plik. Jeżeli film ma obraz, ale nie ma dźwięku, przełącz na tryb zgodny.");
    }
    const videoCopy = this.activeVideoProfile() === "native_copy" && ["hevc", "h265", "h264", "avc1", "av1", "av01", "vp9", "vp09"].includes(info?.video_codec ?? "")
      ? t("Obraz jest przesyłany bez ponownego kodowania.")
      : t("Obraz jest dekodowany sprzętowo i kodowany na bieżąco.");
    const audioCopy = {
      stereo_low: t("Dźwięk jest miksowany do AAC stereo 128 kb/s."),
      stereo_standard: t("Dźwięk jest miksowany do AAC stereo 192 kb/s."),
      stereo_high: t("Dźwięk jest miksowany do AAC stereo 320 kb/s."),
      surround_aac: t("Układ kanałów źródłowych jest zachowywany w wielokanałowym AAC do 512 kb/s (tryb eksperymentalny).")
    }[this.session.settings.compatibility_audio_profile]
      ?? t("Dźwięk jest miksowany do AAC stereo.");
    return `${videoCopy} ${audioCopy}`;
  }

  private activeVideoProfile(): string {
    return this.forceH264Fallback ? "h264_fallback" : this.session.settings.compatibility_video_profile;
  }

  private captureFreezeFrame(video: HTMLVideoElement): void {
    if (!this.activeFrame || video.videoWidth < 1 || video.videoHeight < 1) return;
    this.removeFreezeFrame();
    const scale = Math.min(1, 1280 / video.videoWidth);
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
    const context = canvas.getContext("2d");
    if (!context) return;
    try {
      context.drawImage(video, 0, 0, canvas.width, canvas.height);
    } catch {
      return;
    }
    canvas.className = "viewer__freeze-frame";
    this.activeFrame.append(canvas);
    this.freezeFrame = canvas;
  }

  private removeFreezeFrame(): void {
    this.freezeFrame?.remove();
    this.freezeFrame = null;
  }

  private releaseVideo(video: HTMLVideoElement): void {
    this.subtitles.clear(video);
    this.streamBuffer?.destroy();
    this.streamBuffer = null;
    this.originalSource?.stop();
    this.originalSource = null;
    video.pause();
    video.removeAttribute("src");
    video.load();
  }

  /**
   * A compatibility stream onto the element: through Media Source with the administrator's lead
   * (stream-buffer.ts), or — no lead set, no Media Source, or a stream whose codecs it refused — as a plain src,
   * as before.
   */
  private attachCompatibleStream(item: MediaItem, video: HTMLVideoElement, url: string, failed: (error: Error) => void): void {
    this.streamBuffer?.destroy();
    this.streamBuffer = null;
    this.streamInterrupted = false;
    // A new source takes the speed back to the default one.
    video.defaultPlaybackRate = video.playbackRate;
    const ahead = this.session.settings.video_buffer_seconds ?? 60;
    if (ahead <= 0 || this.streamBufferRefused || !StreamBuffer.supported()) {
      this.playPlain(item, video, url);
      return;
    }
    const buffer = new StreamBuffer(video, url, {
      ahead,
      onUnsupported: () => {
        if (this.streamBuffer !== buffer || this.activeVideo !== video) return;
        buffer.destroy();
        this.streamBuffer = null;
        this.streamBufferRefused = true;
        this.playPlain(item, video, url);
      },
      onRefused: (status) => {
        if (this.streamBuffer === buffer && this.activeVideo === video) failed(new StreamRefused(status));
      },
      onInterrupted: () => {
        if (this.streamBuffer !== buffer || this.activeVideo !== video) return;
        this.streamInterrupted = true;
        this.followInterruptedStream(item, video);
      }
    });
    this.streamBuffer = buffer;
    buffer.attach();
  }

  private playPlain(item: MediaItem, video: HTMLVideoElement, url: string): void {
    video.src = url;
    if (this.watched === video) return;
    this.watched = video;
    const watch = new StreamWatch(() => video);
    for (const name of ["play", "seeking", "loadedmetadata"]) video.addEventListener(name, () => watch.fed());
    video.addEventListener("timeupdate", () => watch.feeds());
    const look = (): void => {
      if (this.activeVideo !== video) return;
      if (this.desiredVideoPlaying && !this.restartInFlight && !this.pendingRestart && !video.paused && !video.ended && video.error === null) {
        if (!watch.stands) watch.reset();
        if (video.buffered.length > 0) watch.feeds();
        if (watch.lost()) this.streamBroke(item, video, this.globalVideoTime(video));
      } else {
        watch.fed();
      }
      watch.remember();
      window.setTimeout(look, LOOK_MS);
    };
    window.setTimeout(look, LOOK_MS);
  }

  private async cancelCompatibleStream(source = this.compatibleSource, streamId = this.compatibleStreamId): Promise<void> {
    if (!source || !streamId) return;
    try {
      await fetch(compatibleCancelUrl(source, streamId), { method: "DELETE", credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(4000) });
    } catch {
      // A closed page or an already-ended stream needs no further client recovery.
    }
  }

  /**
   * @param keepFullscreen the stage stays on screen for the film that follows
   *   (open() empties and refills it), so full screen is not given up here
   */
  private async stopVideo(keepFullscreen = false): Promise<void> {
    this.stageAbort?.abort();
    this.film = null;
    window.clearTimeout(this.restartTimer);
    this.playbackState?.hide();
    window.clearTimeout(this.frameRevealTimer);
    this.frameRevealGeneration += 1;
    this.pendingRestart = null;
    this.restartInFlight = false;
    this.videoRevision += 1;
    const previousSource = this.compatibleSource;
    const previousStreamId = this.compatibleStreamId;
    const previousMode = this.videoMode;
    const previousVideo = this.activeVideo;
    if (previousVideo && this.current) this.saveProgress(this.current, previousVideo, 5);
    if (!keepFullscreen && document.fullscreenElement === this.activeStage) void document.exitFullscreen().catch(() => undefined);
    this.suppressVideoErrors = true;
    if (previousVideo) this.releaseVideo(previousVideo);
    this.suppressVideoErrors = false;
    this.activeVideo = null;
    this.activeStage = null;
    this.activeFrame = null;
    this.playbackState = null;
    this.removeFreezeFrame();
    this.clearStopNote();
    this.clearResumeNote();
    this.streamInterrupted = false;
    this.compatibleSource = "";
    this.compatibleOffset = 0;
    if (previousMode === "compatible") await this.cancelCompatibleStream(previousSource, previousStreamId);
  }

  private async download(): Promise<void> {
    if (!this.current || !this.canDownload()) return;
    try {
      await saveFile((await createFileTransfer(this.current.id, false)).url);
    } catch (error) {
      showToast(failureText(error, t("Nie udało się przygotować pobierania.")), "error");
    }
  }

  private canDownload(): boolean {
    return can(this.session, "can_download_file");
  }
}
