import { goTo, keptScroll } from "../../shared/places";
import { positiveId } from "../../shared/library-labels";

/** What an address of the library names. */
export interface Address {
  directory: number | null;
  playlist: number | null;
  query: string;
  /** One title to open, wherever it lies. */
  title: number | null;
}

export function readAddress(search: string): Address {
  const route = new URLSearchParams(search);
  const playlist = positiveId(route.get("collection"));
  return {
    playlist,
    directory: positiveId(route.get("directory")),
    query: playlist === null ? (route.get("q") ?? "").trim().slice(0, 200) : "",
    title: positiveId(route.get("play"))
  };
}

/** Write a place into the address, as a new history entry. The filters belong to a folder's view and stay with it. */
export function recordPlace(place: { directory?: number | null; playlist?: number; query?: string }): void {
  const url = new URL(window.location.href);
  if (place.playlist) url.search = "";
  for (const name of ["directory", "collection", "q", "play"]) url.searchParams.delete(name);
  if (place.playlist) url.searchParams.set("collection", String(place.playlist));
  else if (place.directory) url.searchParams.set("directory", String(place.directory));
  if (place.query) url.searchParams.set("q", place.query);
  url.hash = "";
  if (url.href !== window.location.href) void goTo(url);
}

/** A place just drawn: a new one from its top, one come back to where it was left. */
export function standAt(fresh: boolean): void {
  window.scrollTo(fresh ? { top: 0, behavior: "smooth" } : { top: keptScroll() ?? 0, behavior: "auto" });
}
