import type { AudioPlayer } from "../../shared/audio-player";
import { t } from "../../shared/i18n";
import type { CollectionItemSort, LibraryDirectory, LibraryFilters, QueueSourceState as QueueSource, UserCollection } from "../../shared/types";
import type { Listing } from "./listing";

/** A folder as a queue, in the order the page lists it. */
export function folderSource(player: AudioPlayer, listing: Listing, folder: LibraryDirectory, query = "", filters: LibraryFilters = {}): QueueSource {
  const { mode, seed } = player.nextQueueShuffle("directory");
  return {
    kind: "directory",
    id: folder.id,
    query,
    filters,
    sort: listing.sort === "random" ? "path_asc" : listing.sort,
    shuffleMode: mode,
    shuffleSeed: seed,
    // What the dock names as the source: the query, the folder, or nothing for the whole library.
    label: query || (folder.relative_path ? folder.name : "")
  };
}

export function playlistSource(
  player: AudioPlayer,
  list: Pick<UserCollection, "id" | "name" | "is_smart" | "owner_name" | "queue_rating" | "queue_favorite">,
  sort: CollectionItemSort,
  sortSeed = ""
): QueueSource {
  const { mode, seed } = player.nextQueueShuffle("collection");
  return {
    kind: "collection",
    id: list.id,
    query: "",
    shuffleMode: mode,
    shuffleSeed: mode === "off" && sort === "random" ? sortSeed : seed,
    collectionSort: sort,
    // The list's display rules travel with the queue: the dock keeps to them after the page has moved on.
    queueRating: list.queue_rating,
    queueFavorite: list.queue_favorite,
    ownerName: list.owner_name,
    label: list.name,
    smart: list.is_smart
  };
}

/** What is on screen, as a queue: the open playlist, or the folder with its search and filters. */
export function shownSource(player: AudioPlayer, listing: Listing): QueueSource | null {
  if (listing.playlist !== null) return playlistSource(player, listing.playlist, listing.playlistSort, listing.playlistSeed);
  return listing.directory ? folderSource(player, listing, listing.directory, listing.searchText, listing.filters()) : null;
}

/** What the queue panel says it plays from. */
export function sourceName(source: QueueSource): string {
  const name = source.label ?? "";
  if (source.kind === "collection") return t(source.smart ? "Playlista inteligentna: {name}" : "Playlista: {name}", { name });
  if (source.query) return t("Wyniki wyszukiwania: „{query}”", { query: source.query });
  return name ? t("Folder: {name}", { name }) : t("Wszystkie utwory");
}
