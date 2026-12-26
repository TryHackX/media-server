import { failureText, getAccountEntries } from "../../shared/api";
import { appUrl } from "../../shared/config";
import { el } from "../../shared/dom";
import { formatDuration, formatRating } from "../../shared/format";
import { t } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import { randomId } from "../../shared/random-id";
import { showToast } from "../../shared/toast";
import type { AccountEntry, AccountEntrySort, LibraryKind } from "../../shared/types";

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

/** One of the activity lists, and the way to read it again after something changed what it shows. */
interface EntriesPanel {
  panel: HTMLElement;
  /** From the first page again, in the order the reader picked. */
  reload: () => Promise<void>;
}

export function accountEntriesPanel(
  title: string,
  section: "recent" | "favorites" | "rated",
  kind: "all" | LibraryKind,
  emptyText: string,
  limit: number,
  username: string | undefined,
  ownProfile: boolean
): EntriesPanel {
  const list = el("div", { className: "account-list account-list--paged" });
  const more = el("button", { className: "button button--secondary account-list__more", attrs: { type: "button" } }, t("Pokaż więcej"));
  const sort = el(
    "select",
    { className: "input input--compact account-list__sort", attrs: { "aria-label": t("Sortowanie: {title}", { title }) } },
    el("option", { text: section === "recent" ? t("Ostatnio odtwarzane") : section === "rated" ? t("Ostatnio ocenione") : t("Ostatnio dodane"), attrs: { value: "newest" } }),
    el("option", { text: t("Najstarsze"), attrs: { value: "oldest" } }),
    el("option", { text: t("Nazwa A–Z"), attrs: { value: "title_asc" } }),
    // On somebody else's profile "mine" would be the reader's, and these are not.
    el("option", { text: ownProfile ? t("Moja ocena") : t("Ocena użytkownika"), attrs: { value: "own_rating_desc" } }),
    el("option", { text: t("Średnia ocena"), attrs: { value: "average_rating_desc" } }),
    el("option", { text: ownProfile ? t("Moje odtworzenia") : t("Odtworzenia użytkownika"), attrs: { value: "own_plays_desc" } }),
    el("option", { text: t("Wszystkie odtworzenia"), attrs: { value: "all_plays_desc" } }),
    el("option", { text: t("Losowo"), attrs: { value: "random" } })
  );
  let page = 0;
  let asked = 0;
  let randomSeed = randomId();

  /** The latest wish wins: another order chosen while a list is on its way is the one that is shown. */
  const load = async (reset = false): Promise<void> => {
    const request = ++asked;
    more.disabled = true;
    if (reset) {
      if (sort.value === "random") randomSeed = randomId();
      page = 0;
      list.replaceChildren(el("p", { className: "empty-copy", text: t("Pobieranie…") }));
    }
    try {
      const response = await getAccountEntries(section, kind, sort.value as AccountEntrySort, page + 1, limit, username, randomSeed);
      if (request !== asked) return;
      if (page === 0) list.replaceChildren();
      for (const entry of response.items) list.append(entryRow(entry, ownProfile));
      page = response.page;
      more.classList.toggle("hidden", !response.has_more);
      if (page === 1 && response.items.length === 0) {
        list.replaceChildren(el("p", { className: "empty-copy", text: emptyText }));
      }
    } catch (error) {
      if (request !== asked) return;
      const reason = failureText(error, t("Nie udało się pobrać tej listy."));
      if (page === 0) list.replaceChildren(el("p", { className: "empty-copy", text: reason }));
      else showToast(reason, "error");
    } finally {
      if (request === asked) more.disabled = false;
    }
  };

  sort.addEventListener("change", () => void load(true));
  more.addEventListener("click", () => void load());
  void load(true);

  return {
    panel: el(
      "article",
      { className: "panel account-panel account-panel--entries" },
      el("div", { className: "account-panel__heading" }, el("h2", { text: title }), sort),
      list,
      more
    ),
    reload: () => load(true)
  };
}
