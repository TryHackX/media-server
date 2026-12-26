import { ApiError, createFileTransfer, failureText, previewUrl, recordPlayback, updateRating } from "./api";
import { t } from "./i18n";
import { bindSystemControls, describeTrack, reportPlaybackPosition, reportPlaying } from "./media-session";
import { can } from "./permissions";
import { QUEUE_RENDER_LIMIT, type QueueDirection } from "./player/contracts";
import { PlayerDock } from "./player/dock";
import { QueuePanel } from "./player/queue-panel";
import { VisualizerPanel } from "./player/visualizer-panel";
import { cycleRepeat, mergeQueueItems, nextTrackIndex, nextUnplayedIndex, resolveQueueDisplay, resumePoint, shuffleFor, storedLevel, trimQueueItems, type PlaybackPoint, type RepeatMode, type ShuffleMode } from "./player-state";
import { PlayerTabs } from "./player-tabs";
import { playSource, type QueueWindow } from "./queue-loaders";
import { QueueSync } from "./queue-sync";
import { randomId } from "./random-id";
import { ratingPicker } from "./rating";
import { showToast } from "./toast";
import {
  defaultUserPreferences,
  type MediaItem,
  type PlaybackQueueDevice,
  type QueueDisplay,
  type QueuePage,
  type QueueSourceState,
  type SessionResponse
} from "./types";

type EditHandler = (item: MediaItem) => void;
type CollectionHandler = (item: MediaItem) => void;

/**
 * One visited track. The absolute position is what makes "previous" work after a
 * random jump: the jump replaces the whole loaded window, so the earlier track is
 * usually no longer in `queue` and can only be found again by its position in the
 * full listing.
 */
interface HistoryEntry {
  id: number;
  offset: number;
  /** Ordering the offset belongs to; a re-shuffle invalidates positions, not tracks. */
  generation: number;
  /** Kept so a remembered track can be replayed even when its position is stale. */
  item?: MediaItem;
}

/**
 * Where the queue came from, kept so a page reload can rebuild the loaders.
 *
 * Without it a restored session had a window of tracks but no way to fetch more,
 * so "random over the whole library" degenerated into random inside that window.
 *
 * One type, not two: this is also exactly what travels to the server and back
 * when a device stores its queue or hands it to another one. Two definitions of
 * the same five values would drift the first time one of them gained a field.
 */
export type QueueSource = QueueSourceState;

interface StoredPlayerState {
  version: 1;
  queue: MediaItem[];
  index: number;
  offset: number;
  total: number;
  position: number;
  playing: boolean;
  shuffleMode: ShuffleMode;
  repeat: RepeatMode;
  /** Older builds stored bare ids; both shapes are accepted on restore. */
  playbackHistory: Array<number | HistoryEntry>;
  playbackCounted?: boolean;
  listenedSeconds?: number;
  context?: string;
  source?: QueueSource;
  /** Tracks this ordering has already played, so a reload does not deal them again. */
  played?: number[];
  /** When this snapshot was written (Date.now()), to tell it from an older progress record. */
  savedAt?: number;
}

/**
 * The part of the state that changes while a track plays.
 *
 * Written every few seconds of playback instead of the whole snapshot, which
 * carries up to 400 tracks (~550 bytes each) and used to be serialised and
 * stored every 2.5 s — 90 to 220 KB a time, to move one number. The snapshot is
 * written when the queue or the track changes; `resumePoint` joins the two on
 * restore.
 */
interface StoredProgress {
  version: 1;
  mediaItemId: number;
  position: number;
  playing: boolean;
  listenedSeconds: number;
  playbackCounted: boolean;
  savedAt: number;
}

const QUEUE_MEMORY_LIMIT = QUEUE_RENDER_LIMIT * 5;

/** The waits between attempts to reach a track again while the network or the server is away, in ms. */
const RETRY_AFTER = [2000, 5000, 15000, 30000];
/** For how long the player waits before it takes the silence for an answer. */
const RETRY_FOR = 600_000;
/** A pause shorter than this between a press and the sound needs no explaining. */
const BUSY_AFTER = 300;

/**
 * Whether an audio element's volume is the page's to set. On an iPhone it is
 * not: `volume` is read-only there and stays 1 — the keys on the side of the
 * phone are the only volume it has.
 */
function elementVolumeSettable(): boolean {
  try {
    const probe = document.createElement("audio");
    probe.volume = 0.5;
    return probe.volume === 0.5;
  } catch {
    return true;
  }
}

/**
 * The player: what is playing, what comes next, and what is remembered of it.
 *
 * One instance lives for the life of the tab (shared/shell.ts) and outlives
 * every page. It owns the audio element, the queue and its paging, the play
 * history, the saved state and the account's record of plays — and nothing that
 * is drawn. The three things that are drawn are its surfaces, each a file of its
 * own under shared/player/: the dock, the queue panel and the visualizer panel.
 * They are told what changed and report what was pressed
 * (shared/player/contracts.ts); this class is what they report to.
 */
export class AudioPlayer {
  private readonly audio = new Audio();
  private readonly elementVolume = elementVolumeSettable();
  private readonly dock: PlayerDock;
  private readonly queuePanel: QueuePanel;
  private readonly visualizer: VisualizerPanel;
  /**
   * The queue, told to the server, so another device can see it and take it
   * over. A guest has no account to hang a device on, so it stays local.
   */
  private readonly queueSync: QueueSync | null;
  private readonly tabs: PlayerTabs;
  private queue: MediaItem[] = [];
  private index = -1;
  private activeItem: MediaItem | null = null;
  private activeAbsoluteIndex = -1;
  private queueOffset = 0;
  private queueTotal = 0;
  private playbackStartedItemId = -1;
  private listeningItemId = -1;
  private listenedSeconds = 0;
  private playbackTick = 0;
  private playbackHistory: HistoryEntry[] = [];
  /** Tracks rewound past, replayed in order before the next random pick. */
  private playbackFuture: HistoryEntry[] = [];
  /** Bumped whenever the queue ordering is replaced (new folder, new shuffle seed). */
  private queueGeneration = 0;
  private queueSource: QueueSource | null = null;
  private playbackWrites: Promise<void> = Promise.resolve();
  private shuffleWithinQueue = localStorage.getItem("media-shuffle-within-queue") === "true";
  /** The way to the rest of the listing the window was cut from; null for a queue that is held whole. */
  private windows: QueueWindow | null = null;
  private pendingPages: Record<QueueDirection, Promise<number> | null> = { before: null, after: null };
  /** The shuffle the listener chose; `shuffle()` is what it means for the queue that plays. */
  private shuffleMode: ShuffleMode = "current";
  /**
   * Every track the current ordering has started, by id.
   *
   * Shuffle used to pick each next track at random from the whole list — with
   * replacement. Over a favourites list of a few hundred songs that is the
   * birthday problem: a repeat within the first twenty picks more often than
   * not, while other songs never came up at all. The order is now walked as the
   * permutation it is, and this set is what keeps one pass from dealing a song
   * twice (the track picked to start the pass, a list that changed underneath).
   */
  private shufflePlayed = new Set<number>();
  private repeat: RepeatMode = "off";
  private lastProgressSent = 0;
  private loadRevision = 0;
  /**
   * Whether the listener wants sound, as opposed to whether the element makes
   * any. The two part company while a track is on its way to the element, and
   * when its stream dies: the element is silent, but nobody asked it to be.
   */
  private desiredPlaying = false;
  /** The track the element plays from, or whose ticket is on its way (`ticketPending`); -1 when it has neither. */
  private streamItemId = -1;
  private ticketPending = false;
  /** The element was just stopped to make room for the next track; its `pause` event is not the listener's. */
  private changingTrack = false;
  /** Where the track starts once the element knows it. */
  private startAt = 0;
  /** Attempts to reach the current track again while the network or the server is away. */
  private retryAttempt = 0;
  private retryingSince = 0;
  private retryTimer = 0;
  /** Sound is coming out; between a press and that moment the dock says it is working on it. */
  private sounding = false;
  private busyTimer = 0;
  // Tracks skipped in a row because they would not play; reset by any playback.
  private unplayableInARow = 0;
  /** When the current track last got a fresh ticket after failing. */
  private lastStreamRetry = { itemId: -1, at: 0 };
  /**
   * Volume and mute, once the visualizer has routed the audio through Web Audio: a gain after
   * the analyser. Set on the element, they reached the analyser too, so every visualizer saw the
   * music only as loud as the slider — at 30 % an AVS preset reading getspec() got a third of
   * what Winamp, which took its data before the volume, handed it, and on mute nothing at all.
   */
  private volumeGain: GainNode | null = null;
  private volumeLevel = 0.8;
  private volumeMuted = false;
  private collectionHandler: CollectionHandler | null = null;
  private onEdit: EditHandler | null;
  private readonly restoration: Promise<void>;
  private resumption: Promise<void> = Promise.resolve();
  private stateWriteAt = 0;
  /** The visualizer's audio graph. Once it exists, every sound the element makes passes through it. */
  private audioContext: AudioContext | null = null;

