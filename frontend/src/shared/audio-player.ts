import { PlayCounter } from "./play-counter";
import { ApiError, createFileTransfer, failureText, previewUrl, recordPlayback, updateRating } from "./api";
import { convertedUrl, isForeign } from "./audio-kinds";
import { within } from "./deadline";
import { saveFile } from "./download";
import { formatRating } from "./format";
import { t } from "./i18n";
import { SystemMedia } from "./media-session";
import { MusicReserve, loadedAhead, loadedSeconds, loadedToEnd, network, reserveMinutes, runsLow } from "./music-reserve";
import { can } from "./permissions";
import { QUEUE_RENDER_LIMIT, type QueueDirection } from "./player/contracts";
import { PlayerDock } from "./player/dock";
import { QueuePanel } from "./player/queue-panel";
import { SleepTimer, type SleepChoice } from "./player/sleep-timer";
import { VisualizerPanel } from "./player/visualizer-panel";
import { cycleRepeat, evenLoudness, mergeQueueItems, nextTrackIndex, nextUnplayedIndex, resolveQueueDisplay, resumePoint, shuffleFor, storedLevel, trimQueueItems, type PlaybackPoint, type RepeatMode, type ShuffleMode } from "./player-state";
import { PlayerTabs } from "./player-tabs";
import { playSource, type QueueWindow } from "./queue-loaders";
import { QueueSync } from "./queue-sync";
import { randomId } from "./random-id";
import { ratingPicker } from "./rating";
import { PROGRESS_SECONDS } from "./saved-place";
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
 * One visited track. The absolute position is what makes "previous" work after a random jump: the jump replaces
 * the whole loaded window, so the earlier track is usually no longer in `queue` and can only be found again by its
 * position in the full listing.
 */
interface HistoryEntry {
  id: number;
  offset: number;
  /** Ordering the offset belongs to; a re-shuffle invalidates positions, not tracks. */
  generation: number;
  /** Kept so a remembered track can be replayed even when its position is stale. */
  item?: MediaItem;
}

/** Where the queue came from, kept so a page reload can rebuild the loaders. */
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

/** The part of the state that changes while a track plays. */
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
const HASTY_MS = 500;
const SETTLED_MS = 350;
const NEXT_FROM_SECONDS = 60;
const NEXT_UNSEEN_SECONDS = 30;
const NEXT_AGAIN_MS = 10_000;
const TICKET_MS = 10_000;
const LOST_MS = 6000;
const LOST_OPENING_MS = 30_000;
const LOOK_MS = 500;

interface Deck {
  readonly audio: HTMLAudioElement;
  readonly reserve: MusicReserve;
}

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

/** What has a use for the space bar of its own when it holds the focus. */
const ANSWERS_SPACE = "input, textarea, select, button, summary, a[href], video, audio"
  + ["button", "slider", "menuitem", "tab", "option", "switch", "checkbox", "listbox"].map((role) => `, [role='${role}']`).join("");

/**
 * The player: what is playing, what comes next, and what is remembered of it. One instance lives for the life of
 * the tab (shared/shell.ts) and outlives every page.
 */
export class AudioPlayer {
  private readonly decks = [this.newDeck(), this.newDeck()] as const;
  private deck: Deck = this.decks[0];
  private waiting: { item: MediaItem; given: boolean } | null = null;
  private askNextAt = -Infinity;
  private unfit = -1;
  private fromWaiting = false;
  private goal: number | null = null;
  private goalTimer = 0;
  private wishedAt = -Infinity;
  private fedAt = 0;
  private loaded = 0;
  private losses = 0;
  private lookTimer = 0;
  private lookedAt = -1;
  private lost: number | null = null;
  private drawn: { from: number; id: number; restart: boolean; repeat: RepeatMode } | null = null;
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
  private readonly system = new SystemMedia({
    play: () => this.requestPlay(),
    pause: () => this.pause(),
    previous: () => this.goBack(),
    next: () => this.advance("pressed"),
    seekTo: (seconds, fast) => {
      if (!this.streamReady() || !Number.isFinite(this.audio.duration)) return;
      this.jumpTo(seconds, fast);
      this.reportPosition();
    }
  });
  private queue: MediaItem[] = [];
  private index = -1;
  private activeItem: MediaItem | null = null;
  private activeAbsoluteIndex = -1;
  private queueOffset = 0;
  private queueTotal = 0;
  private listeningItemId = -1;
  private readonly plays: PlayCounter;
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
  /** Every track the current ordering has started, by id. */
  private shufflePlayed = new Set<number>();
  private repeat: RepeatMode = "off";
  private lastProgressSent = 0;
  private prepared = -1;
  /** Tracks this browser turned out not to play as they are. */
  private readonly foreign = new Set<number>();
  private loadRevision = 0;
  /**
   * Whether the listener wants sound, as opposed to whether the element makes any. The two part company while a
   * track is on its way to the element, and when its stream dies: the element is silent, but nobody asked it to
   * be.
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
  /** Volume and mute, once the visualizer has routed the audio through Web Audio: a gain after the analyser. */
  private volumeGain: GainNode | null = null;
  private volumeLevel = 0.8;
  private volumeMuted = false;
  private readonly sleep = new SleepTimer();
  /** The part of the volume the music has while it goes to sleep. */
  private fade = 1;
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
    this.plays = new PlayCounter(session.settings.playback_threshold_percent);
    this.volumeLevel = storedLevel(localStorage.getItem("media-volume"), 0.8);

