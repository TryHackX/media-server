import {
  ApiError,
  createArchiveTransfer,
  createCollectionArchive,
  createDirectoryArchive,
  createSearchArchive,
  failureText,
  getCollections,
  getLibraryItem,
  moveCollectionItem
} from "../shared/api";
import { openCollectionPicker } from "../shared/collection-picker";
import { appUrl } from "../shared/config";
import { arrive, el } from "../shared/dom";
import { formatCount } from "../shared/format";
import { icon } from "../shared/icons";
import { t, tn } from "../shared/i18n";
import { MediaViewer } from "../shared/media-viewer";
import { can, canAccessLibrary, canEditMetadata } from "../shared/permissions";
import { renamePlace } from "../shared/places";
import { sameListing } from "../shared/player-state";
import { playSource } from "../shared/queue-loaders";
import { mountShell, openMetadataEditor } from "../shared/shell";
import { showToast } from "../shared/toast";
import type { ArchiveTransfer, CollectionPage, EmptyLibrary, LibraryDirectory, LibraryKind, LibraryPage, MediaItem, QueueSourceState as QueueSource, UserCollection } from "../shared/types";
import { folderCard, itemCard, playlistCard, type CardContext } from "./library/cards";
import { openCoverDialog } from "./library/cover-dialog";
import { createLibraryFilters } from "./library/filters";
import { createGridWindow, markCard } from "./library/grid-window";
import { Listing } from "./library/listing";
import { readAddress, recordPlace, standAt } from "./library/places";
import { createPreviews } from "./library/previews";
import { folderSource, playlistSource, shownSource, sourceName } from "./library/sources";
import { createToolbar } from "./library/toolbar";
import { submitArchive } from "./library/transfers";

interface PageOptions {
  kind: LibraryKind;
  title: string;
  eyebrow: string;
  archiveName: string;
}

/** A folder put away as it was, cards and all, for coming back to. */
interface KeptFolder {
  directory: LibraryDirectory;
  breadcrumbs: LibraryPage["breadcrumbs"];
  page: number;
  hasMore: boolean;
  searchText: string;
  view: string;
  found: number | null;
  cards: HTMLElement[];
  start: number;
  scrollY: number;
}
/** Each holds its cards: a long visit would otherwise pin every folder's in memory for good. */
const MOST_KEPT = 8;

