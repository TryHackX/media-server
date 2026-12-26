import { collectionExportUrl } from "../../shared/api";
import { el } from "../../shared/dom";
import { formatBytes } from "../../shared/format";
import { icon, type IconName } from "../../shared/icons";
import { t, tn } from "../../shared/i18n";
import { randomId } from "../../shared/random-id";
import type { CollectionItemSort, LibraryKind, LibrarySort } from "../../shared/types";
import type { Listing } from "./listing";

interface ToolbarOptions {
  kind: LibraryKind;
  listing: Listing;
  selected: ReadonlySet<number>;
  /** A whole folder (a playlist counts as one), a ticked set, the library's root, and a cover for one's own playlist. */
  rights: { downloadFolder: boolean; downloadSelection: boolean; downloadLibrary: boolean; collections: boolean };
  /** The switch of the filters, which stands in the row on a phone. */
  filterToggle: HTMLElement;
  /** The listeners on the document go with the page. */
  signal: AbortSignal;
  reload(): void;
  play(): void;
  archive(): Promise<void>;
  archiveSelected(): Promise<void>;
  changeCover(): void;
}

export interface LibraryToolbar {
  element: HTMLElement;
  playButton: HTMLButtonElement;
  /** Show the controls that belong to the view being looked at. */
  sync(): void;
  /** How much there is here, or how much is ticked. */
  summarise(): void;
  /** Nothing to sort, play or download; `sync` brings the row back. */
  hide(): void;
  forget(): void;
}

const option = (text: string, value: string): HTMLOptionElement => el("option", { text, attrs: { value } });

function storedChoice<T extends string>(key: string, select: HTMLSelectElement, fallback: T): T {
  const stored = localStorage.getItem(key);
  return (Array.from(select.options).some(({ value }) => value === stored) ? stored : fallback) as T;
}