  public constructor(
    private readonly session: SessionResponse,
    onEdit?: EditHandler
  ) {
    this.onEdit = onEdit ?? null;
    this.queueSync = session.user.is_guest
      ? null
      : new QueueSync((toDevice) => this.yieldPlayback(toDevice));
    this.tabs = new PlayerTabs({
      isPlaying: () => this.desiredPlaying,
      silence: () => {
        this.pause();
        this.queueSync?.hush();
      }
    });
    this.audio.preload = "metadata";
    this.volumeLevel = storedLevel(localStorage.getItem("media-volume"), 0.8);

    const surfaces = (): HTMLElement[] => this.playerSurfaces();
    this.dock = new PlayerDock(session, {
      playPause: () => this.togglePlayback(),
      previous: () => this.goBack(),
      next: () => this.advance("pressed"),
      seek: (fraction) => {
        if (!this.streamReady()) this.startAt = fraction * Math.max(0, (this.current()?.duration_ms ?? 0) / 1000);
        else if (Number.isFinite(this.audio.duration)) this.audio.currentTime = fraction * this.audio.duration;
      },
      setShuffle: (mode) => {
        this.shuffleMode = mode;
        this.showShuffle();
        void this.redeal(true).catch(() => {
          // The queue stayed as it was, and so does what is said about it.
          this.shuffleMode = this.queueSource?.shuffleMode ?? mode;
          this.showShuffle();
          this.dock.flashStatus(t("Nie udało się zmienić losowania."));
        });
      },
      cycleRepeat: () => {
        this.repeat = cycleRepeat(this.repeat);
        this.dock.setRepeat(this.repeat);
        // Part of the snapshot, which is no longer rewritten every few seconds.
        this.persistState();
      },
      setVolume: (level) => {
        this.volumeLevel = level;
        if (this.volumeLevel > 0) this.volumeMuted = false;
        localStorage.setItem("media-volume", String(level));
        this.applyVolume();
      },
      toggleMute: () => {
        this.volumeMuted = !this.volumeMuted;
        this.applyVolume();
      },
      toggleFavorite: () => void this.toggleFavorite(),
      edit: () => {
        const item = this.current();
        if (item && this.onEdit) this.onEdit(item);
      },
      download: () => void this.downloadCurrent(),
      toggleVisualizer: () => void this.visualizer.toggle(),
      toggleQueue: () => this.queuePanel.toggle(),
      surfaces
    });
    this.dock.setEditable(this.onEdit !== null);
    this.queuePanel = new QueuePanel({
      items: () => this.queue,
      index: () => this.index,
      offset: () => this.queueOffset,
      total: () => this.queueTotal,
      hasBefore: () => this.hasMore("before"),
      hasAfter: () => this.hasMore("after"),
      columns: () => this.queueColumns(),
      collector: () => (this.collectionHandler && this.can("can_create_collections") ? this.collectionHandler : null),
      playAt: (index) => {
        this.index = index;
        this.playbackFuture = [];
        void this.loadCurrent(true);
      },
      loadPage: (direction) => this.loadPage(direction),
      takeOver: (device) => this.takeOver(device),
      toggleShuffleWithinQueue: () => {
        this.shuffleWithinQueue = !this.shuffleWithinQueue;
        localStorage.setItem("media-shuffle-within-queue", String(this.shuffleWithinQueue));
        this.showShuffle();
      },
      surfaces
    }, this.queueSync);
    this.visualizer = new VisualizerPanel({
      session,
      audio: this.audio,
      adoptGraph: (context, gain) => {
        this.audioContext = context;
        this.volumeGain = gain;
        this.applyVolume();
      },
      contextStateChanged: () => {
        if (!this.audio.paused || this.desiredPlaying) this.resumeAudioContext();
      },
      availabilityChanged: (available) => this.dock.setVisualizerAvailable(available),
      surfaces
    });
    this.applyVolume();
    this.showShuffle();
    this.dock.setRepeat(this.repeat);
    document.body.append(this.dock.root, this.queuePanel.backdrop, this.queuePanel.element, this.visualizer.backdrop, this.visualizer.element);
    this.bindEvents();
    this.restoration = this.restoreState();
  }

  /**
   * What the queue rows show, resolved for the queue that is actually loaded.
   *
   * The account's choice is the base — it is your queue. A playlist may override
   * either half of it, and then every listener sees what its author chose: the
   * selection is the point of a playlist, and "these are the three I keep coming
   * back to" is part of what is being said. `inherit`, the default, leaves that
   * half to the account, so an untouched playlist looks exactly as it did.
   */
  private queueColumns(): QueueDisplay {
    const account = { ...defaultUserPreferences.queue, ...(this.session.preferences?.queue ?? {}) };
    const source = this.queueSource;
    const list = source?.kind === "collection"
      ? { rating: source.queueRating, favorite: source.queueFavorite }
      : {};
    return { ...resolveQueueDisplay(account, list), ownerName: source?.ownerName ?? "" };
  }

  /** Rebuild the queue rows after the account's display choices changed. */
  public refreshQueueColumns(): void {
    this.queuePanel.render(false);
  }

  /** What was stored is in place; its track is still on its way. */
  public ready(): Promise<void> {
    return this.restoration;
  }

  /** The stored track is where it was left, and sounds if it did. */
  public resumed(): Promise<void> {
    return this.resumption;
  }

  public hasQueue(): boolean {
    return this.queue.length > 0;
  }

  public pause(): void {
    this.audio.pause();
    this.dropIntent();
  }

  public setEditHandler(handler: EditHandler | null): void {
    this.onEdit = handler;
    this.dock.setEditable(handler !== null);
  }

  public setCollectionHandler(handler: CollectionHandler | null): void {
    this.collectionHandler = handler;
    this.queuePanel.render(false);
  }

  public nextQueueShuffle(kind: QueueSource["kind"]): { mode: ShuffleMode; seed: string } {
    return { mode: shuffleFor(kind, this.shuffleMode), seed: randomId() };
  }

  private shuffle(): ShuffleMode {
    return shuffleFor(this.queueSource?.kind ?? null, this.shuffleMode);
  }

  public currentItem(): MediaItem | null {
    return this.current();
  }

  public isPlaying(): boolean {
    return this.desiredPlaying;
  }

  public playPrepared(): void {
    if (this.current()) this.requestPlay();
  }

  /**
   * Show one visualizer whether or not the panel offers it — the administrator's
   * "preview" beside each one in the settings.
   */
  public previewVisualizer(id: string): Promise<void> {
    return this.visualizer.preview(id);
  }

