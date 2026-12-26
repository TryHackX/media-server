import { getCollection, getQueuePage, type ListingPlace } from "./api";
import type { AudioPlayer, QueueSource } from "./audio-player";
import type { MediaItem, QueuePage } from "./types";

/** Asks a queue's source for a window of it. */
export type QueueWindow = (place: ListingPlace) => Promise<QueuePage>;

/**
 * How to page through a source: every folder, search and playlist, shuffled or
 * not, is one listing with a fixed order, read by place.
 */
export function queueWindows(source: QueueSource): QueueWindow {
  if (source.kind === "directory") return (place) => getQueuePage(source.id, place, source);
  const sort = source.shuffleMode !== "off" ? "random" : source.collectionSort ?? "position";
  // A playlist answers with at most a hundred rows, whatever the player's window is.
  return (place) => getCollection(source.id, 1, 100, { sort, shuffleSeed: source.shuffleSeed, ...place });
}

/**
 * Give a queue put back from storage its way to the rest of the listing: that is
 * a function, and a function does not survive `localStorage`.
 *
 * It runs from the shell on every page, because the player outlives them all.
 */
export function restoreQueueWindows(player: AudioPlayer): void {
  const source = player.queueSourceInfo();
  if (!source || player.hasQueueWindows()) return;
  // Stored before a folder played in its page's order: its places mean nothing now.
  if (source.kind === "directory" && source.sort === undefined) {
    void player.resumed().then(async () => {
      if (player.queueSourceInfo() !== source) return;
      await playSource(player, source, { start: player.currentItem(), autoplay: player.isPlaying(), context: player.queueContextLabel() });
    }).catch(() => undefined);
    return;
  }
  player.setQueueWindows(queueWindows(source));
  // A playlist queued by an older build carries no name, so the dock could only
  // say "Playlista". One small request fills it in, once; a failure costs nothing.
  if (source.kind === "collection" && source.label === undefined) {
    void getCollection(source.id, 1, 1)
      .then((data) => {
        if (player.queueSourceInfo() !== source) return;
        player.setQueueSource({ ...source, label: data.collection.name, smart: data.collection.is_smart });
      })
      .catch(() => undefined);
  }
}

/** The queue asked for last, by whoever asked: an answer to an earlier one is thrown away. */
let latest = 0;

export type PlayOutcome = "playing" | "empty" | "superseded";

/**
 * Play a folder, a search or a playlist, from its beginning or from one track.
 *
 * The track that was picked sounds at once, as a queue of one; the window of the
 * listing it stands in follows. In a fresh shuffle, or when the listing no longer
 * holds it, it stays at the head. The one thing nobody waits for is the sound.
 */
export async function playSource(
  player: AudioPlayer,
  asked: QueueSource,
  options: {
    start?: MediaItem | null;
    /** The track to start from when only its number is known (another device's queue), and its place if it is gone. */
    startId?: number | null;
    offset?: number;
    /** Where that track starts, in seconds; a track that is already playing carries on without it. */
    resumeSeconds?: number;
    autoplay?: boolean;
    context: string;
  }
): Promise<PlayOutcome> {
  const request = ++latest;
  const source: QueueSource = asked.kind === "directory" ? { ...asked, sort: asked.sort ?? "path_asc" } : asked;
  const { start = null, context, resumeSeconds } = options;
  let { autoplay = true } = options;
  if (start && player.currentItem()?.id === start.id && resumeSeconds === undefined) {
    if (autoplay) player.playPrepared();
  } else if (start) {
    await player.setQueue([start], start.id, autoplay, { offset: 0, total: 1, context, resumeSeconds });
    if (request !== latest) return "superseded";
  }
  const startId = start?.id ?? options.startId ?? undefined;
  const windows = queueWindows(source);
  // A new shuffle is dealt behind the track that plays; anything else is a listing it has a place in.
  const dealt = start !== null && source.shuffleMode !== "off";
  const around = dealt ? undefined : startId;
  let page: QueuePage;
  try {
    page = await windows({ offset: options.offset ?? 0, around });
  } catch (error) {
    // Nobody waits for this one any more: its failure is no news either.
    if (request !== latest) return "superseded";
    throw error;
  }
  if (request !== latest) return "superseded";
  const listed = !dealt && page.items.some((item) => item.id === startId);
  const items = start && !listed ? [start, ...page.items.filter((item) => item.id !== start.id)] : page.items;
  if (items.length === 0) return "empty";
  // Paused while the window was on its way: it stays paused.
  if (start) autoplay = player.isPlaying();
  await player.setQueue(items, startId, autoplay, {
    offset: page.offset,
    total: page.total,
    context,
    ...(!start && listed ? { resumeSeconds } : {})
  });
  player.setQueueSource(source);
  player.setQueueWindows(windows);
  return "playing";
}
