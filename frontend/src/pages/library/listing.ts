import { browseLibrary, getCollection, isAborted } from "../../shared/api";
import { randomId } from "../../shared/random-id";
import type {
  CollectionItemSort,
  CollectionPage,
  EmptyLibrary,
  LibraryDirectory,
  LibraryFilters,
  LibraryKind,
  LibraryPage,
  LibrarySort,
  MediaItem,
  UserCollection
} from "../../shared/types";

/** What came of asking. "superseded": something else was asked for meanwhile, and that is what to show. */
export type Outcome =
  | { came: "folder"; data: LibraryPage }
  | { came: "playlist"; data: CollectionPage; added: MediaItem[] }
  | { came: "empty library"; state: EmptyLibrary["state"] }
  | { came: "failure"; error: unknown }
  | { came: "superseded" };

/** What a library page lists: a folder, narrowed by a search and by filters, or a playlist. Nothing here draws. */
export class Listing {
  public directoryId: number | null = null;
  public directory: LibraryDirectory | null = null;
  public breadcrumbs: LibraryPage["breadcrumbs"] = [];
  /** The library's top folder, learned from the first listing: what "back to the library" opens. */
  public rootId: number | null = null;
  public searchText = "";
  /** How much the search and the filters found in the whole folder; null without them. */
  public found: number | null = null;
  public sort: LibrarySort = "path_asc";
  public seed = randomId();

  public playlistId: number | null = null;
  /** The open playlist as the server describes it; null until its first page has come. */
  public playlist: CollectionPage["collection"] | null = null;
  /** What was known of it before: the card it was opened from. */
  public card: Pick<UserCollection, "name" | "is_smart" | "is_owned"> | null = null;
  public items: MediaItem[] = [];
  /** The size of the playlist, not of the part that has been loaded. */
  public total = 0;
  public playlistSort: CollectionItemSort = "position";
  public playlistSeed = randomId();

  public page = 1;
  public hasMore = false;
  /** The view (`viewKey`) of the list on screen, which may be an older one than the controls show. */
  public shownView = "";
  public loading = false;
  private request = 0;
  private abort: AbortController | null = null;

  public constructor(
    private readonly kind: LibraryKind,
    public readonly filters: () => LibraryFilters,
    /** Settles when what is drawn beside the first folder has come too. */
    private readonly alongside: () => Promise<void>
  ) {}

  /** The listing is part of the folder: what was searched for, or what the filters let through. */
  public narrowed(): boolean {
    return this.searchText !== "" || Object.keys(this.filters()).length > 0;
  }

  /** What, besides the place and the search, decides how a folder's list looks. */
  public viewKey(): string {
    return JSON.stringify([this.sort, this.sort === "random" ? this.seed : "", this.filters()]);
  }

  public about(): Pick<UserCollection, "name" | "is_smart" | "is_owned"> {
    return this.playlist ?? this.card ?? { name: "", is_smart: false, is_owned: false };
  }

  /** From here on it is that playlist; `card` is what is known of it before it has been read. */
  public openPlaylist(id: number, card: UserCollection | null): void {
    this.playlistId = id;
    this.playlist = null;
    this.card = card;
    this.total = card?.item_count ?? 0;
    this.searchText = "";
    this.settleOrder();
  }

  public leavePlaylist(): void {
    this.playlistId = null;
    this.playlist = null;
    this.card = null;
    this.items = [];
    this.total = 0;
    this.searchText = "";
  }

  /** The listing as it is asked for now, or its next part. */
  public async load(append: boolean): Promise<Outcome> {
    this.giveUp();
    const request = this.request;
    const page = append ? this.page + 1 : 1;
    const view = this.viewKey();
    const { signal } = this.abort = new AbortController();
    this.loading = true;
    try {
      if (this.playlistId !== null) {
        const order = this.playlistSort === "random" ? { sort: this.playlistSort, shuffleSeed: this.playlistSeed } : { sort: this.playlistSort };
        const data = await getCollection(this.playlistId, page, 100, { ...order, signal });
        if (request !== this.request) return { came: "superseded" };
        if (data.collection.media_kind !== this.kind) throw new Error("collection kind mismatch");
        return this.takePlaylist(data, page, append);
      }
      const [data] = await Promise.all([
        browseLibrary(this.kind, this.directoryId, this.searchText, page, 48, this.sort, this.seed, this.filters(), signal),
        this.alongside()
      ]);
      if (request !== this.request) return { came: "superseded" };
      if ("state" in data) return { came: "empty library", state: data.state };
      this.page = page;
      this.shownView = view;
      if (!append) this.found = data.found;
      this.hasMore = data.has_more;
      this.directory = data.directory;
      this.directoryId = data.directory.id;
      this.setBreadcrumbs(data.breadcrumbs);
      return { came: "folder", data };
    } catch (error) {
      return isAborted(error) || request !== this.request ? { came: "superseded" } : { came: "failure", error };
    } finally {
      if (request === this.request) this.loading = false;
    }
  }

  /** What was asked for before is nobody's any more: its answer is thrown away, and its request ended. */
  public giveUp(): void {
    this.request += 1;
    this.loading = false;
    this.abort?.abort();
  }

  public setBreadcrumbs(breadcrumbs: LibraryPage["breadcrumbs"]): void {
    this.breadcrumbs = [...breadcrumbs];
    this.rootId = breadcrumbs[0]?.id ?? this.rootId;
  }

  private takePlaylist(data: CollectionPage, page: number, append: boolean): Outcome {
    this.page = page;
    this.hasMore = data.has_more;
    this.directory = null;
    this.directoryId = null;
    this.playlist = data.collection;
    this.total = data.total;
    this.settleOrder();
    // A list that changed between two parts may name a title twice.
    const known = new Set(append ? this.items.map(({ id }) => id) : []);
    const added = data.items.filter(({ id }) => !known.has(id));
    this.items = append ? [...this.items, ...added] : added;
    return { came: "playlist", data, added };
  }

  /** A list computed from rules has no order of its own; the server answers in title order. */
  private settleOrder(): void {
    if (this.about().is_smart && this.playlistSort === "position") this.playlistSort = "title_asc";
  }
}
