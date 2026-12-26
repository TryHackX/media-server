import { countByRules, failureText, getLibraryFilters, isAborted, updateCollection } from "./api";
import { aboutItsAuthor, isAboutItsAuthor } from "./collection-rules";
import { closeOrAsk } from "./confirm";
import { createDialog } from "./dialog";
import { el } from "./dom";
import { choice, field, numberInput, setShown } from "./fields";
import { genrePicker } from "./genre-picker";
import { t, tn } from "./i18n";
import { icon } from "./icons";
import type { CollectionRules, LibraryKind, UserCollection } from "./types";

const MANY = 1_000_000_000;
const COUNT_AFTER_MS = 400;
const NO_RULES: CollectionRules = {
  query: null, favorite: "any", rating_status: "all", play_scope: "total", date_scope: "any", played_from: null, played_to: null, rating_scope: "both",
  min_user_rating: 0, max_user_rating: 0, min_plays: 0, max_plays: 0, min_rating: 0, max_rating: 0, min_rating_count: 0, max_rating_count: 0,
  min_year: 0, max_year: 0, genres: []
};

export interface RulesForm {
  element: HTMLElement;
  read(): CollectionRules;
  /** Show it or put it away, and follow the kind of the list, which may have changed. */
  sync(shown: boolean): void;
}

/** The rules of a smart list to fill in; `say` hears how many items they find as they stand. */
export function rulesForm(kind: () => LibraryKind, say: (text: string) => void, stored: CollectionRules = NO_RULES): RulesForm {
  const rules = { ...NO_RULES, ...stored };
  const query = el("input", { className: "input", attrs: { type: "search", maxlength: 191, placeholder: t("Tytuł, artysta, album…"), value: rules.query ?? "" } });
  const favorite = choice<CollectionRules["favorite"]>([["any", t("Dowolne")], ["yes", t("Tylko ulubione")], ["no", t("Bez ulubionych")]], rules.favorite);
  const ratingStatus = choice<CollectionRules["rating_status"]>(
    [["all", t("Wszystkie oceny")], ["rated", t("Ocenione przeze mnie")], ["unrated", t("Jeszcze nieocenione")]], rules.rating_status);
  const ratingScope = choice<CollectionRules["rating_scope"]>(
    [["both", t("Moja ocena i średnia społeczności")], ["own", t("Tylko moja ocena")], ["community", t("Tylko średnia społeczności")]], rules.rating_scope);
  const playScope = choice<CollectionRules["play_scope"]>([
    ["total", t("Odtworzenia wszystkich")], ["own", t("Moje odtworzenia")], ["others", t("Odtworzenia innych użytkowników")], ["unplayed", t("Nieodtworzone")]
  ], rules.play_scope);
  const dateScope = choice<CollectionRules["date_scope"]>([
    ["any", t("Dowolna data odtworzenia")], ["own", t("Data moich odtworzeń")], ["total", t("Data wszystkich odtworzeń")], ["others", t("Data odtworzeń innych użytkowników")]
  ], rules.date_scope);
  const date = (value: string | null): HTMLInputElement => el("input", { className: "input", attrs: { type: "date", value: value ?? "" } });
  const range = (from: number, to: number, max: number, step = 1): [HTMLInputElement, HTMLInputElement] => [numberInput(from, 0, max, step), numberInput(to, 0, max, step)];
  const [minUserRating, maxUserRating] = range(rules.min_user_rating, rules.max_user_rating, 5, 0.5);
  const [minRating, maxRating] = range(rules.min_rating, rules.max_rating, 5, 0.5);
  const [minRatingCount, maxRatingCount] = range(rules.min_rating_count, rules.max_rating_count, MANY);
  const [minPlays, maxPlays] = range(rules.min_plays, rules.max_plays, MANY);
  const [minYear, maxYear] = range(rules.min_year, rules.max_year, 2049);
  const playedFrom = date(rules.played_from);
  const playedTo = date(rules.played_to);

  const pair = (from: HTMLElement, to: HTMLElement): HTMLElement => el("div", { className: "smart-rules__pair" }, from, to);
  const ownRating = pair(field(t("Moja ocena od"), minUserRating), field(t("Moja ocena do"), maxUserRating));
  const averageRating = pair(field(t("Średnia ocena od"), minRating), field(t("Średnia ocena do"), maxRating));
  const dates = pair(field(t("Data odtworzenia od"), playedFrom), field(t("Data odtworzenia do"), playedTo));
  const years = pair(field(t("Rok od"), minYear), field(t("Rok do"), maxYear));
  const genreField = el("div", { className: "smart-rules__genres" });
  let genres: ReturnType<typeof genrePicker> | null = null;
  const element = el("div", { className: "smart-rules" },
    field(t("Wyszukiwanie"), query), field(t("Ulubione"), favorite), field(t("Stan oceny"), ratingStatus), field(t("Źródło oceny"), ratingScope),
    ownRating, averageRating, pair(field(t("Liczba ocen od"), minRatingCount), field(t("Liczba ocen do"), maxRatingCount)),
    field(t("Typ odtworzeń"), playScope), pair(field(t("Odtworzenia od"), minPlays), field(t("Odtworzenia do"), maxPlays)),
    field(t("Typ daty"), dateScope), dates, years, genreField,
    el("p", { className: "smart-rules__hint", text: t("Wartość 0 w polu «do» oznacza brak górnej granicy.") }));

  const read = (): CollectionRules => {
    const films = kind() === "movies";
    const dated = dateScope.value !== "any";
    return {
      query: query.value.trim() || null,
      favorite: favorite.value as CollectionRules["favorite"],
      rating_status: ratingStatus.value as CollectionRules["rating_status"],
      play_scope: playScope.value as CollectionRules["play_scope"],
      date_scope: dateScope.value as CollectionRules["date_scope"],
      played_from: dated ? playedFrom.value || null : null,
      played_to: dated ? playedTo.value || null : null,
      rating_scope: ratingScope.value as CollectionRules["rating_scope"],
      min_user_rating: Number(minUserRating.value),
      max_user_rating: Number(maxUserRating.value),
      min_plays: Number(minPlays.value),
      max_plays: Number(maxPlays.value),
      min_rating: Number(minRating.value),
      max_rating: Number(maxRating.value),
      min_rating_count: Number(minRatingCount.value),
      max_rating_count: Number(maxRatingCount.value),
      min_year: films ? Number(minYear.value) : 0,
      max_year: films ? Number(maxYear.value) : 0,
      genres: films ? genres?.read() ?? rules.genres : []
    };
  };

  let shown = false, timer = 0;
  let asking: AbortController | null = null;
  const count = (): void => {
    window.clearTimeout(timer);
    asking?.abort();
    if (!shown) {
      say("");
      return;
    }
    timer = window.setTimeout(() => {
      asking = new AbortController();
      countByRules(kind(), read(), asking.signal).then((items) => {
        say(tn(items, { one: "Pasuje {count} pozycja.", few: "Pasują {count} pozycje.", many: "Pasuje {count} pozycji." }));
      }, (error: unknown) => {
        if (!isAborted(error)) say(failureText(error, t("Nie udało się policzyć pozycji.")));
      });
    }, COUNT_AFTER_MS);
  };

  /** The genres are counted over the whole film catalogue, so they are asked for once somebody sets out to write rules for films. */
  let asked = false;
  const askForGenres = async (): Promise<void> => {
    if (asked) return;
    asked = true;
    try {
      const known = (await getLibraryFilters("movies")).genres ?? [];
      if (known.length === 0) return;
      genres = genrePicker(known, rules.genres);
      genreField.replaceChildren(genres.element, el("p", { className: "field__hint", text: t("Lista zbierze pozycje z dowolnym z zaznaczonych gatunków.") }));
      show();
    } catch {
      asked = false;
    }
  };
  const show = (): void => {
    const films = shown && kind() === "movies";
    setShown(element, shown);
    setShown(ownRating, shown && ratingScope.value !== "community");
    setShown(averageRating, shown && ratingScope.value !== "own");
    setShown(dates, shown && dateScope.value !== "any");
    // Years and genres come from the title lookup, so they wait until the catalogue knows some.
    for (const part of [years, genreField]) setShown(part, films && genres !== null);
    if (films) void askForGenres();
  };
  for (const select of [ratingScope, dateScope]) select.addEventListener("change", show);
  element.addEventListener("input", count);
  return {
    element,
    read,
    sync(on) {
      shown = on;
      show();
      count();
    }
  };
}