export async function mountLibraryPage(options: PageOptions): Promise<void> {
  const shell = await mountShell(options.kind, options.title, options.eyebrow);
  const { session, player } = shell;
  if (!canAccessLibrary(session, options.kind)) {
    shell.content.append(el("div", { className: "notice notice--error", text: t("Ta biblioteka jest niedostępna dla Twojej grupy uprawnień.") }));
    return;
  }
  const rights = {
    downloadFile: can(session, "can_download_file"),
    downloadSelection: can(session, "can_download_selection"),
    downloadFolder: can(session, "can_download_folder"),
    downloadLibrary: can(session, "can_download_library"),
    rate: can(session, "can_rate"),
    favorite: can(session, "can_favorite"),
    collections: can(session, "can_create_collections"),
    share: can(session, "can_share"),
    editTags: canEditMetadata(session),
    guestLinks: session.settings.guest_links_enabled === true
  };
  const viewer = new MediaViewer(session, () => player.pause());
  let disposed = false;
  /** Everything this page hangs on the document; gone with the page. */
  const pageEvents = new AbortController();
  const { signal } = pageEvents;
  document.addEventListener("media:route-will-change", () => {
    disposed = true;
    previews.dispose();
    gridWindow.dispose();
    listing.giveUp();
    window.clearTimeout(nextLook);
    window.clearTimeout(searchTimer);
    pageEvents.abort();
    void viewer.destroy();
  }, { once: true });

  /** This library's own address; history entries under it are the page's to answer (see the popstate handler). */
  const libraryPath = window.location.pathname;
  const arrived = readAddress(window.location.search);
  const selected = new Set<number>();

  // --- The playlists shown beside the folders ---------------------------------------
  let playlists: UserCollection[] = [];
  let playlistsCounted = false;
  // The names travel with the first listing; what takes the server longer comes to the cards that show it (countPlaylists).
  const readPlaylists = async (): Promise<void> => {
    if (!rights.collections && !can(session, "can_browse_collections")) return;
    const list = await getCollections(options.kind, { namesOnly: true }).catch(() => null);
    if (!list) return;
    playlists = list;
    playlistsCounted = false;
  };
  const playlistsRead = readPlaylists();
  document.addEventListener("media:collections-changed", () => void readPlaylists(), { signal });

  const listing = new Listing(options.kind, () => filterBar.current(), () => playlistsRead);
  listing.playlistId = arrived.playlist;
  listing.directoryId = arrived.directory;
  listing.searchText = arrived.query;
  listing.sort = options.kind === "music" ? session.settings.music_sort : session.settings.movies_sort;
  /**
   * The next listing is a new place (the first paint, a folder walked into, a playlist opened) rather than the same
   * place drawn again (a search, a sort, a filter): it gets placeholders while it loads and arrives with the stagger.
   */
  let newPlace = true;

  // --- What stands over the grid ------------------------------------------------------
  const search = el("input", { className: "topbar-search", attrs: { type: "search", placeholder: t("Szukaj w bibliotece…"), "aria-label": t("Szukaj"), value: arrived.query } });
  const searchField = el("div", { className: "search-field" }, icon("search"), search);
  shell.actions.append(searchField);
  let searchTimer = 0;
  search.addEventListener("input", () => {
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => {
      listing.searchText = search.value.trim();
      const url = new URL(window.location.href);
      if (listing.searchText) url.searchParams.set("q", listing.searchText);
      else url.searchParams.delete("q");
      renamePlace(url);
      void load(false);
    }, 250);
  });
  const filterBar = createLibraryFilters({
    kind: options.kind,
    route: new URLSearchParams(window.location.search),
    holdRoom: arrived.playlist === null,
    shouldRemember: () => listing.playlistId === null,
    onChange: () => void load(false),
    isGone: () => disposed
  });
  const toolbar = createToolbar({
    kind: options.kind, listing, selected, rights, filterToggle: filterBar.toggle, signal,
    reload: () => void load(false),
    play: () => {
      const source = shownSource(player, listing);
      if (!source) return;
      // The queue is this very listing already: "play" means go on, not start over.
      if (player.currentItem() && sameListing(player.queueSourceInfo(), source)) player.playPrepared();
      else void play(source);
    },
    archive: () => archive(),
    archiveSelected: () => createArchiveTransfer([...selected], options.archiveName)
      .then(reportArchive, (error: unknown) => showToast(failureText(error, t("Nie udało się przygotować archiwum wybranych plików.")), "error")),
    changeCover: () => {
      if (listing.playlistId !== null) openCoverDialog(listing.playlistId, listing.playlist?.has_artwork === true, async () => { await load(false); });
    }
  });
  const breadcrumbs = el("nav", { className: "breadcrumbs", attrs: { "aria-label": t("Ścieżka folderu") } });
  const feedback = el("div", { className: "hidden", attrs: { role: "status", "aria-live": "polite" } });
  const grid = el("section", { className: `media-grid media-grid--${options.kind}`, attrs: { "aria-label": t(options.title) } });
  shell.content.append(breadcrumbs, toolbar.element, filterBar.wrapper, feedback, grid);

  /** Show the controls that belong to the view being looked at: a playlist is read whole, so there is nothing to search or filter. */
  const syncControls = (): void => {
    const folder = listing.playlistId === null;
    searchField.classList.toggle("hidden", !folder);
    filterBar.setVisible(folder);
    toolbar.sync();
  };
  /** There is no listing here to sort, search, play or download; syncControls brings the controls back with the next one. */
  const hideControls = (): void => {
    toolbar.hide();
    searchField.classList.add("hidden");
    filterBar.setVisible(false);
  };
  syncControls();

  // --- Downloads ------------------------------------------------------------------------
  /** Start the download and say what the group's whitelist left behind. */
  const reportArchive = (transfer: ArchiveTransfer): void => {
    submitArchive(transfer);
    if (!transfer.skipped) return;
    showToast(tn(transfer.count, {
      one: "Pobieranie {count} pliku. Pominięto {skipped} — Twoja grupa nie może pobierać tych rozszerzeń.",
      few: "Pobieranie {count} plików. Pominięto {skipped} — Twoja grupa nie może pobierać tych rozszerzeń.",
      many: "Pobieranie {count} plików. Pominięto {skipped} — Twoja grupa nie może pobierać tych rozszerzeń."
    }, { skipped: formatCount(transfer.skipped) }));
  };
  /** What is on screen as one file: the playlist, the results, or the folder. */
  const archive = async (): Promise<void> => {
    const { directory, playlistId, searchText } = listing;
    try {
      if (playlistId !== null) reportArchive(await createCollectionArchive(playlistId, `${listing.about().name}.zip`));
      else if (directory && listing.narrowed()) {
        reportArchive(await createSearchArchive(options.kind, directory.id, searchText, listing.filters(), `${t("wyniki")}-${searchText || directory.name}.zip`));
      } else if (directory) reportArchive(await createDirectoryArchive(options.kind, directory.id, `${directory.name}.zip`));
    } catch (error) {
      showToast(failureText(error, playlistId !== null
        ? t("Playlista jest pusta albo przekracza limit 1000 plików ZIP.")
        : t("Folder jest pusty albo przekracza limit 1000 plików ZIP.")), "error");
    }
  };

  // --- When there is no listing -----------------------------------------------------------
  const clearFailure = (): void => {
    feedback.className = "hidden";
    feedback.replaceChildren();
  };
  /** A listing that did not come: why, and the one thing that helps — asking again, or going where there is something. */
  const showLoadFailure = (error: unknown): void => {
    const refused = error instanceof ApiError && [403, 404].includes(error.status);
    const way = refused
      ? el("a", { className: "button button--secondary", attrs: { href: libraryPath } }, t("Przejdź do biblioteki"))
      : el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("refresh"), t("Spróbuj ponownie"));
    if (refused) hideControls();
    else way.addEventListener("click", () => void load(false));
    toolbar.forget();
    feedback.className = "notice notice--error notice--action";
    feedback.replaceChildren(el("span", { text: failureText(error, t("Nie udało się pobrać biblioteki.")) }), way);
  };
  /** A library with nothing in it yet is no failure. While its first scan runs, the page looks again by itself. */
  let nextLook = 0;
  const showEmptyLibrary = (state: EmptyLibrary["state"]): void => {
    hideControls();
    grid.removeAttribute("aria-busy");
    grid.replaceChildren(el("div", { className: "empty-state", attrs: { role: "status" } }, el("p", {
      text: state === "first_scan"
        ? t("Trwa pierwszy skan. Pliki pojawią się tutaj, gdy się skończy.")
        : t("Ta biblioteka nie ma jeszcze folderu z plikami. Dodaje się go w kreatorze instalacji.")
    })));
    if (state === "first_scan") nextLook = window.setTimeout(() => void load(false), 15_000);
  };
  /** Placeholders in the shape of what is coming, so the page does not jump when it does. */
  const drawSkeleton = (): void => {
    grid.setAttribute("aria-busy", "true");
    grid.replaceChildren(...Array.from({ length: 12 }, () => el(
      "div",
      { className: "media-card media-card--skeleton", attrs: { "aria-hidden": "true" } },
      el("div", { className: "media-card__preview skeleton" }),
      el("div", { className: "media-card__body" }, el("span", { className: "skeleton skeleton--line" }), el("span", { className: "skeleton skeleton--line skeleton--short" }))
    )));
  };

  // --- From place to place --------------------------------------------------------------------
  const kept = new Map<number, KeptFolder>();
  const rememberFolder = (): void => {
    const { directory } = listing;
    if (!directory || listing.playlistId !== null) return;
    kept.delete(directory.id);
    kept.set(directory.id, {
      directory, breadcrumbs: listing.breadcrumbs, page: listing.page, hasMore: listing.hasMore, searchText: listing.searchText, view: listing.shownView,
      found: listing.found, cards: [...gridWindow.cards], start: gridWindow.start, scrollY: window.scrollY
    });
    while (kept.size > MOST_KEPT) kept.delete(kept.keys().next().value!);
  };
  const putBack = (folder: KeptFolder): void => {
    // Whatever is still loading belongs to the folder being left: its answer could replace the one just drawn.
    listing.giveUp();
    clearFailure();
    grid.removeAttribute("aria-busy");
    Object.assign(listing, {
      directory: folder.directory, directoryId: folder.directory.id, page: folder.page, hasMore: folder.hasMore, shownView: folder.view, found: folder.found
    });
    listing.setBreadcrumbs(folder.breadcrumbs);
    // Ticked before the folder was left: the set was emptied on the way.
    selected.clear();
    for (const card of folder.cards) for (const tick of card.querySelectorAll<HTMLInputElement>(".media-check input")) tick.checked = false;
    syncControls();
    gridWindow.cards = [...folder.cards];
    gridWindow.start = folder.start;
    drawBreadcrumbs();
    // Kept from before: what is playing may have changed since.
    markPlaying(player.currentItem()?.id ?? null);
    gridWindow.draw();
    toolbar.summarise();
    window.requestAnimationFrame(() => window.scrollTo({ top: folder.scrollY, behavior: "auto" }));
  };
  const settleAt = async (fresh: boolean): Promise<void> => {
    selected.clear();
    newPlace = true;
    await load(false);
    if (!disposed) standAt(fresh);
  };

  const goToFolder = async (id: number, record = true, query?: string): Promise<void> => {
    if (listing.directory && listing.directory.id !== id) rememberFolder();
    const before = kept.get(id);
    const folder = before && before.view === listing.viewKey() && (query === undefined || before.searchText === query) ? before : undefined;
    listing.searchText = search.value = folder?.searchText ?? query ?? "";
    if (record) recordPlace({ directory: id === listing.rootId ? null : id, query: listing.searchText });
    if (folder) {
      putBack(folder);
      return;
    }
    listing.directoryId = id;
    await settleAt(record);
  };
  /** A playlist is a view of this library: the page stays. `card` is what is known of it already; the listing brings the rest. */
  const openPlaylist = (id: number, card: UserCollection | null, record: boolean): void => {
    rememberFolder();
    listing.openPlaylist(id, card);
    search.value = "";
    syncControls();
    if (record) recordPlace({ playlist: id });
    void settleAt(record);
  };
  /** Back to browsing folders, to `target` or the library's top; whatever the playlist is playing keeps playing. */
  const leavePlaylist = async (target: number | null = null, record = true): Promise<void> => {
    if (listing.playlistId === null) return;
    listing.leavePlaylist();
    search.value = "";
    syncControls();
    const folder = target ?? listing.rootId;
    if (folder !== null) {
      await goToFolder(folder, record);
      return;
    }
    // Opened straight on a playlist: the library's top folder is not known yet.
    if (record) recordPlace({});
    listing.directoryId = null;
    await settleAt(record);
  };
  // Back and Forward inside this library.
  document.addEventListener("media:popstate", (event) => {
    if (window.location.pathname !== libraryPath) return;
    event.preventDefault();
    const wanted = readAddress(window.location.search);
    if (wanted.playlist !== null) {
      if (listing.playlistId !== wanted.playlist) openPlaylist(wanted.playlist, null, false);
      return;
    }
    filterBar.adopt(new URLSearchParams(window.location.search));
    if (listing.playlistId !== null) {
      void leavePlaylist(wanted.directory, false);
      return;
    }
    const folder = wanted.directory ?? listing.rootId;
    if (folder !== null && (listing.directory?.id !== folder || listing.searchText !== wanted.query || listing.shownView !== listing.viewKey())) {
      void goToFolder(folder, false, wanted.query);
    }
  }, { signal });

  const crumb = (text: string, press: () => void): HTMLElement => {
    const button = el("button", { attrs: { type: "button" }, text });
    button.addEventListener("click", press);
    return button;
  };
  const drawBreadcrumbs = (): void => {
    const { playlist } = listing;
    // A playlist sits inside its library, under the person who made it: Music > owner > playlist.
    const trail = playlist
      ? [
          crumb(t(options.title), () => void leavePlaylist()),
          ...(playlist.owner_name ? [el("a", { attrs: { href: appUrl(`account/${encodeURIComponent(playlist.owner_name)}/`) }, text: playlist.owner_name })] : []),
          el("span", { text: playlist.name })
        ]
      : listing.breadcrumbs.map(({ id, name }, index) => crumb(index === 0 ? t(options.title) : name, () => void goToFolder(id)));
    breadcrumbs.replaceChildren(...trail.flatMap((part, index) => index === 0 ? [part] : [icon("chevron"), part]));
  };

  // --- Playing ------------------------------------------------------------------------------------
  /** Builds under way. The play button waits for all of them, not for whichever started last. */
  let queueBuilds = 0;
  const play = async (source: QueueSource, start: MediaItem | null = null): Promise<void> => {
    queueBuilds += 1;
    toolbar.playButton.disabled = true;
    try {
      const outcome = await playSource(player, source, { start, context: sourceName(source) });
      if (outcome === "empty") showToast(source.kind === "collection" ? t("Ta playlista jest pusta.") : t("Ten folder nie zawiera utworów."), "error");
    } catch (error) {
      showToast(failureText(error, source.kind === "collection" ? t("Nie udało się odtworzyć playlisty.") : t("Nie udało się pobrać kolejki.")), "error");
    } finally {
      queueBuilds -= 1;
      toolbar.playButton.disabled = queueBuilds > 0;
    }
  };

  // --- The grid --------------------------------------------------------------------------------------
  const previews = createPreviews();
  const cards: CardContext = {
    kind: options.kind,
    rights,
    previews,
    player,
    selected,
    selectionChanged: () => toolbar.summarise(),
    reportArchive,
    openFolder: (folder) => void goToFolder(folder.id),
    playFolder: (folder) => void play(folderSource(player, listing, folder)),
    enterCollection: (list) => openPlaylist(list.id, list, true),
    playCollection: (list) => play(playlistSource(player, list, list.is_smart ? "title_asc" : "position")),
    openItem: (item) => {
      const source = item.media_kind === "audio" ? shownSource(player, listing) : null;
      if (source) void play(source, item);
      else void viewer.open(item);
    },
    addToCollection: openCollectionPicker,
    editTags: openMetadataEditor,
    moveItem: (item, delta) => void moveItem(item.id, delta)
  };
  const gridWindow = createGridWindow({
    grid,
    previews,
    emptyText: () => (listing.playlistId !== null ? t("Ta kolekcja jest pusta.") : t("Brak pozycji w tym folderze.")),
    hasMore: () => listing.hasMore,
    loadNextPage: () => load(true)
  });
  /** The card of the track that is playing says so: three bars over its cover (styles/cards.css). */
  const markPlaying = (id: number | null): void => {
    for (const card of gridWindow.cards) card.classList.toggle("is-playing", id !== null && card.dataset.mediaId === String(id));
  };
  document.addEventListener("media:track-changed", (event) => {
    markPlaying((event as CustomEvent<{ id?: number }>).detail?.id ?? null);
  }, { signal });

  /** A listing on screen: cards that joined it fade in and nothing more, for the stagger is for a new place. */
  const drawCards = (drawn: HTMLElement[], append: boolean): void => {
    if (append) {
      for (const card of drawn) card.dataset.appended = "true";
      window.setTimeout(() => { for (const card of drawn) delete card.dataset.appended; }, 400);
      gridWindow.cards.push(...drawn);
    } else {
      gridWindow.cards = drawn;
      gridWindow.start = 0;
      selected.clear();
      drawBreadcrumbs();
    }
    syncControls();
    gridWindow.draw();
    if (!append) {
      grid.removeAttribute("aria-busy");
      if (newPlace) arrive(grid);
      newPlace = false;
    }
    toolbar.summarise();
  };
  const drawFolder = (data: LibraryPage, append: boolean): void => {
    const drawn: HTMLElement[] = [];
    // "Wszystkie utwory" plays the whole folder, which contradicts a filtered view.
    const top = options.kind === "music" && data.directory.relative_path === "" && data.page === 1 && !listing.narrowed();
    if (top) {
      drawn.push(markCard(folderCard(cards, { ...data.directory, name: t("Wszystkie utwory") }, true), `all:${data.directory.id}`));
      for (const list of [...playlists].sort((left, right) => left.name.localeCompare(right.name, "pl"))) {
        drawn.push(markCard(playlistCard(cards, list), `playlist:${list.id}`));
      }
    }
    for (const folder of data.directories) drawn.push(markCard(folderCard(cards, folder), `folder:${folder.id}`));
    const cover = { folderPreview: data.directory.preview_media_item_id, folderPreviewKind: data.directory.preview_kind };
    for (const item of data.items) drawn.push(markCard(itemCard(cards, item, cover), `item:${item.id}`));
    drawCards(drawn, append);
    if (top) void countPlaylists();
  };
  const drawPlaylist = ({ collection }: CollectionPage, items: MediaItem[], append: boolean): void => {
    // In the caller's own hand-arranged list every card can be moved up and down, while that order is on screen.
    const reorder = collection.is_owned && !collection.is_smart && rights.collections && listing.playlistSort === "position";
    drawCards(items.map((item) => markCard(itemCard(cards, item, { folderPreview: null, folderPreviewKind: null, reorder }), `item:${item.id}`)), append);
  };
  /** The covers, stars and sizes of the playlists on screen, once a visit. */
  const countPlaylists = async (): Promise<void> => {
    if (playlistsCounted || playlists.length === 0) return;
    playlistsCounted = true;
    try {
      playlists = await getCollections(options.kind);
      gridWindow.cards = gridWindow.cards.map((card) => {
        const list = playlists.find(({ id }) => String(id) === card.dataset.collectionId);
        return list && !card.contains(document.activeElement) ? markCard(playlistCard(cards, list), `playlist:${list.id}`) : card;
      });
      gridWindow.draw();
    } catch {
      playlistsCounted = false;
    }
  };
  let moving = false;
  const moveItem = async (id: number, delta: -1 | 1): Promise<void> => {
    const { items, playlistId } = listing;
    const index = items.findIndex((item) => item.id === id), target = index + delta;
    if (playlistId === null || moving || index < 0 || target < 0 || target >= items.length) return;
    moving = true;
    try {
      await moveCollectionItem(playlistId, id, delta < 0 ? "up" : "down");
      const drawn = gridWindow.cards;
      [items[index], items[target]] = [items[target]!, items[index]!];
      [drawn[index], drawn[target]] = [drawn[target]!, drawn[index]!];
      gridWindow.draw();
    } catch (error) {
      showToast(failureText(error, t("Nie udało się zmienić kolejności playlisty.")), "error");
    } finally {
      moving = false;
    }
  };

  /** The listing as it is asked for now, or its next part; false when it did not come. */
  const load = async (append: boolean): Promise<boolean> => {
    if (append && listing.loading) return true;
    window.clearTimeout(nextLook);
    clearFailure();
    // A new place shows the shape of what is coming once the wait is long enough to notice; the same one keeps its cards.
    const placeholder = !append && newPlace ? window.setTimeout(drawSkeleton, 150) : 0;
    const outcome = await listing.load(append);
    window.clearTimeout(placeholder);
    if (outcome.came === "folder") drawFolder(outcome.data, append);
    else if (outcome.came === "playlist") drawPlaylist(outcome.data, outcome.added, append);
    else if (outcome.came === "empty library") showEmptyLibrary(outcome.state);
    if (outcome.came !== "failure") return true;
    if (append) return false;
    grid.removeAttribute("aria-busy");
    if (newPlace) {
      gridWindow.cards = [];
      grid.replaceChildren();
    }
    showLoadFailure(outcome.error);
    return false;
  };

  // An address that carries filters is a filtered view: the first listing waits for the controls, so it is asked for once, with them.
  if (arrived.playlist === null && filterBar.inAddress) await filterBar.mounted;
  // A link to one title opens it, in the folder it lies in unless the address names a place of its own.
  const linked = arrived.title === null ? null : await getLibraryItem(options.kind, arrived.title).catch((error: unknown) => {
    if (!disposed) showToast(failureText(error, t("Nie udało się pobrać biblioteki.")), "error");
    return null;
  });
  if (disposed) return;
  if (linked && linked.directory_id !== null && arrived.playlist === null && arrived.directory === null && arrived.query === "") {
    listing.directoryId = linked.directory_id;
    const url = new URL(window.location.href);
    url.searchParams.set("directory", String(linked.directory_id));
    renamePlace(url);
  }
  await load(false);
  if (linked && !disposed) cards.openItem(linked.item);
}