  /**
   * ``position.resumeSeconds`` starts the first track where it was left, which is
   * what the start page's "continue" shelf hands over. Later tracks in the queue
   * begin at zero as usual.
   */
  public async setQueue(
    items: MediaItem[],
    startId?: number,
    autoplay = true,
    position?: Pick<QueuePage, "offset" | "total"> & { context?: string; resumeSeconds?: number }
  ): Promise<void> {
    // Captured before the queue is replaced: the track the element already holds,
    // or is being given — or the one still waited for, and its second.
    const heldId = this.streamItemId === this.current()?.id && this.audio.error === null && !this.audio.ended
      ? this.streamItemId
      : -1;
    const awaited = { id: this.streamItemId === -1 ? this.current()?.id : undefined, at: this.startAt };
    if (autoplay) this.tabs.play();
    this.setQueueWindows(null);
    this.queue = items.filter((item) => item.media_kind === "audio");
    this.activeItem = null;
    this.activeAbsoluteIndex = -1;
    // A new queue is a new ordering: positions recorded so far stop being valid
    // (the tracks themselves stay reachable). The rewind trail starts over.
    this.queueGeneration += 1;
    this.playbackFuture = [];
    this.shufflePlayed = new Set();
    // A new queue is not the old source any more. Callers that know where it
    // came from say so right after (setQueueSource); one that does not used to
    // inherit the previous playlist, and a reload rebuilt that list's loaders
    // under a queue of different tracks.
    this.queueSource = null;
    this.dock.setSource(null);
    this.queuePanel.setNotice(null);
    this.queueOffset = Math.max(0, position?.offset ?? 0);
    this.queueTotal = Math.max(this.queue.length, position?.total ?? this.queue.length);
    this.queuePanel.context = position?.context?.trim() || t("Bieżąca kolejka");
    this.index = Math.max(0, startId ? this.queue.findIndex((item) => item.id === startId) : 0);
    if (this.queue.length === 0) {
      this.index = -1;
      return;
    }
    this.dock.show();
    this.queuePanel.render(true);
    this.persistState();
    // The same track at the head of a new order — shuffle switched on or off, the
    // list re-drawn around what is playing — keeps going where it is. Reloading
    // it sent the song back to 0:00 on every press of shuffle, and a second press
    // during that reload read the player as paused and left it that way. Only
    // when no position was asked for: taking a queue over from another device
    // names its own second, and that must win.
    const lead = this.queue[this.index];
    if (lead && heldId === lead.id && position?.resumeSeconds === undefined) {
      this.activeItem = lead;
      this.activeAbsoluteIndex = this.queueOffset + this.index;
      this.shufflePlayed.add(lead.id);
      if (autoplay && !this.desiredPlaying) this.requestPlay();
      return;
    }
    await this.loadCurrent(autoplay, Math.max(0, position?.resumeSeconds ?? (lead && awaited.id === lead.id ? awaited.at : 0)));
  }

  /** How the rest of the listing is reached (shared/queue-loaders.ts); null when the queue is all there is. */
  public setQueueWindows(windows: QueueWindow | null): void {
    this.windows = windows;
    this.pendingPages = { before: null, after: null };
    if (windows) this.queuePanel.render(false);
  }

  public hasQueueWindows(): boolean {
    return this.windows !== null;
  }

  private hasMore(direction: QueueDirection): boolean {
    if (!this.windows) return false;
    return direction === "before" ? this.queueOffset > 0 : this.queueOffset + this.queue.length < this.queueTotal;
  }

  /** Record where this queue came from, so a reload can find the rest of it. */
  public setQueueSource(source: QueueSource | null): void {
    this.queueSource = source;
    this.dock.setSource(source);
    this.showShuffle();
    this.persistState();
    // The source also carries a playlist's display rules, so the rows have to
    // repaint: without this, they keep the previous list's columns.
    this.queuePanel.render(false);
  }

  public queueSourceInfo(): QueueSource | null {
    return this.queueSource;
  }

  /** The same listing again under the shuffle that holds now: around the track that plays, or from its start for another pass. */
  private async redeal(aroundCurrent: boolean): Promise<void> {
    if (!this.queueSource) {
      this.persistState();
      return;
    }
    await playSource(this, { ...this.queueSource, shuffleMode: this.shuffle(), shuffleSeed: randomId() }, {
      start: aroundCurrent ? this.current() : null,
      autoplay: aroundCurrent ? this.desiredPlaying : true,
      context: this.queuePanel.context
    });
  }

  /** Where the current track is, in seconds — for rebuilding a queue in place. */
  public playbackPosition(): number {
    return this.streamReady() && Number.isFinite(this.audio.currentTime) ? this.audio.currentTime : this.startAt;
  }

  /** The element knows the current track; until then its clock and its length are another track's. */
  private streamReady(): boolean {
    return !this.ticketPending && this.startAt === 0 && this.streamItemId === this.current()?.id;
  }

  /** What the queue says it is ("Folder: …", "Playlista: …"), for a rebuild. */
  public queueContextLabel(): string {
    return this.queuePanel.context;
  }

  /**
   * Apply a change made elsewhere (rating, favourite, edited tags) to every copy
   * of the track the player holds, and repaint what shows it.
   *
   * The queue keeps its own objects, so without this a star given on a card or a
   * tag edited in the dialog stayed invisible in the open queue until it was
   * rebuilt from the server.
   */
  public applyItemUpdate(update: Partial<MediaItem> & { id: number }): void {
    const targets = [
      ...this.queue.filter((item) => item.id === update.id),
      ...(this.activeItem?.id === update.id ? [this.activeItem] : [])
    ];
    if (targets.length === 0) return;
    const wasFavorite = this.current()?.id === update.id ? this.current()?.favorite === true : false;
    for (const target of targets) Object.assign(target, update);
    const current = this.current();
    if (current?.id === update.id) {
      this.renderRating(current, !wasFavorite && current.favorite);
      this.dock.updateTrack(current, previewUrl(current.id) + "&revision=" + Date.now());
      this.describeToSystem(current, String(Date.now()));
    }
    this.queuePanel.repaintRow(update.id);
    // The stored queue carries the track too, and is written only on changes now.
    this.persistState();
  }

  private current(): MediaItem | null {
    return this.index >= 0 ? this.queue[this.index] ?? this.activeItem : this.activeItem;
  }

  /** The system's "now playing" (shared/media-session.ts), with the cover the dock shows. */
  private describeToSystem(item: MediaItem, revision = String(item.id)): void {
    describeTrack(item, new URL(`${previewUrl(item.id)}&revision=${revision}`, window.location.href).href);
  }

  private reportPosition(): void {
    if (this.streamReady()) reportPlaybackPosition(this.audio);
  }

  /** The shuffle mode, on the dock's button and on the queue panel's switch. */
  private showShuffle(): void {
    this.dock.setShuffle(this.shuffle());
    this.queuePanel.setShuffleWithinQueue(this.queueSource || this.shuffle() === "off" ? null : this.shuffleWithinQueue);
  }

  /**
   * Play — from the button, the keyboard or the system's media keys.
   *
   * With the visualizer's audio graph awake: this runs inside the user's
   * gesture, which is when Safari agrees to resume it. While the track is on its
   * way to the element the wish is enough, and a track the element does not hold
   * — its ticket failed, its stream died — is asked for again.
   */
  private requestPlay(): void {
    const item = this.current();
    if (!item) return;
    this.resumeAudioContext();
    this.desiredPlaying = true;
    this.tabs.play();
    this.updatePlayState();
    if (this.ticketPending) return;
    if (this.streamItemId !== item.id || this.audio.error !== null) {
      this.stopRetrying();
      void this.attachStream(item, this.playbackPosition());
      return;
    }
    this.startElement();
  }

  private togglePlayback(): void {
    if (this.desiredPlaying) this.pause();
    else this.requestPlay();
  }

  private startElement(): void {
    void this.audio.play().catch((error: unknown) => {
      // A page just opened may not make a sound before the first press; a source that failed says so itself.
      if (error instanceof DOMException && error.name === "NotAllowedError") this.dropIntent();
    });
  }