export function createToolbar(options: ToolbarOptions): LibraryToolbar {
  const { kind, listing, rights, selected } = options;
  const summary = el("span", { className: "library-toolbar__summary", text: t("Ładowanie biblioteki…") });
  const folderSort = el("select", { className: "input library-sort", attrs: { "aria-label": t("Sortowanie biblioteki") } },
    option(t("Po kolei"), "path_asc"), option(t("A–Z"), "title_asc"), option(t("Z–A"), "title_desc"), option(t("Najwięcej odtworzeń"), "plays_desc"),
    option(t("Najwyższa średnia ocena"), "rating_desc"), option(t("Najwięcej ocen"), "rating_count_desc"), option(t("Największy rozmiar"), "size_desc"),
    option(t("Najdłuższe"), "duration_desc"), option(t("Najkrótsze"), "duration_asc"), option(t("Losowo (foldery)"), "random"));
  // A playlist holds tracks, not folders: no folder shuffle and no "largest first". Its own order only a list arranged by hand has.
  const byHand = option(t("Kolejność playlisty"), "position");
  const playlistSort = el("select", { className: "input library-sort hidden", attrs: { "aria-label": t("Sortowanie playlisty") } },
    byHand, option(t("A–Z"), "title_asc"), option(t("Z–A"), "title_desc"), option(t("Moja ocena"), "own_rating_desc"), option(t("Średnia ocena"), "rating_desc"),
    option(t("Najwięcej odtworzeń"), "plays_desc"), option(t("Ostatnio dodane"), "added_desc"), option(t("Losowo"), "random"));
  const FOLDER_SORT = `media-${kind}-sort`, PLAYLIST_SORT = "media-collection-sort";
  listing.sort = folderSort.value = storedChoice<LibrarySort>(FOLDER_SORT, folderSort, listing.sort);
  listing.playlistSort = storedChoice<CollectionItemSort>(PLAYLIST_SORT, playlistSort, listing.playlistSort);
  /** A fresh seed each time, so choosing the random order again deals it again. */
  const deal = (): void => {
    if (listing.playlistId !== null) listing.playlistSeed = randomId();
    else listing.seed = randomId();
  };
  folderSort.addEventListener("change", () => {
    listing.sort = folderSort.value as LibrarySort;
    localStorage.setItem(FOLDER_SORT, listing.sort);
    deal();
    sync();
    options.reload();
  });
  playlistSort.addEventListener("change", () => {
    listing.playlistSort = playlistSort.value as CollectionItemSort;
    localStorage.setItem(PLAYLIST_SORT, listing.playlistSort);
    deal();
    sync();
    options.reload();
  });
  const reshuffle = el("button", { className: "button button--secondary", attrs: { type: "button", title: t("Wylosuj kolejność ponownie") } },
    icon("shuffle"), el("span", { className: "sr-only", text: t("Wylosuj ponownie") }));
  reshuffle.addEventListener("click", () => {
    deal();
    options.reload();
  });

  const playLabel = el("span", { className: "library-toolbar__play-label" });
  const playButton = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("play"), playLabel,
    // What a narrow phone shows instead of the whole phrase; the button's name, for a screen reader, stays the phrase.
    el("span", { className: "library-toolbar__play-short", text: t("Odtwórz"), attrs: { "aria-hidden": "true" } }));
  playButton.addEventListener("click", options.play);
  const secondary = (glyph: IconName, label: string | HTMLElement): HTMLButtonElement =>
    el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon(glyph), typeof label === "string" ? el("span", { text: label }) : label);
  const archiveLabel = el("span");
  const archive = secondary("archive", archiveLabel);
  archive.addEventListener("click", () => {
    archive.disabled = true;
    void options.archive().finally(() => { archive.disabled = false; });
  });
  const archiveSelected = secondary("check", t("Pobierz wybrane"));
  archiveSelected.classList.add("library-toolbar__selected", "hidden");
  archiveSelected.addEventListener("click", () => {
    archiveSelected.disabled = true;
    void options.archiveSelected().finally(summarise);
  });
  const cover = secondary("image", t("Okładka playlisty"));
  cover.addEventListener("click", options.changeCover);
  // A link: the browser saves the answer itself. Reading a list one can see needs no download right; the file holds identifiers, not media.
  const exported = el("a", { className: "button button--secondary hidden", attrs: { download: "", rel: "nofollow" } }, icon("archive"), el("span", { text: t("Eksportuj playlistę") }));

  // What is done to the whole folder or playlist, and rarely: on a wide screen these sit in the row, on a phone behind one "more" button.
  const more = el("div", { className: "library-toolbar__more", attrs: { id: `library-more-${kind}` } }, cover, exported, archive);
  const moreToggle = el("button", {
    className: "icon-button library-toolbar__more-toggle",
    attrs: { type: "button", "aria-label": t("Więcej działań"), "aria-expanded": "false", "aria-controls": more.id }
  }, icon("more"));
  const setMore = (open: boolean): void => {
    more.dataset.open = String(open);
    moreToggle.setAttribute("aria-expanded", String(open));
  };
  moreToggle.addEventListener("click", () => setMore(more.dataset.open !== "true"));
  more.addEventListener("click", () => setMore(false));
  document.addEventListener("pointerdown", (event) => {
    if (more.dataset.open !== "true" || !(event.target instanceof Node)) return;
    if (!more.contains(event.target) && !moreToggle.contains(event.target)) setMore(false);
  }, { signal: options.signal });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || more.dataset.open !== "true") return;
    setMore(false);
    moreToggle.focus();
  }, { signal: options.signal });

  const element = el("div", { className: "library-toolbar" }, summary,
    el("div", { className: "library-toolbar__actions" }, folderSort, options.filterToggle, playlistSort, reshuffle, playButton, archiveSelected, moreToggle, more));
  const show = (control: HTMLElement, shown: boolean): void => { control.classList.toggle("hidden", !shown); };

  const sync = (): void => {
    const playlist = listing.playlistId !== null;
    const { is_smart: smart, is_owned: own } = listing.about();
    const narrowed = listing.narrowed();
    show(element, true);
    show(folderSort, !playlist);
    show(playlistSort, playlist);
    show(reshuffle, (playlist ? listing.playlistSort : listing.sort) === "random");
    show(playButton, kind === "music");
    playLabel.textContent = playlist ? t("Odtwórz playlistę") : narrowed ? t("Odtwórz wyniki") : t("Odtwórz folder");
    archiveLabel.textContent = playlist ? t("Pobierz playlistę") : narrowed ? t("Pobierz wyniki") : t("Pobierz folder");
    // Results are files picked by hand as far as rights go, and the library root is a right of its own.
    const mayDownload = playlist ? rights.downloadFolder
      : narrowed ? rights.downloadSelection : listing.directory?.relative_path === "" ? rights.downloadLibrary : rights.downloadFolder;
    show(archive, mayDownload);
    show(cover, playlist && own && rights.collections);
    show(exported, playlist);
    if (listing.playlistId !== null) exported.href = collectionExportUrl(listing.playlistId, "m3u");
    show(byHand, !smart);
    byHand.disabled = smart;
    playlistSort.value = listing.playlistSort;
    const anyMore = [cover, exported, archive].some((control) => !control.classList.contains("hidden"));
    show(moreToggle, anyMore);
    if (!anyMore) setMore(false);
  };
  const summarise = (): void => {
    archiveSelected.disabled = selected.size === 0;
    // There when there is something to download, out of the row when there is not.
    show(archiveSelected, rights.downloadSelection && selected.size > 0);
    if (selected.size > 0) summary.textContent = t("Wybrano: ") + selected.size;
    else if (listing.playlistId !== null) {
      summary.textContent = tn(listing.total, { one: "{count} pozycja", few: "{count} pozycje", many: "{count} pozycji" })
        + (listing.about().is_smart ? " · " + t("lista inteligentna") : "");
    } else if (listing.found !== null) {
      summary.textContent = tn(listing.found, { one: "{count} wynik", few: "{count} wyniki", many: "{count} wyników" });
    } else if (listing.directory) {
      summary.textContent = tn(listing.directory.descendant_file_count, {
        one: "{count} plik · {size}", few: "{count} pliki · {size}", many: "{count} plików · {size}"
      }, { size: formatBytes(listing.directory.total_size_bytes) });
    }
  };
  sync();
  return { element, playButton, sync, summarise, hide: () => show(element, false), forget: () => { summary.textContent = ""; } };
}