    const surfaces = (): HTMLElement[] => this.playerSurfaces();
    this.dock = new PlayerDock(session, {
      playPause: () => this.togglePlayback(),
      previous: () => this.goBack(),
      next: () => this.advance("pressed"),
      seek: (fraction) => {
        if (!this.streamReady()) this.startAt = fraction * Math.max(0, (this.current()?.duration_ms ?? 0) / 1000);
        else if (Number.isFinite(this.audio.duration)) this.jumpTo(fraction * this.audio.duration);
      },
      setShuffle: (mode) => {
        this.shuffleMode = mode;
        this.showShuffle();
        void this.redeal(true).catch((error: unknown) => {
          // The queue stayed as it was, and so does what is said about it.
          this.shuffleMode = this.queueSource?.shuffleMode ?? mode;
          this.showShuffle();
          this.dock.flashStatus(failureText(error, t("Nie udało się zmienić losowania.")));
        });
      },
      cycleRepeat: () => {
        this.repeat = cycleRepeat(this.repeat);
        this.dock.setRepeat(this.repeat);
        this.persistState();
      },
      setSleep: (choice) => this.setSleep(choice),
      setVolume: (level) => {
        // Somebody turned it up while it was fading: they are awake.
        if (this.fade < 1) this.setSleep(null);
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
        this.keepNext();
      },
      surfaces
    }, this.queueSync);
    this.visualizer = new VisualizerPanel({
      session,
      elements: this.decks.map((deck) => deck.audio),
      playhead: () => ({ position: this.audio.currentTime, duration: this.audio.duration }),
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
    this.showSleep();
    document.body.append(this.dock.root, this.queuePanel.backdrop, this.queuePanel.element, this.visualizer.backdrop, this.visualizer.element);
    // The dock stands over the backdrop of the open queue, and a press on it is beside the list as well.
    this.dock.root.addEventListener("click", (event) => {
      if (this.queuePanel.isOpen() && event.target instanceof Element && !event.target.closest(".audio-dock__queue")) this.queuePanel.setOpen(false);
    }, { capture: true });
    this.bindEvents();
    this.restoration = this.restoreState();
  }

  private get audio(): HTMLAudioElement {
    return this.deck.audio;
  }

  private get reserve(): MusicReserve {
    return this.deck.reserve;
  }

  private get spare(): Deck {
    return this.deck === this.decks[0] ? this.decks[1] : this.decks[0];
  }

  private newDeck(): Deck {
    const audio = new Audio();
    return { audio, reserve: new MusicReserve(audio, () => reserveMinutes(this.session.preferences)) };
  }

  private hear(name: string, handler: () => void): void {
    for (const deck of this.decks) deck.audio.addEventListener(name, () => { if (deck === this.deck) handler(); });
  }

  /** What the queue rows show, resolved for the queue that is actually loaded. */
  private queueColumns(): QueueDisplay {
    const account = { ...defaultUserPreferences.queue, ...(this.session.preferences?.queue ?? {}) };
    const source = this.queueSource;
    const list = source?.kind === "collection"
      ? { rating: source.queueRating, favorite: source.queueFavorite }
      : {};
    return { ...resolveQueueDisplay(account, list), ownerName: source?.ownerName ?? "" };
  }

  /** The account's choices about music changed: what the queue shows, and whether loud recordings are turned down. */
  public preferencesChanged(): void {
    this.queuePanel.render(false);
    this.applyVolume();
    this.tellReserves();
  }

  private tellReserves(): void {
    for (const deck of this.decks) deck.reserve.tell();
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

  /** The administrator saved other settings: the dock and the visualizers take theirs again. */
  public settingsChanged(): void {
    this.dock.settingsChanged();
    this.visualizer.settingsChanged();
  }

  /**
   * Show one visualizer whether or not the panel offers it — the administrator's
   * "preview" beside each one in the settings.
   */
  public previewVisualizer(id: string): Promise<void> {
    return this.visualizer.preview(id);
  }

  /** Later tracks in the queue begin at zero as usual. */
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
    // A new queue is not the old source any more.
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
    // The same track at the head of a new order — shuffle switched on or off, the list re-drawn around what is
    // playing — keeps going where it is. Only when no position was asked for: taking a queue over from another
    // device names its own second, and that must win.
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
    // The source also carries a playlist's display rules, so the rows have to repaint: without this, they keep the previous list's columns.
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
    return this.streamReady() && Number.isFinite(this.audio.currentTime) ? this.goal ?? this.audio.currentTime : this.startAt;
  }

  private jumpTo(seconds: number, fast = false): void {
    const target = Math.min(this.audio.duration, Math.max(0, seconds));
    const now = performance.now();
    const hasty = now - this.wishedAt < HASTY_MS;
    this.wishedAt = now;
    this.forgetGoal();
    if (this.audio.seeking || hasty) {
      this.goal = target;
      this.goalTimer = window.setTimeout(() => {
        this.goalTimer = 0;
        this.reachGoal();
      }, SETTLED_MS);
    } else if (fast && typeof this.audio.fastSeek === "function") this.audio.fastSeek(target);
    else this.audio.currentTime = target;
  }

  private reachGoal(): void {
    const { goal } = this;
    if (goal === null || this.goalTimer !== 0 || this.audio.seeking) return;
    this.goal = null;
    this.audio.currentTime = goal;
  }

  private forgetGoal(): void {
    window.clearTimeout(this.goalTimer);
    this.goalTimer = 0;
    this.goal = null;
  }

  private landed(): void {
    if (this.goal === null) this.reserve.jumped();
    else this.reachGoal();
  }

  /** The element knows the current track; until then its clock and its length are another track's. */
  private streamReady(): boolean {
    return !this.ticketPending && this.startAt === 0 && this.streamItemId === this.current()?.id;
  }

  /** What the queue says it is ("Folder: …", "Playlista: …"), for a rebuild. */
  public queueContextLabel(): string {
    return this.queuePanel.context;
  }

  /** Apply a change made elsewhere (rating, favourite, edited tags) to every copy of the track the player holds, and repaint what shows it. */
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
      this.dock.updateTrack(current, previewUrl(current.id, current.artwork_revision));
      this.describeToSystem(current);
    }
    this.queuePanel.repaintRow(update.id);
    // The stored queue carries the track too, and is written only on changes now.
    this.persistState();
  }

  private current(): MediaItem | null {
    return this.index >= 0 ? this.queue[this.index] ?? this.activeItem : this.activeItem;
  }

  /** The system's "now playing", with the cover the dock shows. */
  private describeToSystem(item: MediaItem): void {
    this.system.describe(item, new URL(previewUrl(item.id, item.artwork_revision), window.location.href).href);
  }

  private reportPosition(): void {
    if (this.streamReady()) this.system.setPosition(this.audio);
  }

  /** The shuffle mode, on the dock's button and on the queue panel's switch. */
  private showShuffle(): void {
    this.dock.setShuffle(this.shuffle());
    this.queuePanel.setShuffleWithinQueue(this.queueSource || this.shuffle() === "off" ? null : this.shuffleWithinQueue);
  }

  /**
   * Play — from the button, the keyboard or the system's media keys. With the visualizer's audio graph awake: this
   * runs inside the user's gesture, which is when Safari agrees to resume it.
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
    const { deck } = this;
    void deck.audio.play().catch((error: unknown) => {
      // A page just opened may not make a sound before the first press; a source that failed says so itself.
      if (!(error instanceof DOMException) || error.name !== "NotAllowedError" || deck !== this.deck) return;
      const item = this.current();
      if (this.fromWaiting && item) {
        this.changeDeck();
        void this.attachStream(item, 0);
        return;
      }
      this.dropIntent();
      this.reserve.tell();
    });
  }

  private changeDeck(): void {
    const left = this.deck;
    this.deck = this.spare;
    this.empty(left);
    this.applyVolume();
  }

  private empty(deck: Deck): void {
    deck.reserve.close();
    deck.audio.removeAttribute("src");
    deck.audio.load();
  }

  private upNext(): MediaItem | null {
    const item = this.current();
    if (!item || this.sleep.choice === "track") return null;
    if (this.repeat === "once" || this.repeat === "one") return item;
    const rewound = this.playbackFuture.at(-1);
    if (rewound) return this.queue.find((entry) => entry.id === rewound.id) ?? rewound.item ?? null;
    if (this.index < 0) return null;
    if (this.mixesWindow()) return this.queue[this.draw(true, this.repeat).index] ?? null;
    let position = this.index;
    for (let skipped = 0; ; skipped += 1) {
      if (position >= this.queue.length - 1 && (this.hasMore("after") || this.dealsAgain(true))) return null;
      const next = nextTrackIndex(this.queue.length, position, { automatic: true, repeat: this.repeat });
      const candidate = this.queue[next];
      if (this.shuffle() === "off" || !candidate || next === position || skipped >= 50 || !this.shufflePlayed.has(candidate.id)) return candidate ?? null;
      position = next;
    }
  }

  private bringNext(): void {
    const { audio } = this;
    const left = audio.duration - audio.currentTime;
    if (this.waiting || audio.paused || !(left <= NEXT_FROM_SECONDS) || performance.now() < this.askNextAt) return;
    if (!loadedToEnd(audio) && (loadedAhead(audio) !== null || left > NEXT_UNSEEN_SECONDS)) return;
    if (this.sleep.minutes !== null && this.sleep.minutes * 60 <= left) return;
    const item = this.upNext();
    if (!item || item.id === this.unfit) return;
    if (item.id !== this.current()?.id || (audio.buffered.length > 0 && audio.buffered.start(0) > 1)) void this.load(item);
  }

  private async load(item: MediaItem): Promise<void> {
    const waiting = { item, given: false };
    this.waiting = waiting;
    const url = await createFileTransfer(item.id, true, within(TICKET_MS)).then((transfer) => transfer.url, () => null);
    if (waiting !== this.waiting) return;
    if (url === null || !this.desiredPlaying) {
      this.forgetNext(url === null ? NEXT_AGAIN_MS : 0);
      return;
    }
    waiting.given = true;
    const { audio, reserve } = this.spare;
    audio.preload = "auto";
    audio.src = reserve.open(this.isForeign(item) ? convertedUrl(url) : url, item, false);
    audio.load();
  }

  private forgetNext(pause = 0): void {
    if (!this.waiting) return;
    const { given } = this.waiting;
    this.waiting = null;
    this.askNextAt = performance.now() + pause;
    if (given) this.empty(this.spare);
  }

  private keepNext(): void {
    if (this.waiting && this.waiting.item.id !== this.upNext()?.id) this.forgetNext();
  }

  private takeNext(item: MediaItem): boolean {
    if (this.waiting?.item.id !== item.id || !this.waiting.given || this.spare.audio.error !== null) {
      this.forgetNext();
      return false;
    }
    this.waiting = null;
    this.loadRevision += 1;
    this.forgetGoal();
    this.changeDeck();
    this.fed();
    this.reserve.hold(false);
    this.fromWaiting = true;
    this.changingTrack = false;
    this.ticketPending = false;
    this.sounding = false;
    this.streamItemId = item.id;
    this.startAt = 0;
    return true;
  }

  /** Nobody waits for sound any more: whatever was still being tried for it stops. */
  private dropIntent(): void {
    const waited = this.retryTimer !== 0;
    this.stopRetrying();
    this.desiredPlaying = false;
    if (this.waiting) this.spare.reserve.hold(true);
    if (waited) this.dock.setStatus(null);
    this.updatePlayState();
  }

  /**
   * Wake the visualizer's audio graph. Once the visualizer has routed the element through Web Audio, every sound
   * passes through this context, and a context that is not running is silence while the dock says "playing". iOS
   * leaves exactly that behind after an interruption — a call, Siri, another app's audio, the lock screen: the
   * context goes "interrupted" or "suspended" and the element carries on. Safari resumes only inside a user
   * gesture or once the interruption is over, so this runs on both: every play press, every play event and every
   * state change.
   */
  private resumeAudioContext(): void {
    const context = this.audioContext;
    if (!context || context.state === "running" || context.state === "closed") return;
    void context.resume().catch(() => undefined);
  }

  private setSleep(choice: SleepChoice | null): void {
    this.sleep.set(choice);
    this.keepSleep();
    this.keepNext();
  }

  private showSleep(): void {
    this.dock.setSleep(this.sleep.choice, this.sleep.minutes);
  }

  /** The clock, looked at while the music plays: nothing to do, a little quieter, or the end of it. */
  private keepSleep(): void {
    if (this.sleep.due) {
      this.sleep.set(null);
      this.pause();
    }
    const fade = this.sleep.loudness;
    if (fade < 1 && this.fade === 1) this.dock.flashStatus(t("Muzyka cichnie i zaraz się wyłączy"));
    if (fade !== this.fade) {
      this.fade = fade;
      this.applyVolume();
    }
    this.showSleep();
  }

  private bindEvents(): void {
    this.hear("play", () => {
      // A time that passed in a pause is nobody's wish any more.
      if (this.sleep.due) this.setSleep(null);
      this.desiredPlaying = true;
      if (!this.tabs.leads()) this.tabs.play();
      this.queuePanel.setNotice(null);
      this.resumeAudioContext();
      this.reserve.tell();
      if (this.waiting) this.spare.reserve.hold(false);
      this.updatePlayState();
      this.persistProgress();
      const entry = this.currentHistoryEntry();
      if (entry) {
        if (this.playbackHistory.at(-1)?.id !== entry.id) this.playbackHistory.push(entry);
        if (this.playbackHistory.length > 200) this.playbackHistory.splice(0, this.playbackHistory.length - 200);
      }
      this.plays.go();
    });
    this.hear("pause", () => {
      this.sounding = false;
      this.plays.hold();
      // The element also stops at a track's end and over a stream that died.
      // Neither is a decision to stop listening, and nor is a change of track.
      if (this.audio.error === null && !this.changingTrack && !this.audio.ended) {
        this.reserve.tell();
        this.dropIntent();
      } else this.updatePlayState();
      this.changingTrack = false;
      this.persistProgress();
      this.saveProgress(5);
    });
    this.hear("error", () => this.handleStreamError());
    for (const deck of this.decks) {
      deck.audio.addEventListener("error", () => {
        if (deck === this.deck || !this.waiting) return;
        if (deck.audio.error?.code !== MediaError.MEDIA_ERR_NETWORK) this.unfit = this.waiting.item.id;
        this.forgetNext(NEXT_AGAIN_MS);
      });
    }
    for (const gesture of ["click", "keydown"]) {
      document.addEventListener(gesture, () => { if (!this.waiting) this.spare.audio.load(); }, { capture: true, once: true });
    }
    for (const name of ["play", "seeking", "loadedmetadata"]) this.hear(name, () => this.fed());
    this.hear("playing", () => {
      if (this.streamReady() || this.revived()) this.sounds();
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
    this.hear("waiting", () => this.fallsSilent());
    this.hear("seeking", () => {
      this.plays.hold();
      this.reserve.jumps();
    });
    this.hear("seeked", () => this.landed());
    network()?.addEventListener?.("change", () => this.tellReserves());
    this.hear("loadedmetadata", () => this.streamOpened());
    for (const name of ["loadedmetadata", "durationchange", "seeked", "ratechange"]) {
      this.hear(name, () => this.reportPosition());
    }
    this.hear("timeupdate", () => {
      if (!this.streamReady()) return;
      this.feeds();
      this.countPlay();
      this.reserve.keep();
      this.bringNext();
      this.keepSleep();
      this.dock.setProgress(this.goal ?? this.audio.currentTime, this.audio.duration || 0);
      this.saveProgress(PROGRESS_SECONDS);
      if (performance.now() - this.stateWriteAt >= 2500) this.persistProgress();
    });
    this.hear("ended", () => {
      if (!this.streamReady()) return;
      const item = this.current();
      if (item) {
        this.countPlay();
        this.listeningItemId = -1;
        // In the background: writes are chained in order, so this "complete" still lands before the next track's
        // "start" — but the next track no longer waits behind every earlier write.
        void this.record(item.id, "complete").catch(() => undefined);
      }
      if (this.sleep.choice === "track") {
        this.setSleep(null);
        this.dropIntent();
        return;
      }
      this.advance("end");
    });
    document.addEventListener("keydown", (event) => {
      if (event.code !== "Space" || event.defaultPrevented || event.repeat || event.ctrlKey || event.altKey || event.metaKey) return;
      // Space belongs to whatever has focus when that thing answers to it: a control, a link, a film with its own player, anything editable.
      const target = event.target;
      if (target instanceof HTMLElement && (target.isContentEditable || target.closest(ANSWERS_SPACE))) return;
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
    // While a track is on its way the element still stands at the second of the one before.
    if (!item || !this.streamReady() || this.audio.ended || Math.abs(position - this.lastProgressSent) < step) return;
    this.lastProgressSent = position;
    void (leaving ? recordPlayback(item.id, "progress", position * 1000, true) : this.record(item.id, "progress", position * 1000))
      .catch(() => undefined);
  }

  private countPlay(): void {
    const item = this.current();
    if (item && this.plays.measure(this.audio, item)) void this.record(item.id, "start", this.audio.currentTime * 1000);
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
    this.lost = null;
    this.losses = 0;
    this.desiredPlaying = autoplay;
    if (autoplay) this.tabs.play();
    this.changingTrack = !this.audio.paused;
    this.audio.pause();
    const ready = resumeSeconds === 0 && this.takeNext(item);
    if (this.listeningItemId !== item.id) {
      this.listeningItemId = item.id;
      this.plays.restart();
    }
    this.plays.hold();
    this.applyVolume();
    this.lastProgressSent = resumeSeconds;
    this.visualizer.announce({ title: item.title, artist: item.artist ?? "" });
    this.dock.showTrack(item, previewUrl(item.id, item.artwork_revision));
    this.renderRating(item);
    this.queuePanel.markCurrent();
    // Whoever shows this track elsewhere (a card of the library) marks it as the one playing.
    document.dispatchEvent(new CustomEvent("media:track-changed", { detail: { id: item.id } }));
    if (this.queuePanel.isOpen()) {
      window.requestAnimationFrame(() => this.queuePanel.scrollToCurrent("smooth"));
    }
    this.dock.setProgress(resumeSeconds, Math.max(0, (item.duration_ms ?? 0) / 1000));
    this.updatePlayState();
    if (ready) this.goOn();
    else if (!await this.attachStream(item, resumeSeconds)) return;
    this.describeToSystem(item);
    this.persistState();
    if (this.index >= this.queue.length - 3) void this.loadPage("after");
  }

  /**
   * Give the element the track's stream, to start from `position`; false when a newer request took over or the
   * ticket did not come. Whether it plays is read when the element is ready, not when this began: a press of play
   * or pause in between counts.
   */
  private async attachStream(item: MediaItem, position: number): Promise<boolean> {
    const revision = ++this.loadRevision;
    this.fromWaiting = false;
    this.forgetGoal();
    window.clearTimeout(this.retryTimer);
    this.retryTimer = 0;
    this.startAt = Math.max(0, position);
    this.streamItemId = item.id;
    this.ticketPending = true;
    this.sounding = false;
    this.showBusy();
    let url: string;
    try {
      url = (await createFileTransfer(item.id, true, within(TICKET_MS))).url;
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
    this.lost = null;
    this.fed();
    this.audio.preload = "metadata";
    this.audio.src = this.reserve.open(this.isForeign(item) ? convertedUrl(url) : url, item, this.desiredPlaying);
    this.audio.load();
    return true;
  }

  private fed(): void {
    this.fedAt = performance.now();
  }

  private feeds(): void {
    const { audio } = this;
    const loaded = loadedSeconds(audio);
    if (audio.buffered.length > 0) {
      if (runsLow(audio) && Math.abs(loaded - this.loaded) < 0.05) return;
      this.losses = 0;
    }
    this.loaded = loaded;
    this.fed();
  }

  private fallsSilent(): void {
    this.reserve.ranDry();
    this.sounding = false;
    this.plays.hold();
    this.showBusy();
    this.lookIn(LOOK_MS);
  }

  private sounds(): void {
    this.sounding = true;
    this.fromWaiting = false;
    this.reserve.sounds();
    this.plays.go();
    this.unplayableInARow = 0;
    this.resumeAudioContext();
    this.showBusy();
  }

  private lookIn(ms: number): void {
    window.clearTimeout(this.lookTimer);
    this.lookedAt = this.audio.currentTime;
    this.lookTimer = window.setTimeout(() => this.look(), ms);
  }

  private look(): void {
    this.lookTimer = 0;
    const item = this.current();
    if (!item || !this.desiredPlaying) return;
    const { audio } = this;
    const opened = audio.readyState >= HTMLMediaElement.HAVE_METADATA;
    const runs = opened && !audio.paused && !audio.ended;
    const stands = audio.currentTime === this.lookedAt;
    const moves = runs && !stands && !audio.seeking;
    const dry = runs && stands && (audio.buffered.length === 0 || runsLow(audio));
    if (moves) this.losses = 0;
    if (moves && this.revived()) this.sounds();
    if (opened ? runs && this.streamReady() : this.streamOpens(item)) {
      if (audio.buffered.length > 0) this.feeds();
      if (moves && !this.sounding) this.sounds();
      if (dry && this.sounding) this.fallsSilent();
      const patience = (opened || this.fromWaiting ? LOST_MS : LOST_OPENING_MS) * 2 ** Math.min(this.losses, 5);
      if (stands && performance.now() - this.fedAt > patience) {
        this.losses += 1;
        void this.attachStream(item, this.playbackPosition());
        this.lost = opened ? item.id : null;
      }
    }
    this.lookIn(LOOK_MS);
  }

  private streamOpens(item: MediaItem): boolean {
    return !this.ticketPending && this.retryTimer === 0 && this.streamItemId === item.id && this.audio.error === null && !this.isForeign(item);
  }

  private revived(): boolean {
    const item = this.current();
    if (!item || this.lost !== item.id) return false;
    this.loadRevision += 1;
    this.stopRetrying();
    this.dock.setStatus(null);
    this.lost = null;
    this.ticketPending = false;
    this.streamItemId = item.id;
    this.startAt = 0;
    return true;
  }

  private isForeign(item: MediaItem): boolean {
    return Number(this.session.settings.audio_cache_gb) > 0 && (this.foreign.has(item.id) || isForeign(this.audio, item));
  }

  /** Turning a track takes the server a few seconds, so the next one is asked for while this one plays. */
  private async prepareNext(): Promise<void> {
    const item = this.queue[this.index + 1];
    if (!item || !this.isForeign(item) || this.prepared === item.id) return;
    this.prepared = item.id;
    const { url } = await createFileTransfer(item.id, true);
    await fetch(convertedUrl(url), { method: "HEAD", credentials: "same-origin" });
  }

  private goOn(): void {
    if (this.audio.readyState >= HTMLMediaElement.HAVE_METADATA) this.streamOpened();
    else if (this.desiredPlaying) this.startElement();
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
    void this.prepareNext().catch(() => undefined);
  }

  /**
   * The element gave up on the current track. Usually its ticket ran out in a long pause (it lives a quarter of an
   * hour), and a fresh one carries on from the same second. The error code alone cannot tell an expired ticket
   * from a bad file: both read "source not supported".
   */
  private handleStreamError(): void {
    const item = this.current();
    if (!item || this.ticketPending || this.streamItemId !== item.id) return;
    this.sounding = false;
    const position = this.startAt > 0 ? this.startAt : this.goal ?? this.audio.currentTime;
    this.forgetGoal();
    if (!this.desiredPlaying) {
      this.startAt = position;
      this.streamItemId = -1;
      return;
    }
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
    if (!this.isForeign(item) && Number(this.session.settings.audio_cache_gb) > 0) {
      this.foreign.add(item.id);
      void this.attachStream(item, position);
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
   * Move on: asked to, at the end of a track, or past one that will not play. The next part of the queue can fail
   * to load; that must leave a message, not an unhandled rejection and a silent player.
   */
  private advance(reason: "pressed" | "end" | "unplayable"): void {
    void this.next(reason).catch((error: unknown) => {
      const failure = failureText(error, t("Nie udało się wczytać następnego utworu."));
      if (reason === "pressed") {
        this.dock.flashStatus(failure);
        return;
      }
      this.dropIntent();
      this.dock.setStatus(failure);
    });
  }

  private goBack(): void {
    void this.previous().catch((error: unknown) => this.dock.flashStatus(failureText(error, t("Nie udało się wczytać poprzedniego utworu."))));
  }

  /** The dock's sign that a track is on its way, once the wait is long enough to notice. */
  private showBusy(): void {
    const busy = this.desiredPlaying && !this.sounding;
    if (this.desiredPlaying && this.lookTimer === 0) this.lookIn(LOOK_MS);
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
   * The whole snapshot — the window of tracks, history, modes, source. Written when one of those changes (a new
   * queue, a new track, a mode, a page of tracks), never on the clock; the clock writes `persistProgress`.
   */
  private persistState(): void {
    this.keepNext();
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
      playbackCounted: this.plays.counted,
      listenedSeconds: this.plays.seconds,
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

  /** Where the track is — a couple of hundred bytes, every few seconds of playback and on play and pause. */
  private persistProgress(): void {
    const item = this.current();
    if (!item || !this.tabs.leads()) return;
    const progress: StoredProgress = {
      version: 1,
      mediaItemId: item.id,
      position: this.playbackPosition(),
      playing: this.desiredPlaying,
      listenedSeconds: this.plays.seconds,
      playbackCounted: this.plays.counted,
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

  /** Another device took this queue over. "Hand playback over" has to mean the music stops here, otherwise it is copying, not handing. */
  private yieldPlayback(toDevice: string): void {
    if (!this.desiredPlaying) return;
    this.pause();
    this.queuePanel.setNotice(t("Odtwarzanie przejęte przez: {device}", { device: toDevice }));
  }

  /**
   * Continue here what another device was playing. The state is claimed from the server rather than read from the
   * row on screen: the listing is a few seconds old, and what gets rebuilt should be what the other device had at
   * the moment somebody pressed the button.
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
   * Put back what the last visit left: the queue, the modes, the second. Resolves as soon as the stored state is
   * in place — which is all the shell waits for before it draws the page.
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
    this.plays.restart(point.listenedSeconds, point.counted);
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
   * Play a track the listener already visited. Returns false when the track can no longer be reached, so the
   * caller can fall back to plain queue movement.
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
    if (this.streamReady() && this.playbackPosition() > 5) {
      this.jumpTo(0);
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
   * Move on: retrace a rewind, otherwise take the next track of the ordering. A shuffled queue is already a random
   * permutation — the server deals it from the seed — so "next" walks it rather than jumping somewhere at random,
   * and a pass plays every track once.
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
    // Mixing the loaded window only means something when no ordering stands behind the queue — a hand-made list of
    // tracks rather than a folder or a playlist the server shuffles. A track that cannot play is passed even while
    // it is the one to repeat.
    const repeatBefore: RepeatMode = reason === "unplayable" && this.repeat !== "all" ? "off" : this.repeat;
    if (!repeatsTrack && this.mixesWindow()) {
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
    const item = this.current();
    this.listeningItemId = item?.id ?? -1;
    this.plays.restart();
    this.lastProgressSent = 0;
    if (this.waiting === null || !item || !this.takeNext(item)) {
      this.forgetGoal();
      if (this.streamReady()) this.audio.currentTime = 0;
    }
    this.requestPlay();
  }

  private mixesWindow(): boolean {
    return this.shuffleWithinQueue && this.shuffle() !== "off" && !this.queueSource;
  }

  private draw(automatic: boolean, repeat: RepeatMode): { index: number; restart: boolean } {
    const ids = this.queue.map((item) => item.id);
    const from = ids[this.index] ?? -1;
    const kept = this.drawn;
    if (kept && kept.from === from && kept.repeat === repeat && ids.includes(kept.id) && (kept.restart || !this.shufflePlayed.has(kept.id))) {
      return { index: ids.indexOf(kept.id), restart: kept.restart };
    }
    const choice = nextUnplayedIndex(ids, this.index, this.shufflePlayed, { automatic, repeat });
    const id = ids[choice.index];
    this.drawn = id === undefined || id === from ? null : { from, id, restart: choice.restart, repeat };
    return choice;
  }

  /** Random order inside the loaded window, without dealing a track twice. */
  private async nextWithinWindow(automatic: boolean, repeat: RepeatMode): Promise<void> {
    const ids = this.queue.map((item) => item.id);
    const choice = this.draw(automatic, repeat);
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
   * The end of the list: begin the next pass from the list's real start. A shuffled list also gets a fresh seed —
   * the next pass is a new order, not the same one again. Returns false when the ordinary rule applies: stop, or
   * wrap inside a list that is loaded whole.
   */
  private async startNextPass(automatic: boolean): Promise<boolean> {
    if (!this.dealsAgain(automatic)) return false;
    await this.redeal(false);
    return true;
  }

  private dealsAgain(automatic: boolean): boolean {
    if (!this.queueSource) return false;
    const endless = ["folders", "mixed"].includes(this.shuffle());
    if (automatic && this.repeat !== "all" && !endless) return false;
    return this.shuffle() !== "off" || this.hasMore("before");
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
    this.system.setPlaying(this.desiredPlaying);
    this.reportPosition();
    this.showBusy();
    if (playing) this.visualizer.playbackStarted();
  }

  private renderRating(item: MediaItem, celebrate = false): void {
    const picker = ratingPicker({
      own: item.rating,
      summary: item.rating === null ? t("Oceń") : t("Twoja: {value}", { value: formatRating(item.rating) }),
      ariaLabel: t("Oceń utwór {title}", { title: item.title }),
      disabled: !this.can("can_rate"),
      onSelect: async (value) => {
        const summary = await updateRating(item, { rating: value });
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
      const summary = await updateRating(item, { favorite: !item.favorite });
      this.applyItemUpdate({ id: item.id, favorite: summary.user_favorite });
    } catch (error) {
      this.dock.flashStatus(failureText(error, t("Nie udało się zmienić ulubionych.")));
    }
  }

  private async downloadCurrent(): Promise<void> {
    const item = this.current();
    if (!item || !this.can("can_download_file")) return;
    try {
      await saveFile((await createFileTransfer(item.id, false)).url);
    } catch (error) {
      showToast(failureText(error, t("Nie udało się przygotować pobierania.")), "error");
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
   * Volume and mute where they belong: on the element while it plays on its own, and once the visualizer has
   * routed it through Web Audio on a gain after the analyser, the element left at full volume — the visualizers
   * see the music as it is, as Winamp's saw it, whatever the slider says.
   */
  private applyVolume(): void {
    const even = this.session.preferences?.level_loudness === false ? 1 : evenLoudness(this.current()?.gain);
    const level = this.volumeLevel * this.fade * even;
    if (this.volumeGain) {
      this.audio.volume = 1;
      this.audio.muted = false;
      this.volumeGain.gain.value = this.volumeMuted ? 0 : level;
    } else {
      this.audio.volume = level;
      this.audio.muted = this.volumeMuted;
    }
    this.dock.setVolume(this.volumeLevel, this.volumeMuted);
    // With the visualizer's audio graph in place the volume is a gain node's,
    // which works everywhere; until then it is the element's, which an iPhone ignores.
    this.dock.setVolumeControllable(this.volumeGain !== null || this.elementVolume);
  }
}