  /** Nobody waits for sound any more: whatever was still being tried for it stops. */
  private dropIntent(): void {
    const waited = this.retryTimer !== 0;
    this.stopRetrying();
    this.desiredPlaying = false;
    if (waited) this.dock.setStatus(null);
    this.updatePlayState();
  }

  /**
   * Wake the visualizer's audio graph.
   *
   * Once the visualizer has routed the element through Web Audio, every sound
   * passes through this context, and a context that is not running is silence
   * while the dock says "playing". iOS leaves exactly that behind after an
   * interruption — a call, Siri, another app's audio, the lock screen: the
   * context goes "interrupted" or "suspended" and the element carries on. It was
   * resumed once, when the visualizer first opened, and never again. Safari
   * resumes only inside a user gesture or once the interruption is over, so this
   * runs on both: every play press, every play event and every state change.
   */
  private resumeAudioContext(): void {
    const context = this.audioContext;
    if (!context || context.state === "running" || context.state === "closed") return;
    void context.resume().catch(() => undefined);
  }

  private bindEvents(): void {
    this.audio.addEventListener("play", () => {
      this.desiredPlaying = true;
      if (!this.tabs.leads()) this.tabs.play();
      this.queuePanel.setNotice(null);
      this.resumeAudioContext();
      this.updatePlayState();
      this.persistProgress();
      const entry = this.currentHistoryEntry();
      if (entry) {
        if (this.playbackHistory.at(-1)?.id !== entry.id) this.playbackHistory.push(entry);
        if (this.playbackHistory.length > 200) this.playbackHistory.splice(0, this.playbackHistory.length - 200);
      }
      this.playbackTick = performance.now();
    });
    this.audio.addEventListener("pause", () => {
      this.sounding = false;
      this.playbackTick = 0;
      // The element also stops at a track's end and over a stream that died.
      // Neither is a decision to stop listening, and nor is a change of track.
      if (this.audio.error === null && !this.changingTrack && !this.audio.ended) this.dropIntent();
      else this.updatePlayState();
      this.changingTrack = false;
      this.persistProgress();
      this.saveProgress(5);
    });
    this.audio.addEventListener("error", () => this.handleStreamError());
    this.audio.addEventListener("playing", () => {
      this.sounding = true;
      this.playbackTick = performance.now();
      this.unplayableInARow = 0;
      this.resumeAudioContext();
      this.showBusy();
    });
    // Back on the network: the wait for the current track ends now, not at its next turn.
    window.addEventListener("online", () => {
      const item = this.current();
      if (this.retryTimer !== 0 && item) void this.attachStream(item, this.startAt);
    });
    // Back from the lock screen or another app with the music still "playing":
    // the moment to find out whether the graph went quiet in the meantime.
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible" && !this.audio.paused) this.resumeAudioContext();
    });
    this.audio.addEventListener("waiting", () => {
      this.sounding = false;
      this.playbackTick = 0;
      this.showBusy();
    });
    this.audio.addEventListener("seeking", () => { this.playbackTick = 0; });
    this.audio.addEventListener("loadedmetadata", () => this.streamOpened());
    for (const name of ["loadedmetadata", "durationchange", "seeked", "ratechange"]) {
      this.audio.addEventListener(name, () => this.reportPosition());
    }
    this.audio.addEventListener("timeupdate", () => {
      if (!this.streamReady()) return;
      this.captureListenedTime();
      this.dock.setProgress(this.audio.currentTime, this.audio.duration || 0);
      this.saveProgress(20);
      if (performance.now() - this.stateWriteAt >= 2500) this.persistProgress();
    });
    this.audio.addEventListener("ended", () => {
      const item = this.current();
      if (item) {
        this.captureListenedTime();
        this.qualifyPlayback(item);
        this.listeningItemId = -1;
        // In the background: writes are chained in order, so this "complete" still
        // lands before the next track's "start" — but the next track no longer waits
        // behind every earlier write. Over a slow link that was a gap between songs,
        // and one hung request stopped the music altogether.
        void this.record(item.id, "complete").catch(() => undefined);
      }
      this.advance("end");
    });
    document.addEventListener("keydown", (event) => {
      // Escape closes the open panels first: it must work even while focus sits on
      // the control that opened them (which the form-field guard below skips), and
      // in fullscreen the first press only leaves fullscreen.
      if (event.key === "Escape") {
        const queueOpen = this.queuePanel.isOpen();
        const visualizerOpen = this.visualizer.isOpen();
        if (!queueOpen && !visualizerOpen) return;
        if (document.fullscreenElement) {
          void document.exitFullscreen().catch(() => undefined);
          return;
        }
        event.preventDefault();
        // The queue panel is modal and answers Escape itself (openModal); this is
        // the visualizer's, and the queue's should a dialog above it have gone.
        if (queueOpen) this.queuePanel.setOpen(false);
        if (visualizerOpen) this.visualizer.setOpen(false);
        return;
      }
      if (event.code !== "Space" || event.defaultPrevented) return;
      // Space belongs to whatever has focus when that thing answers to it: a
      // control, a link, a film with its own player, anything editable. It used
      // to be checked against form fields and buttons only, so Space on a focused
      // film paused the film and started the music behind it at the same time.
      const target = event.target;
      if (target instanceof HTMLElement && (target.isContentEditable || target.closest(
        "input, textarea, select, button, a[href], [role='button'], [role='slider'], [role='menuitem'], video, audio"
      ))) return;
      // An open dialog owns the keyboard — the film viewer, the tag editor — except
      // the player's own surfaces, where Space toggling the music is exactly right.
      const modal = document.querySelector<HTMLElement>('[aria-modal="true"]:not([aria-hidden="true"])');
      if (modal && !this.playerSurfaces().includes(modal)) return;
      if (this.current()) {
        event.preventDefault();
        this.togglePlayback();
      }
    });
    window.addEventListener("pagehide", () => {
      this.persistState();
      this.saveProgress(5, true);
      // The tab is going away, and a plain fetch would go with it. This is the
      // save the other device reads to see where this one stopped.
      if (this.tabs.leads()) void this.queueSync?.flush(true);
    });
    bindSystemControls(this.audio, {
      play: () => this.requestPlay(),
      pause: () => this.pause(),
      previous: () => this.goBack(),
      next: () => this.advance("pressed")
    });
  }

  private record(itemId: number, event: "start" | "progress" | "complete", positionMs = 0): Promise<void> {
    this.playbackWrites = this.playbackWrites
      .catch(() => undefined)
      .then(() => recordPlayback(itemId, event, positionMs));
    return this.playbackWrites;
  }

  /** Remembers where the recording stands once it is `step` seconds away, either way, from what was remembered last. */
  private saveProgress(step: number, leaving = false): void {
    const item = this.current();
    const position = this.audio.currentTime;
    // While a track is being changed the element still stands at the second of the one before.
    if (!item || !this.streamReady() || this.audio.ended || Math.abs(position - this.lastProgressSent) < step) return;
    this.lastProgressSent = position;
    if (leaving) void recordPlayback(item.id, "progress", position * 1000, true).catch(() => undefined);
    else void this.record(item.id, "progress", position * 1000);
  }

  private captureListenedTime(): void {
    const now = performance.now();
    if (this.playbackTick > 0 && !this.audio.paused && !this.audio.seeking && this.audio.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
      this.listenedSeconds += Math.min(1, Math.max(0, (now - this.playbackTick) / 1000));
      const item = this.current();
      if (item) this.qualifyPlayback(item);
    }
    this.playbackTick = !this.audio.paused && !this.audio.seeking ? now : 0;
  }

  private qualifyPlayback(item: MediaItem): void {
    if (this.playbackStartedItemId === item.id) return;
    const itemDuration = Math.max(0, (item.duration_ms ?? 0) / 1000);
    const duration = itemDuration > 0
      ? itemDuration
      : Number.isFinite(this.audio.duration) && this.audio.duration > 0 ? this.audio.duration : 0;
    if (duration <= 0) return;
    const percent = Math.max(1, Math.min(100, Number(this.session.settings.playback_threshold_percent) || 15));
    if (this.listenedSeconds + 0.05 < duration * percent / 100) return;
    this.playbackStartedItemId = item.id;
    void this.record(item.id, "start", this.audio.currentTime * 1000);
  }

  private async loadCurrent(autoplay: boolean, resumeSeconds = 0): Promise<void> {
    const item = this.current();
    if (!item) return;
    if (this.index >= 0) {
      this.activeItem = item;
      this.activeAbsoluteIndex = this.queueOffset + this.index;
    }
    this.shufflePlayed.add(item.id);
    this.stopRetrying();
    this.desiredPlaying = autoplay;
    if (autoplay) this.tabs.play();
    this.changingTrack = !this.audio.paused;
    this.audio.pause();
    if (this.listeningItemId !== item.id) {
      this.listeningItemId = item.id;
      this.listenedSeconds = 0;
      this.playbackStartedItemId = -1;
    }
    this.playbackTick = 0;
    this.lastProgressSent = 0;
    this.visualizer.announce([item.title, item.artist].filter(Boolean).join(" — "));
    this.dock.showTrack(item, previewUrl(item.id) + "&revision=" + item.id);
    this.renderRating(item);
    this.queuePanel.markCurrent();
    // Whoever shows this track elsewhere (a card of the library) marks it as the one playing.
    document.dispatchEvent(new CustomEvent("media:track-changed", { detail: { id: item.id } }));
    if (this.queuePanel.isOpen()) {
      window.requestAnimationFrame(() => this.queuePanel.scrollToCurrent("smooth"));
    }
    this.dock.setProgress(resumeSeconds, Math.max(0, (item.duration_ms ?? 0) / 1000));
    this.updatePlayState();
    if (!await this.attachStream(item, resumeSeconds)) return;
    this.describeToSystem(item);
    this.persistState();
    if (this.index >= this.queue.length - 3) void this.loadPage("after");
  }

  /**
   * Give the element the track's stream, to start from `position`; false when a
   * newer request took over or the ticket did not come.
   *
   * Whether it plays is read when the element is ready, not when this began: a
   * press of play or pause in between counts.
   */
  private async attachStream(item: MediaItem, position: number): Promise<boolean> {
    const revision = ++this.loadRevision;
    window.clearTimeout(this.retryTimer);
    this.retryTimer = 0;
    this.startAt = Math.max(0, position);
    this.streamItemId = item.id;
    this.ticketPending = true;
    this.sounding = false;
    this.showBusy();
    let url: string;
    try {
      url = (await createFileTransfer(item.id, true)).url;
    } catch (error) {
      if (revision !== this.loadRevision) return false;
      this.ticketPending = false;
      this.streamItemId = -1;
      if (!(error instanceof ApiError) || error.status >= 500) this.retryLater(item, !(error instanceof ApiError));
      else if ([403, 404, 422].includes(error.status)) this.passUnplayable(item);
      else {
        // Signed out, asked too often, a check that was not answered: said, and left to the listener.
        this.dropIntent();
        this.dock.setStatus(failureText(error, t("Nie udało się przygotować utworu")));
      }
      return false;
    }
    if (revision !== this.loadRevision) return false;
    this.ticketPending = false;
    // load() also drops a `pause` that has not been told yet.
    this.changingTrack = false;
    this.audio.src = url;
    this.audio.load();
    return true;
  }

  /** The element knows the track it was given: to the second it is to start from, and on. */
  private streamOpened(): void {
    if (this.ticketPending) return;
    this.stopRetrying();
    this.dock.setStatus(null);
    if (this.startAt > 0 && Number.isFinite(this.audio.duration)) {
      this.audio.currentTime = Math.min(this.startAt, Math.max(0, this.audio.duration - 0.1));
    }
    this.startAt = 0;
    if (this.desiredPlaying) this.startElement();
  }

  /**
   * The element gave up on the current track.
   *
   * Usually its ticket ran out in a long pause (it lives a quarter of an hour),
   * and a fresh one carries on from the same second. The same failure right
   * after that is a file this browser cannot play — or, when the element blames
   * the network, a connection that has to come back first. The error code alone
   * cannot tell an expired ticket from a bad file: both read "source not supported".
   */
  private handleStreamError(): void {
    const item = this.current();
    if (!item || this.ticketPending || this.streamItemId !== item.id) return;
    this.sounding = false;
    const position = this.startAt > 0 ? this.startAt : this.audio.currentTime;
    const now = performance.now();
    if (this.lastStreamRetry.itemId !== item.id || now - this.lastStreamRetry.at >= 60_000) {
      this.lastStreamRetry = { itemId: item.id, at: now };
      void this.attachStream(item, position);
      return;
    }
    if (navigator.onLine === false || this.audio.error?.code === MediaError.MEDIA_ERR_NETWORK) {
      this.startAt = position;
      this.streamItemId = -1;
      this.retryLater(item, true);
      return;
    }
    this.passUnplayable(item);
  }

  /** The network or the server is away: the track is asked for again until it answers, or the listener stops waiting. */
  private retryLater(item: MediaItem, offline: boolean): void {
    const now = performance.now();
    if (this.retryingSince === 0) this.retryingSince = now;
    if (!this.desiredPlaying || now - this.retryingSince > RETRY_FOR) {
      this.dropIntent();
      this.dock.setStatus(t("Nie udało się przygotować utworu"));
      return;
    }
    this.dock.setStatus(offline ? t("Brak sieci, czekam na połączenie") : t("Serwer nie odpowiada, próbuję dalej"));
    const wait = RETRY_AFTER[Math.min(this.retryAttempt, RETRY_AFTER.length - 1)];
    this.retryAttempt += 1;
    this.retryTimer = window.setTimeout(() => void this.attachStream(item, this.startAt), wait);
  }

  private stopRetrying(): void {
    window.clearTimeout(this.retryTimer);
    this.retryTimer = 0;
    this.retryAttempt = 0;
    this.retryingSince = 0;
  }

  /** A file that will not play: said, and passed over. */
  private passUnplayable(item: MediaItem): void {
    this.unplayableInARow += 1;
    // A handful in a row is no longer a bad file, it is a server that is down or
    // a library this browser cannot read; skipping on would race through it all.
    if (this.unplayableInARow >= 5) {
      this.pause();
      this.dock.setStatus(t("Kilka utworów z rzędu nie dało się odtworzyć — odtwarzanie zatrzymane."));
      return;
    }
    if (!this.desiredPlaying) {
      this.dock.setStatus(t("Nie udało się przygotować utworu"));
      return;
    }
    this.dock.setStatus(t("Nie udało się odtworzyć „{title}” — przechodzę dalej.", { title: item.title }));
    this.advance("unplayable");
  }

  /**
   * Move on: asked to, at the end of a track, or past one that will not play.
   * The next part of the queue can fail to load; that must leave a message, not
   * an unhandled rejection and a silent player.
   */
  private advance(reason: "pressed" | "end" | "unplayable"): void {
    void this.next(reason).catch(() => {
      const failure = t("Nie udało się wczytać następnego utworu.");
      if (reason === "pressed") {
        this.dock.flashStatus(failure);
        return;
      }
      this.dropIntent();
      this.dock.setStatus(failure);
    });
  }

  private goBack(): void {
    void this.previous().catch(() => this.dock.flashStatus(t("Nie udało się wczytać poprzedniego utworu.")));
  }

  /** The dock's sign that a track is on its way, once the wait is long enough to notice. */
  private showBusy(): void {
    const busy = this.desiredPlaying && !this.sounding;
    if (busy === (this.busyTimer !== 0)) return;
    window.clearTimeout(this.busyTimer);
    this.busyTimer = busy ? window.setTimeout(() => this.dock.setBusy(true), BUSY_AFTER) : 0;
    if (!busy) this.dock.setBusy(false);
  }

  private storageKey(): string {
    return `media-player-state-v1:${this.session.user.id}`;
  }

  private progressKey(): string {
    return `media-player-progress-v1:${this.session.user.id}`;
  }

  /**
   * The whole snapshot — the window of tracks, history, modes, source. Written
   * when one of those changes (a new queue, a new track, a mode, a page of
   * tracks), never on the clock; the clock writes `persistProgress`.
   */
  private persistState(): void {
    const item = this.current();
    if (!item || !this.tabs.leads()) return;
    const limit = 400;
    // Scrolled away from in a long queue, the track that plays is not in the window: it is stored alone, at its place.
    const start = this.index < 0 ? 0 : Math.max(0, Math.min(this.index - 160, this.queue.length - limit));
    const state: StoredPlayerState = {
      version: 1,
      queue: this.index < 0 ? [item] : this.queue.slice(start, start + limit),
      index: this.index < 0 ? 0 : this.index - start,
      offset: this.index < 0 ? Math.max(0, this.activeAbsoluteIndex) : this.queueOffset + start,
      total: this.queueTotal,
      position: this.playbackPosition(),
      playing: this.desiredPlaying,
      shuffleMode: this.shuffleMode,
      repeat: this.repeat,
      // Track objects are dropped here: 200 of them would dwarf the stored queue,
      // and after a reload the ordering is new anyway.
      playbackHistory: this.playbackHistory
        .slice(-200)
        .map(({ id, offset, generation }) => ({ id, offset, generation })),
      playbackCounted: this.playbackStartedItemId === this.current()?.id,
      listenedSeconds: this.listenedSeconds,
      context: this.queuePanel.context,
      ...(this.queueSource ? { source: this.queueSource } : {}),
      played: [...this.shufflePlayed].slice(-1000),
      savedAt: Date.now()
    };
    try {
      localStorage.setItem(this.storageKey(), JSON.stringify(state));
      this.stateWriteAt = performance.now();
    } catch { /* pamięć przeglądarki może być niedostępna */ }
    this.pushQueueSync();
  }

  /**
   * Where the track is — a couple of hundred bytes, every few seconds of playback
   * and on play and pause. The snapshot used to be rewritten for this.
   */
  private persistProgress(): void {
    const item = this.current();
    if (!item || !this.tabs.leads()) return;
    const progress: StoredProgress = {
      version: 1,
      mediaItemId: item.id,
      position: this.playbackPosition(),
      playing: this.desiredPlaying,
      listenedSeconds: this.listenedSeconds,
      playbackCounted: this.playbackStartedItemId === item.id,
      savedAt: Date.now()
    };
    try {
      localStorage.setItem(this.progressKey(), JSON.stringify(progress));
      this.stateWriteAt = performance.now();
    } catch { /* pamięć przeglądarki może być niedostępna */ }
    this.pushQueueSync();
  }

  private pushQueueSync(): void {
    // The same state, told to the server on its own rhythm: local storage
    // restores this browser, the server is what lets another device see it.
    this.queueSync?.push({
      source: this.queueSource,
      offset: Math.max(0, this.index < 0 ? this.activeAbsoluteIndex : this.queueOffset + this.index),
      total: this.queueTotal,
      mediaItemId: this.current()?.id ?? null,
      positionMs: Math.round(this.playbackPosition() * 1000),
      isPlaying: this.desiredPlaying,
      repeat: this.repeat,
      context: this.queuePanel.context
    });
  }

  /**
   * Another device took this queue over.
   *
   * "Hand playback over" has to mean the music stops here, otherwise it is
   * copying, not handing. The queue says which device has it now — a player that
   * pauses itself with no explanation looks broken.
   */
  private yieldPlayback(toDevice: string): void {
    if (!this.desiredPlaying) return;
    this.pause();
    this.queuePanel.setNotice(t("Odtwarzanie przejęte przez: {device}", { device: toDevice }));
  }

  /**
   * Continue here what another device was playing.
   *
   * The state is claimed from the server rather than read from the row on
   * screen: the listing is a few seconds old, and what gets rebuilt should be
   * what the other device had at the moment somebody pressed the button. False
   * when it could not be done; the queue panel says so.
   */
  private async takeOver(device: PlaybackQueueDevice): Promise<boolean> {
    const sync = this.queueSync;
    if (!sync) return false;
    try {
      const claimed = await sync.claim(device.device_id);
      const source = claimed.source;
      if (!source) throw new Error("queue without a source");
      this.shuffleMode = source.shuffleMode;
      const outcome = await playSource(this, source, {
        startId: claimed.media_item_id,
        offset: claimed.offset,
        resumeSeconds: claimed.position_ms / 1000,
        context: claimed.context || t("Przejęta kolejka")
      });
      if (outcome === "empty") throw new Error("empty queue");
      if (outcome === "superseded") return true;
      this.repeat = claimed.repeat;
      this.dock.setRepeat(this.repeat);
      this.persistState();
      return true;
    } catch {
      return false;
    }
  }

  /**
   * Put back what the last visit left: the queue, the modes, the second.
   *
   * Resolves as soon as the stored state is in place — which is all the shell
   * waits for before it draws the page. The restored track's stream ticket is
   * fetched after that, in the background; the first paint after F5 used to wait
   * for it.
   */
  private async restoreState(): Promise<void> {
    let state: StoredPlayerState | null = null;
    try {
      state = JSON.parse(localStorage.getItem(this.storageKey()) ?? "null") as StoredPlayerState | null;
    } catch { state = null; }
    if (!state || state.version !== 1 || !Array.isArray(state.queue) || state.queue.length === 0) return;
    let progress: (Partial<StoredProgress> & Record<string, unknown>) | null = null;
    try {
      progress = JSON.parse(localStorage.getItem(this.progressKey()) ?? "null") as typeof progress;
    } catch { progress = null; }
    this.queue = state.queue.filter((item) => item?.media_kind === "audio");
    if (this.queue.length === 0) return;
    this.index = Math.min(this.queue.length - 1, Math.max(0, Number(state.index) || 0));
    this.queueOffset = Math.max(0, Number(state.offset) || 0);
    this.queueTotal = Math.max(this.queue.length, Number(state.total) || this.queue.length);
    this.shuffleMode = state.shuffleMode ?? "current";
    this.repeat = state.repeat ?? "off";
    // Until the shell gives the rest of the listing back (restoreQueueWindows),
    // playback works inside the restored window only.
    this.queueSource = state.source && typeof state.source.id === "number" ? state.source : null;
    this.dock.setSource(this.queueSource);
    // A state written by an older build holds bare ids; they still let "previous"
    // work inside the loaded window, just not across a random jump.
    this.playbackHistory = Array.isArray(state.playbackHistory)
      ? state.playbackHistory
          .slice(-200)
          .map((entry) => (typeof entry === "number" ? { id: entry, offset: -1, generation: -1 } : entry))
          .filter((entry): entry is HistoryEntry => typeof entry?.id === "number")
          // Positions belong to the ordering of the session that stored them.
          .map((entry) => ({ ...entry, generation: -1 }))
      : [];
    this.queuePanel.context = state.context?.trim() || t("Przywrócona kolejka");
    // The ordering survives a reload (the source keeps its seed), so what it
    // already dealt has to survive with it.
    this.shufflePlayed = new Set(
      Array.isArray(state.played) ? state.played.filter((id): id is number => Number.isSafeInteger(id)) : []
    );
    this.listeningItemId = this.queue[this.index]?.id ?? -1;
    const point = resumePoint(
      { ...state, currentId: this.listeningItemId >= 0 ? this.listeningItemId : null },
      progress && typeof progress === "object" ? progress : null,
      Date.now()
    );
    this.playbackStartedItemId = point.counted ? this.listeningItemId : -1;
    this.listenedSeconds = point.listenedSeconds;
    this.dock.show();
    this.showShuffle();
    this.dock.setRepeat(this.repeat);
    this.queuePanel.render(true);
    // Not awaited: the page is drawn while the ticket is on its way.
    this.resumption = this.resume(point);
  }

  /** The restored track, at its second. It sounds by itself only in the one tab that was playing. */
  private async resume(point: PlaybackPoint): Promise<void> {
    const revision = this.loadRevision;
    // Pressed while the other tabs are being asked, play starts here.
    this.startAt = point.position;
    const elsewhere = await this.tabs.anotherPlays();
    if (revision === this.loadRevision) await this.loadCurrent(point.playing && !elsewhere, point.position);
  }

  /**
   * Play a track the listener already visited.
   *
   * With random playback the queue window is replaced on every jump, so a
   * remembered track is usually absent from `queue`; its stored absolute position
   * then reloads the window around it. Returns false when the track can no longer
   * be reached, so the caller can fall back to plain queue movement.
   */
  private async goToHistoryEntry(entry: HistoryEntry): Promise<boolean> {
    const windowIndex = this.queue.findIndex((item) => item.id === entry.id);
    if (windowIndex >= 0) {
      this.index = windowIndex;
      await this.loadCurrent(true);
      return true;
    }
    // A stored position only means something inside the ordering it was taken in;
    // after a re-shuffle the same offset points at a different track.
    if (this.windows && entry.offset >= 0 && entry.generation === this.queueGeneration) {
      await this.playFromWindow(entry.offset, entry.id);
      return true;
    }
    // Out of reach in the current ordering: play the remembered track itself. It
    // sits outside the loaded window, which the player already supports.
    if (entry.item) {
      this.activeItem = entry.item;
      this.index = -1;
      this.activeAbsoluteIndex = -1;
      await this.loadCurrent(true);
      return true;
    }
    return false;
  }

  private currentHistoryEntry(): HistoryEntry | null {
    const item = this.current();
    if (!item) return null;
    return {
      id: item.id,
      offset: this.index >= 0 ? this.queueOffset + this.index : -1,
      generation: this.queueGeneration,
      item
    };
  }

  /**
   * Step back through the tracks that actually played. The history entry is
   * dropped only once the move succeeded, otherwise repeated presses would eat
   * the trail and land on an unrelated neighbour.
   */
  private async previous(): Promise<void> {
    if (this.streamReady() && this.audio.currentTime > 5) {
      this.audio.currentTime = 0;
      return;
    }
    if (!this.queue.length) return;
    const currentEntry = this.currentHistoryEntry();
    const trail = [...this.playbackHistory];
    if (trail.at(-1)?.id === currentEntry?.id) trail.pop();
    const target = trail.at(-1);
    if (target !== undefined && await this.goToHistoryEntry(target)) {
      this.playbackHistory = trail;
      // Rewinding builds a forward trail, so the next press retraces the same
      // tracks instead of jumping somewhere new.
      if (currentEntry) this.playbackFuture.push(currentEntry);
      return;
    }
    await this.recallWindow();
    if (this.index === 0 && this.hasMore("before")) await this.loadPage("before");
    this.index = this.index > 0 ? this.index - 1 : this.queue.length - 1;
    await this.loadCurrent(true);
  }

  /**
   * Move on: retrace a rewind, otherwise take the next track of the ordering.
   *
   * A shuffled queue is already a random permutation — the server deals it from
   * the seed — so "next" walks it rather than jumping somewhere at random, and a
   * pass plays every track once. Jumping was drawing with replacement: repeats
   * early, and songs that never came up in a whole evening.
   */
  private async next(reason: "pressed" | "end" | "unplayable"): Promise<void> {
    if (!this.queue.length) return;
    const automatic = reason !== "pressed";
    const repeatsTrack = reason === "end" && ["once", "one"].includes(this.repeat);
    // Retrace a rewind before choosing anything new.
    const rewound = this.playbackFuture.at(-1);
    if (rewound !== undefined && !repeatsTrack) {
      this.playbackFuture.pop();
      if (await this.goToHistoryEntry(rewound)) return;
    }
    await this.recallWindow();
    // Mixing the loaded window only means something when no ordering stands
    // behind the queue — a hand-made list of tracks rather than a folder or a
    // playlist the server shuffles.
    // A track that cannot play is passed even while it is the one to repeat.
    const repeatBefore: RepeatMode = reason === "unplayable" && this.repeat !== "all" ? "off" : this.repeat;
    if (!repeatsTrack && this.shuffleWithinQueue && this.shuffle() !== "off" && !this.queueSource) {
      await this.nextWithinWindow(automatic, repeatBefore);
      return;
    }
    const shuffled = this.shuffle() !== "off";
    let position = this.index;
    let nextIndex = -1;
    for (let skipped = 0; ; skipped += 1) {
      if (position >= this.queue.length - 1 && this.hasMore("after")) {
        const anchor = this.queue[position]?.id;
        await this.loadPage("after");
        if (position >= this.queue.length - 1 && this.hasMore("after")) throw new Error("the rest of the queue did not come");
        const moved = anchor === undefined ? -1 : this.queue.findIndex((item) => item.id === anchor);
        position = moved >= 0 ? moved : this.index;
      }
      const atEnd = position >= this.queue.length - 1 && !this.hasMore("after");
      if (atEnd && !repeatsTrack && await this.startNextPass(automatic)) return;
      nextIndex = nextTrackIndex(this.queue.length, position, { automatic, repeat: repeatBefore });
      const candidate = nextIndex >= 0 ? this.queue[nextIndex] : undefined;
      // One pass deals each track once: the track that started it sits at the
      // head of the window and again wherever the shuffle put it.
      if (shuffled && !repeatsTrack && candidate && nextIndex !== position && skipped < 50
          && this.shufflePlayed.has(candidate.id)) {
        position = nextIndex;
        continue;
      }
      break;
    }
    if (automatic && repeatBefore === "once" && nextIndex === this.index) {
      this.repeat = "off";
      this.dock.setRepeat(this.repeat);
    }
    if (nextIndex < 0) {
      this.pause();
      return;
    }
    if (nextIndex === this.index) {
      this.restartCurrent();
      return;
    }
    this.index = nextIndex;
    await this.loadCurrent(true);
  }

  /** The same track from its beginning, counted as a listening of its own. */
  private restartCurrent(): void {
    this.listeningItemId = this.current()?.id ?? -1;
    this.listenedSeconds = 0;
    this.playbackStartedItemId = -1;
    this.lastProgressSent = 0;
    if (this.streamReady()) this.audio.currentTime = 0;
    this.requestPlay();
  }

  /** Random order inside the loaded window, without dealing a track twice. */
  private async nextWithinWindow(automatic: boolean, repeat: RepeatMode): Promise<void> {
    const ids = this.queue.map((item) => item.id);
    const choice = nextUnplayedIndex(ids, this.index, this.shufflePlayed, { automatic, repeat });
    if (choice.restart) this.shufflePlayed = new Set(this.index >= 0 && ids[this.index] !== undefined ? [ids[this.index]!] : []);
    if (choice.index < 0) {
      this.pause();
      return;
    }
    if (choice.index === this.index) {
      this.restartCurrent();
      return;
    }
    this.index = choice.index;
    await this.loadCurrent(true);
  }

  /**
   * The end of the list: begin the next pass from the list's real start.
   *
   * Wrapping used to go to index 0 of the loaded *window*. In a list longer than
   * the window that is somewhere in the middle, so "repeat all" replayed the last
   * few hundred tracks forever. A shuffled list also gets a fresh seed — the next
   * pass is a new order, not the same one again. Returns false when the ordinary
   * rule applies: stop, or wrap inside a list that is loaded whole.
   */
  private async startNextPass(automatic: boolean): Promise<boolean> {
    if (!this.queueSource) return false;
    const shuffled = this.shuffle() !== "off";
    const endless = ["folders", "mixed"].includes(this.shuffle());
    if (automatic && this.repeat !== "all" && !endless) return false;
    if (!shuffled && !this.hasMore("before")) return false;
    await this.redeal(false);
    return true;
  }

  /** Another window of the same listing: the one a track stands in, or the one around a place. */
  private async fetchWindow(place: number, around?: number): Promise<QueuePage | null> {
    const windows = this.windows;
    if (!windows) return null;
    const page = await windows({ offset: Math.max(0, place - Math.floor(QUEUE_RENDER_LIMIT / 3)), around });
    return this.windows === windows && page.items.length > 0 ? page : null;
  }

  private adoptWindow(page: QueuePage, items: MediaItem[], index: number): void {
    this.queue = items;
    this.queueOffset = page.offset;
    this.queueTotal = Math.max(items.length, page.total);
    this.index = index;
    this.queuePanel.render(true);
  }

  /** The window around the track that plays, when the queue was scrolled so far that it left the loaded part. */
  private async recallWindow(): Promise<void> {
    const item = this.activeItem;
    if (this.index >= 0 || !item) return;
    const place = Math.max(0, this.activeAbsoluteIndex);
    const page = await this.fetchWindow(place, this.shuffle() === "off" ? item.id : undefined);
    if (!page) return;
    const expected = Math.max(0, Math.min(page.items.length, place - page.offset));
    const found = page.items.findIndex((entry) => entry.id === item.id);
    if (found >= 0 && Math.abs(found - expected) <= 1) {
      this.adoptWindow(page, page.items, found);
      return;
    }
    // The track a shuffle was dealt around stands where it was played, not where the deal put it.
    const items = page.items.filter((entry) => entry.id !== item.id);
    items.splice(expected, 0, item);
    this.adoptWindow(page, items, expected);
  }

  private async playFromWindow(place: number, id: number): Promise<void> {
    const page = await this.fetchWindow(place, id);
    if (!page) return;
    const found = page.items.findIndex((item) => item.id === id);
    this.adoptWindow(page, page.items, found >= 0 ? found : Math.max(0, Math.min(page.items.length - 1, place - page.offset)));
    await this.loadCurrent(true);
    // The list was just rebuilt: an open panel glides down to the picked track.
    this.queuePanel.glideToCurrent();
  }

  /** Keep the loaded window within its memory limit; says how many rows left its start. */
  private trimQueueWindow(direction: QueueDirection): number {
    const trimmed = trimQueueItems(this.queue, direction, QUEUE_MEMORY_LIMIT);
    if (trimmed.removedBefore === 0 && trimmed.removedAfter === 0) return 0;
    this.queue = trimmed.items;
    this.queueOffset += trimmed.removedBefore;
    this.index = this.activeItem ? this.queue.findIndex((item) => item.id === this.activeItem?.id) : -1;
    return trimmed.removedBefore;
  }

  private async loadPage(direction: QueueDirection): Promise<number> {
    const windows = this.windows;
    if (!windows || !this.hasMore(direction)) return 0;
    const pending = this.pendingPages[direction];
    if (pending) return pending;
    // One row of the window is asked for again on either side. A window that
    // begins with a track somebody picked holds one row more than the listing it
    // was cut from, so "offset + length" would step over a song.
    const offset = direction === "before"
      ? Math.max(0, this.queueOffset - QUEUE_RENDER_LIMIT)
      : this.queueOffset + this.queue.length - 1;
    const operation = (async (): Promise<number> => {
      try {
        const page = await windows({ offset });
        if (this.windows !== windows) return 0;
        // Asked for now: another track may have been picked while the page was on its way.
        const currentId = this.current()?.id;
        const previousLength = this.queue.length;
        this.queue = mergeQueueItems(this.queue, page.items, direction);
        const added = this.queue.length - previousLength;
        this.queueTotal = Math.max(this.queue.length, page.total);
        if (direction === "before") this.queueOffset = Math.min(this.queueOffset, page.offset);
        // The listing ends here, whatever the count said: a track stood in it twice, or left it meanwhile.
        else if (!page.has_more) this.queueTotal = this.queueOffset + this.queue.length;
        const trimmedBefore = this.trimQueueWindow(direction);
        if (currentId !== undefined) this.index = this.queue.findIndex((item) => item.id === currentId);
        this.queuePanel.pageLoaded(direction, added, trimmedBefore);
        // The window the snapshot holds changed; the clock no longer writes it.
        if (added > 0) this.persistState();
        return added;
      } catch {
        return 0;
      }
    })();
    this.pendingPages[direction] = operation;
    try {
      return await operation;
    } finally {
      if (this.pendingPages[direction] === operation) this.pendingPages[direction] = null;
    }
  }

  private updatePlayState(): void {
    const playing = !this.audio.paused;
    this.dock.setPlaying(this.desiredPlaying);
    // What moves with the music elsewhere (the bars on the playing row and card) follows this.
    document.documentElement.classList.toggle("is-audio-playing", playing);
    reportPlaying(this.desiredPlaying);
    this.reportPosition();
    this.showBusy();
    if (playing) this.visualizer.playbackStarted();
  }

  private renderRating(item: MediaItem, celebrate = false): void {
    const picker = ratingPicker({
      value: item.rating ?? 0,
      summary: item.rating === null ? t("Oceń") : t("Twoja: {value}", { value: item.rating.toFixed(1) }),
      ariaLabel: t("Oceń utwór {title}", { title: item.title }),
      disabled: !this.can("can_rate"),
      onSelect: async (value) => {
        const summary = await updateRating(item.id, { rating: item.rating === value ? null : value });
        // Applied through the shared path so the queue row repaints as well.
        this.applyItemUpdate({
          id: item.id,
          rating: summary.user_rating,
          avg_rating: summary.avg_rating,
          rating_count: summary.rating_count
        });
      }
    });
    this.dock.setRating(picker);
    this.dock.setFavorite(item.favorite, celebrate);
  }

  private async toggleFavorite(): Promise<void> {
    const item = this.current();
    if (!item || !this.can("can_favorite")) return;
    try {
      const summary = await updateRating(item.id, { favorite: !item.favorite });
      this.applyItemUpdate({ id: item.id, favorite: summary.user_favorite });
    } catch {
      this.dock.flashStatus(t("Nie udało się zmienić ulubionych."));
    }
  }

  private async downloadCurrent(): Promise<void> {
    const item = this.current();
    if (!item || !this.can("can_download_file")) return;
    try {
      const transfer = await createFileTransfer(item.id, false);
      window.location.assign(transfer.url);
    } catch (error) {
      showToast(error instanceof ApiError && (error.status === 429 || error.status === 403)
        ? error.message
        : t("Nie udało się przygotować pobierania."), "error");
    }
  }

  private can(permission: "can_download_file" | "can_rate" | "can_favorite" | "can_create_collections"): boolean {
    return can(this.session, permission);
  }

  /**
   * Everything the player draws on <body>. Whichever of its surfaces opens as a
   * dialog, the others stay usable: the dock beside a panel (to pause, to skip,
   * to open the other panel), and a panel with its backdrop beside the dock's own
   * sheet — opened first or second, none may find itself inert under another.
   */
  private playerSurfaces(): HTMLElement[] {
    return [this.dock.root, this.queuePanel.element, this.queuePanel.backdrop, this.visualizer.element, this.visualizer.backdrop];
  }

  /**
   * Volume and mute where they belong: on the element while it plays on its own, and once the
   * visualizer has routed it through Web Audio on a gain after the analyser, the element left
   * at full volume — the visualizers see the music as it is, as Winamp's saw it, whatever the
   * slider says.
   */
  private applyVolume(): void {
    if (this.volumeGain) {
      this.audio.volume = 1;
      this.audio.muted = false;
      this.volumeGain.gain.value = this.volumeMuted ? 0 : this.volumeLevel;
    } else {
      this.audio.volume = this.volumeLevel;
      this.audio.muted = this.volumeMuted;
    }
    this.dock.setVolume(this.volumeLevel, this.volumeMuted);
    // With the visualizer's audio graph in place the volume is a gain node's,
    // which works everywhere; until then it is the element's, which an iPhone ignores.
    this.dock.setVolumeControllable(this.volumeGain !== null || this.elementVolume);
  }
}
