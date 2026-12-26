import { failureText, getCollections } from "../shared/api";
import { collectionCard, type CollectionCard } from "../shared/collection-card";
import { appUrl } from "../shared/config";
import { arrive, el, placeChildren } from "../shared/dom";
import { field } from "../shared/fields";
import { collapsibleFilters } from "../shared/filter-panel";
import { t, tn } from "../shared/i18n";
import { icon } from "../shared/icons";
import { can } from "../shared/permissions";
import { mountShell } from "../shared/shell";
import type { CollectionSort, LibraryKind, UserCollection } from "../shared/types";

type OwnerFilter = "mine" | "others" | "all";
type VisibilityFilter = "private" | "public" | "all";

export async function mount(): Promise<void> {
  const shell = await mountShell("collections", "Kolekcje", "Playlisty muzyczne i kolekcje filmowe");
  const canCreate = can(shell.session, "can_create_collections");
  const canShare = can(shell.session, "can_share");
  const canBrowse = can(shell.session, "can_browse_collections");
  const host = el("div", { className: "collections-page" });
  shell.content.append(host);
  if (!canBrowse) {
    host.append(el("div", { className: "notice notice--error", text: t("Twoja grupa nie ma uprawnienia do przeglądania kolekcji.") }));
    return;
  }

  const kind = el("select", { className: "input" },
    el("option", { text: t("Muzyka i filmy"), attrs: { value: "all" } }),
    el("option", { text: t("Tylko muzyczne"), attrs: { value: "music" } }),
    el("option", { text: t("Tylko filmowe"), attrs: { value: "movies" } })
  );
  const owner = el("select", { className: "input" },
    el("option", { text: t("Wszystkich użytkowników"), attrs: { value: "all" } }),
    el("option", { text: t("Tylko moje"), attrs: { value: "mine" } }),
    el("option", { text: t("Tylko innych"), attrs: { value: "others" } })
  );
  const visibility = el("select", { className: "input" },
    el("option", { text: t("Prywatne i publiczne"), attrs: { value: "all" } }),
    el("option", { text: t("Tylko prywatne"), attrs: { value: "private" } }),
    el("option", { text: t("Tylko publiczne"), attrs: { value: "public" } })
  );
  const sort = el("select", { className: "input" },
    el("option", { text: t("Ostatnio zmienione"), attrs: { value: "updated_desc" } }),
    el("option", { text: t("Nazwa A–Z"), attrs: { value: "name_asc" } }),
    el("option", { text: t("Nazwa Z–A"), attrs: { value: "name_desc" } }),
    el("option", { text: t("Najwyższa średnia ocena"), attrs: { value: "rating_desc" } }),
    el("option", { text: t("Najwięcej odtworzeń"), attrs: { value: "plays_desc" } }),
    el("option", { text: t("Najwięcej pozycji"), attrs: { value: "items_desc" } })
  );
  const search = el("input", { className: "input", attrs: { type: "search", placeholder: t("Szukaj kolekcji…"), "aria-label": t("Szukaj kolekcji") } });
  // Not a live region: the grid is rebuilt on every keystroke in the search box, and a screen reader would read the whole list out after each letter.
  const grid = el("section", { className: "collection-grid", attrs: { "aria-label": t("Kolekcje") } });
  const status = el("p", { className: "collection-browser-status", attrs: { role: "status" } });
  let rows: UserCollection[] = [];
  const cards = new Map<number, CollectionCard>();
  const cardOf = (collection: UserCollection): CollectionCard => {
    const known = cards.get(collection.id);
    if (known) return known;
    const made = collectionCard(collection, {
      manage: collection.is_owned && canCreate,
      share: canShare,
      guestLinks: canShare && shell.session.settings.guest_links_enabled === true,
      onDeleted: () => {
        rows = rows.filter((row) => row !== collection);
        draw();
      }
    });
    cards.set(collection.id, made);
    return made;
  };
  const nothing = el("div", { className: "empty-state" }, el("p", { text: t("Brak kolekcji pasujących do filtrów.") }));

  /** The grid arrives once, with the first listing; typing in the search box only redraws it. */
  let arrived = false;
  const draw = (): void => {
    const needle = search.value.trim().toLocaleLowerCase("pl");
    const matches = (row: UserCollection): boolean => `${row.name}\n${row.owner_name}`.toLocaleLowerCase("pl").includes(needle);
    const found = rows.filter(matches).length;
    // A card somebody is editing stays, whatever the search says.
    const shown = rows.filter((row) => matches(row) || cards.get(row.id)?.editing()).map((row) => cardOf(row).element);
    placeChildren(grid, shown.length > 0 ? shown : [nothing]);
    if (!arrived && shown.length > 0) {
      arrived = true;
      arrive(grid);
    }
    status.textContent = tn(found, { one: "{count} kolekcja", few: "{count} kolekcje", many: "{count} kolekcji" });
  };
  // Only the newest request may draw.
  let loadRequest = 0;
  const load = async (): Promise<void> => {
    const request = ++loadRequest;
    status.textContent = t("Pobieranie kolekcji…");
    try {
      const answer = await getCollections(kind.value === "all" ? undefined : kind.value as LibraryKind, {
        owner: owner.value as OwnerFilter,
        visibility: visibility.value as VisibilityFilter,
        sort: sort.value as CollectionSort
      });
      if (request !== loadRequest) return;
      // Read afresh, except for a card in the middle of being edited.
      const edited = rows.filter((row) => cards.get(row.id)?.editing());
      for (const id of cards.keys()) if (!edited.some((row) => row.id === id)) cards.delete(id);
      rows = [...edited.filter((row) => !answer.some(({ id }) => id === row.id)), ...answer.map((row) => edited.find(({ id }) => id === row.id) ?? row)];
      draw();
    } catch (error) {
      if (request !== loadRequest) return;
      if (rows.length === 0) grid.replaceChildren(el("div", { className: "notice notice--error", text: failureText(error, t("Nie udało się pobrać kolekcji.")) }));
      status.textContent = failureText(error, t("Nie udało się pobrać kolekcji."));
    }
  };
  // The search box stays in sight; the four lists that narrow the view fold
  // away on a phone behind a switch that counts which of them are changed.
  const choices = [kind, owner, visibility, sort];
  const filterPanel = el("div", { className: "collection-browser-filters" },
    field(t("Rodzaj"), kind),
    field(t("Właściciel"), owner),
    field(t("Widoczność"), visibility),
    field(t("Sortowanie"), sort)
  );
  const fold = collapsibleFilters(filterPanel);
  const countChanged = (): void => fold.setActiveCount(choices.filter((control) => control.selectedIndex > 0).length);
  for (const control of choices) {
    control.addEventListener("change", () => {
      countChanged();
      void load();
    });
  }
  countChanged();
  search.addEventListener("input", draw);
  host.append(
    el("section", { className: "collection-browser-toolbar panel" },
      el("div", { className: "collection-browser-search" },
        field(t("Wyszukiwanie"), search),
        fold.toggle
      ),
      fold.wrapper,
      el("div", { className: "collection-browser-toolbar__footer" }, status,
        canCreate ? el("a", { className: "button button--primary", attrs: { href: appUrl("account/#collection-builder") } }, icon("list"), t("Utwórz kolekcję")) : null)
    ), grid
  );
  await load();
}

