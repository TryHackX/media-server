import { failureText, getAccountEntries } from "../../shared/api";
import { appUrl } from "../../shared/config";
import { el } from "../../shared/dom";
import { choice } from "../../shared/fields";
import { formatCount, formatDuration, formatRating } from "../../shared/format";
import { t } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import { randomId } from "../../shared/random-id";
import { showToast } from "../../shared/toast";
import type { AccountEntry, AccountEntryFilter, AccountEntrySort, LibraryKind } from "../../shared/types";

function entryRow(entry: AccountEntry, ownProfile: boolean): HTMLElement {
  const details = [
    ownProfile && entry.last_position_ms ? t("Wznów od {time}", { time: formatDuration(entry.last_position_ms) }) : "",
    entry.rating
      ? t(ownProfile ? "Twoja ocena {value}" : "Ocena użytkownika {value}", { value: formatRating(Number(entry.rating)) })
      : "",
    Number(entry.avg_rating) > 0 ? t("Średnia {value}", { value: formatRating(Number(entry.avg_rating)) }) : "",
    typeof entry.play_count === "number"
      ? t(ownProfile ? "Twoje odtworzenia {count}" : "Odtworzenia użytkownika {count}", { count: entry.play_count })
      : "",
    typeof entry.total_play_count === "number" ? t("Wszystkie {count}", { count: entry.total_play_count }) : ""
  ].filter(Boolean);

  const target = entry.media_kind === "audio" ? "music/" : "movies/";
  const link = new URL(appUrl(target), window.location.origin);
  link.searchParams.set("play", String(entry.id));
  return el(
    "a",
    { className: "account-entry", attrs: { href: link.pathname + link.search } },
    el("span", { className: "account-entry__icon" }, icon(entry.media_kind === "audio" ? "music" : "film")),
    el(
      "span",
      { className: "account-entry__copy" },
      el("strong", { text: entry.title }),
      entry.artist ? el("span", { className: "account-entry__artist", text: entry.artist }) : null,
      el("small", {
        text: details.join(" · ") || (entry.media_kind === "audio" ? t("Utwór muzyczny") : t("Film"))
      })
    ),
    icon("arrow")
  );
}

type Section = "recent" | "favorites" | "rated";

const FILTERS: Record<Section, readonly AccountEntryFilter[]> = {
  recent: ["all", "unfinished", "rated", "unrated", "favorites"], favorites: ["all", "unfinished", "rated", "unrated"], rated: ["all", "unfinished", "favorites"]
};
const filterNames = (): Record<AccountEntryFilter, string> => ({
  all: t("Wszystkie"), unfinished: t("W trakcie"), rated: t("Ocenione"), unrated: t("Nieocenione"), favorites: t("Ulubione")
});

/** How many rows a page of these lists has: chosen once, for all of them, and remembered by this browser. */
const SIZES = [10, 20, 50, 100];
const SIZE_KEY = "media-account-page-size";
const resized = new Set<() => void>();
function pageSize(usual: number): number {
  const chosen = Number(localStorage.getItem(SIZE_KEY));
  return SIZES.includes(chosen) ? chosen : usual;
}

interface EntriesOptions {
  title: string;
  section: Section;
  kind: LibraryKind;
  /** What stands in a list nobody put anything on yet. */
  empty: string;
  /** The page size of whoever chose none. */
  usualSize: number;
  username: string;
  own: boolean;
}

/** One of the activity lists, and the way to read it again after something changed what it shows. */
interface EntriesPanel {
  panel: HTMLElement;
  /** From the first page again, as the reader ordered and narrowed it. */
  reload: () => Promise<void>;
}

