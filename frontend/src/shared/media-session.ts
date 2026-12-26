/**
 * What the system is told about the music: the lock screen, the notification shade, a watch, the keyboard's media
 * keys, a car's display. Every call is guarded — the Media Session API is missing in an old browser and partial in
 * most — and none of them can throw into the player.
 */

interface TrackForSystem {
  title: string;
  artist?: string | null;
  album?: string | null;
}

interface SystemControls {
  play(): void;
  pause(): void;
  previous?(): void;
  next?(): void;
  /**
   * A film's ±10 s. Left out for music on purpose: where both kinds are offered, iOS draws these in place of
   * previous and next on the lock screen — and for music the next track is the button people reach for.
   */
  seekBy?(seconds: number): void;
  /** `fast` while the system's own bar is still being dragged. */
  seekTo(seconds: number, fast: boolean): void;
}

interface Playhead {
  duration: number;
  playbackRate: number;
  currentTime: number;
}

/**
 * What `setPositionState` may be given, or null when there is nothing to say yet: the call throws for a duration
 * that is not a positive number and for a position past the end, which a track is for an instant when it finishes.
 */
export function positionState(playhead: Playhead): { duration: number; playbackRate: number; position: number } | null {
  const { duration } = playhead;
  if (!Number.isFinite(duration) || duration <= 0) return null;
  const rate = Number.isFinite(playhead.playbackRate) && playhead.playbackRate > 0 ? playhead.playbackRate : 1;
  const position = Number.isFinite(playhead.currentTime) ? Math.min(duration, Math.max(0, playhead.currentTime)) : 0;
  return { duration, playbackRate: rate, position };
}

type Position = ReturnType<typeof positionState>;

/** Everything that has something to tell the system, the one it listens to last. */
const owners: SystemMedia[] = [];

/**
 * One thing that plays, as the system sees it: its name and cover, whether it plays, where it is, and what the
 * system's buttons do to it. A film takes the system over from the music and gives it back when it closes.
 */
export class SystemMedia {
  private metadata: MediaMetadata | null = null;
  private playing = false;
  private position: Position = null;

  public constructor(private readonly controls: SystemControls) {
    owners.push(this);
    this.tell();
  }

  /** The system goes back to whatever it listened to before. */
  public release(): void {
    const at = owners.indexOf(this);
    if (at < 0) return;
    owners.splice(at, 1);
    if (at === owners.length) owners[at - 1]?.tell();
  }

  /** The name, and the cover — the one the page shows; the system fetches it as this page would, session included. */
  public describe(track: TrackForSystem, coverUrl: string): void {
    if (typeof MediaMetadata !== "function") return;
    this.metadata = new MediaMetadata({
      title: track.title,
      artist: track.artist ?? "",
      album: track.album ?? "",
      artwork: [{ src: coverUrl }]
    });
    if (this.isHeard()) navigator.mediaSession.metadata = this.metadata;
  }

  public setPlaying(playing: boolean): void {
    this.playing = playing;
    if (this.isHeard()) navigator.mediaSession.playbackState = playing ? "playing" : "paused";
  }

  /** Told at the moments it changes course (something new, play, pause, a seek); the system counts on from there by itself. */
  public setPosition(playhead: Playhead): void {
    this.position = positionState(playhead);
    if (this.position && this.isHeard()) tellPosition(this.position);
  }

  private isHeard(): boolean {
    return owners[owners.length - 1] === this && "mediaSession" in navigator;
  }

  private tell(): void {
    if (!this.isHeard()) return;
    const session = navigator.mediaSession;
    const { controls } = this;
    session.metadata = this.metadata;
    session.playbackState = this.metadata === null ? "none" : this.playing ? "playing" : "paused";
    tellPosition(this.position);
    const seekBy = controls.seekBy?.bind(controls);
    const handlers: [MediaSessionAction, MediaSessionActionHandler | null][] = [
      ["play", () => controls.play()],
      ["pause", () => controls.pause()],
      ["previoustrack", controls.previous?.bind(controls) ?? null],
      ["nexttrack", controls.next?.bind(controls) ?? null],
      ["seekbackward", seekBy ? (details) => seekBy(-(details.seekOffset ?? 10)) : null],
      ["seekforward", seekBy ? (details) => seekBy(details.seekOffset ?? 10) : null],
      ["seekto", (details) => {
        if (typeof details.seekTime === "number") controls.seekTo(details.seekTime, details.fastSeek === true);
      }]
    ];
    // One at a time and guarded: a browser that does not know an action throws
    // for it, and that must not cost the ones it does know.
    for (const [action, handler] of handlers) {
      try { session.setActionHandler(action, handler); } catch { /* not offered by this browser */ }
    }
  }
}

function tellPosition(position: Position): void {
  if (typeof navigator.mediaSession.setPositionState !== "function") return;
  try {
    if (position) navigator.mediaSession.setPositionState(position);
    else navigator.mediaSession.setPositionState();
  } catch { /* refused for an instant; the next report corrects it */ }
}