/** Changes the rules of a smart list, and with them what is on it, for everybody it is shared with. */
export function openRulesDialog(collection: UserCollection, saved: () => void): void {
  const status = el("span", { className: "form-status", attrs: { role: "status" } });
  const rules = rulesForm(() => collection.media_kind, (text) => { status.textContent = text; }, collection.rules ?? undefined);
  rules.sync(true);
  const exposing = el("p", { className: "field__hint", text: aboutItsAuthor() });
  const warn = (): void => { exposing.classList.toggle("hidden", !collection.is_shared || !isAboutItsAuthor(rules.read())); };
  const cancel = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Anuluj"));
  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Zapisz"));
  const form = el("form", { className: "metadata-form metadata-form--status" },
    collection.is_shared ? el("p", { text: t("Ta lista jest udostępniona, więc zmieni się też u innych.") }) : null,
    rules.element, exposing, el("div", { className: "metadata-form__actions" }, status, cancel, submit));
  const asRead = (): string => JSON.stringify({ ...rules.read(), genres: rules.read().genres.sort() });
  const before = asRead();
  const dialog = createDialog({ eyebrow: collection.name, title: t("Reguły listy"), panelClass: "dialog__panel--metadata", leave: closeOrAsk(() => asRead() !== before, () => dialog.close()) }, form);
  warn();
  form.addEventListener("input", warn);
  cancel.addEventListener("click", dialog.close);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit.disabled = true;
    status.textContent = t("Zapisywanie…");
    const wanted = rules.read();
    updateCollection(collection.id, { rules: wanted }).then(() => {
      collection.rules = wanted;
      dialog.close();
      saved();
    }, (error: unknown) => {
      status.textContent = failureText(error, t("Nie udało się zapisać zmian."));
      submit.disabled = false;
    });
  });
  dialog.open();
}