/** A list of the account page: searched, narrowed and ordered on the server, and read a page at a time. */
export function accountEntriesPanel({ title, section, kind, empty, usualSize, username, own }: EntriesOptions): EntriesPanel {
  const sort = choice<AccountEntrySort>([
    ["newest", section === "recent" ? t("Ostatnio odtwarzane") : section === "rated" ? t("Ostatnio ocenione") : t("Ostatnio dodane")],
    ["oldest", t("Najstarsze")], ["title_asc", t("Nazwa A–Z")],
    // On somebody else's profile "mine" would be the reader's, and these are not.
    ["own_rating_desc", own ? t("Moja ocena") : t("Ocena użytkownika")], ["average_rating_desc", t("Średnia ocena")],
    ["own_plays_desc", own ? t("Moje odtworzenia") : t("Odtworzenia użytkownika")], ["all_plays_desc", t("Wszystkie odtworzenia")], ["random", t("Losowo")]
  ], "newest", t("Sortowanie: {title}", { title }));
  const names = filterNames();
  const filter = choice<AccountEntryFilter>(FILTERS[section].filter((name) => kind === "movies" || name !== "unfinished").map((name) => [name, names[name]]),
    "all", t("Filtr: {title}", { title }));
  const search = el("input", { className: "input", attrs: { type: "search", maxlength: 191, placeholder: t("Szukaj po tytule…"), "aria-label": t("Szukaj: {title}", { title }) } });
  const list = el("div", { className: "account-list" });
  const place = el("span", { attrs: { role: "status" } });
  const turn = (label: string, by: -1 | 1): HTMLButtonElement => {
    const button = el("button", { className: "icon-button", attrs: { type: "button", "aria-label": label } }, icon(by < 0 ? "chevron-left" : "chevron"));
    button.addEventListener("click", () => void load(page + by));
    return button;
  };
  const back = turn(t("Poprzednia strona"), -1), on = turn(t("Następna strona"), 1);
  const size = choice(SIZES.map((rows) => [String(rows), t("Po {count}", { count: rows })] as const), String(pageSize(usualSize)), t("Ile pozycji na stronie"));
  for (const select of [filter, sort, size]) select.classList.add("input--compact");
  const pages = el("nav", { className: "account-list__pages", attrs: { "aria-label": t("Strony: {title}", { title }) } }, back, place, on, size);
  const panel = el("article", { className: "panel account-panel account-panel--entries" },
    el("div", { className: "account-panel__heading" }, el("h2", { text: title })),
    el("div", { className: "account-list__tools" }, search, filter, sort), list, pages);

  let page = 1, asked = 0, seed = randomId();
  /** The latest wish wins: another order chosen while a list is on its way is the one that is shown. */
  const load = async (wanted: number): Promise<void> => {
    const request = ++asked;
    const rows = pageSize(usualSize);
    list.setAttribute("aria-busy", "true");
    back.disabled = on.disabled = true;
    try {
      const { items, total } = await getAccountEntries({
        section, kind, username, sort: sort.value as AccountEntrySort, filter: filter.value as AccountEntryFilter, query: search.value.trim(), page: wanted, limit: rows, randomSeed: seed
      });
      if (request !== asked) return;
      page = wanted;
      // The last page is shorter; what stands under the list stays where it is.
      list.style.minHeight = page > 1 ? `${Math.max(list.offsetHeight, 0)}px` : "";
      const narrowed = search.value.trim() !== "" || filter.value !== "all";
      list.replaceChildren(...(items.length > 0 ? items.map((entry) => entryRow(entry, own))
        : [el("p", { className: "empty-copy", text: narrowed ? t("Nic nie pasuje.") : empty })]));
      const last = Math.max(1, Math.ceil(total / rows));
      place.textContent = t("{page} z {pages}", { page: formatCount(page), pages: formatCount(last) });
      back.disabled = page <= 1;
      on.disabled = page >= last;
      pages.classList.toggle("hidden", total <= SIZES[0]!);
    } catch (error) {
      if (request !== asked) return;
      const reason = failureText(error, t("Nie udało się pobrać tej listy."));
      if (list.childElementCount === 0) list.replaceChildren(el("p", { className: "empty-copy", text: reason }));
      else showToast(reason, "error");
      back.disabled = page <= 1;
      on.disabled = false;
    } finally {
      if (request === asked) list.removeAttribute("aria-busy");
    }
  };
  const reload = (): Promise<void> => load(1);

  let typing = 0;
  search.addEventListener("input", () => {
    window.clearTimeout(typing);
    typing = window.setTimeout(() => void reload(), 250);
  });
  filter.addEventListener("change", () => void reload());
  sort.addEventListener("change", () => {
    seed = randomId();
    void reload();
  });
  size.addEventListener("change", () => {
    localStorage.setItem(SIZE_KEY, size.value);
    for (const other of resized) other();
  });
  const resize = (): void => {
    if (!panel.isConnected) {
      resized.delete(resize);
      return;
    }
    size.value = String(pageSize(usualSize));
    void reload();
  };
  resized.add(resize);
  void reload();
  return { panel, reload };
}
