import { createCollection, failureText, getLibraryFilters } from "../../shared/api";
import { el } from "../../shared/dom";
import { choice, field, numberInput, setShown } from "../../shared/fields";
import { genrePicker } from "../../shared/genre-picker";
import { t } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import type { CollectionRules, LibraryKind } from "../../shared/types";

const MANY = 1_000_000_000;

/** A new list: picked by hand, or a smart one that finds its own items by rules. `onCreated` shows it on the page. */
export function newListForm(onCreated: (id: number) => Promise<void>): HTMLFormElement {
  const name = el("input", { className: "input", attrs: { type: "text", minlength: 2, maxlength: 191, required: true, placeholder: t("Np. Wieczorny chill") } });
  const description = el("input", { className: "input", attrs: { type: "text", maxlength: 500, placeholder: t("Krótki opis (opcjonalnie)") } });
  const kind = choice<LibraryKind>([["music", t("Playlista muzyczna")], ["movies", t("Kolekcja filmów")]], "music");
  const mode = choice([["manual", t("Ręczna")], ["smart", t("Inteligentna (reguły)")]], "manual");

  const query = el("input", { className: "input", attrs: { type: "search", maxlength: 191, placeholder: t("Tytuł, artysta, album…") } });
  const favorite = choice<CollectionRules["favorite"]>([["any", t("Dowolne")], ["yes", t("Tylko ulubione")], ["no", t("Bez ulubionych")]], "any");
  const ratingStatus = choice<CollectionRules["rating_status"]>(
    [["all", t("Wszystkie oceny")], ["rated", t("Ocenione przeze mnie")], ["unrated", t("Jeszcze nieocenione")]], "all");
  const ratingScope = choice<CollectionRules["rating_scope"]>(
    [["both", t("Moja ocena i średnia społeczności")], ["own", t("Tylko moja ocena")], ["community", t("Tylko średnia społeczności")]], "both");
  const playScope = choice<CollectionRules["play_scope"]>([
    ["total", t("Odtworzenia wszystkich")], ["own", t("Moje odtworzenia")], ["others", t("Odtworzenia innych użytkowników")], ["unplayed", t("Nieodtworzone")]
  ], "total");
  const dateScope = choice<CollectionRules["date_scope"]>([
    ["any", t("Dowolna data odtworzenia")], ["own", t("Data moich odtworzeń")], ["total", t("Data wszystkich odtworzeń")], ["others", t("Data odtworzeń innych użytkowników")]
  ], "any");
  const date = (): HTMLInputElement => el("input", { className: "input", attrs: { type: "date" } });
  const range = (max: number, step = 1): [HTMLInputElement, HTMLInputElement] => [numberInput(0, 0, max, step), numberInput(0, 0, max, step)];
  const [minUserRating, maxUserRating] = range(5, 0.5);
  const [minRating, maxRating] = range(5, 0.5);
  const [minRatingCount, maxRatingCount] = range(MANY);
  const [minPlays, maxPlays] = range(MANY);
  const [minYear, maxYear] = range(2049);
  const playedFrom = date();
  const playedTo = date();

  const ownRating = [field(t("Moja ocena od"), minUserRating), field(t("Moja ocena do"), maxUserRating)];
  const averageRating = [field(t("Średnia ocena od"), minRating), field(t("Średnia ocena do"), maxRating)];
  const dates = [field(t("Data odtworzenia od"), playedFrom), field(t("Data odtworzenia do"), playedTo)];
  const years = [field(t("Rok od"), minYear), field(t("Rok do"), maxYear)];
  const genreField = el("div", { className: "smart-rules__genres" });
  let genres: ReturnType<typeof genrePicker> | null = null;
  const rules = el("div", { className: "smart-rules" },
    field(t("Wyszukiwanie"), query), field(t("Ulubione"), favorite), field(t("Stan oceny"), ratingStatus), field(t("Źródło oceny"), ratingScope),
    ...ownRating, ...averageRating,
    field(t("Liczba ocen od"), minRatingCount), field(t("Liczba ocen do"), maxRatingCount),
    field(t("Typ odtworzeń"), playScope), field(t("Odtworzenia od"), minPlays), field(t("Odtworzenia do"), maxPlays),
    field(t("Typ daty"), dateScope), ...dates, ...years, genreField,
    el("p", { className: "smart-rules__hint", text: t("Wartość 0 w polu «do» oznacza brak górnej granicy.") }));

  /** The genres are counted over the whole film catalogue, so they are asked for once somebody sets out to write rules for films. */
  let asked = false;
  const askForGenres = async (): Promise<void> => {
    if (asked) return;
    asked = true;
    try {
      const known = (await getLibraryFilters("movies")).genres ?? [];
      if (known.length === 0) return;
      genres = genrePicker(known);
      genreField.replaceChildren(genres.element, el("p", { className: "field__hint", text: t("Lista zbierze pozycje z dowolnym z zaznaczonych gatunków.") }));
      sync();
    } catch {
      asked = false;
    }
  };
  const sync = (): void => {
    const smart = mode.value === "smart";
    const films = smart && kind.value === "movies";
    setShown(rules, smart);
    for (const part of ownRating) setShown(part, smart && ratingScope.value !== "community");
    for (const part of averageRating) setShown(part, smart && ratingScope.value !== "own");
    for (const part of dates) setShown(part, smart && dateScope.value !== "any");
    // Years and genres come from the title lookup, so they wait until the catalogue knows some.
    for (const part of [...years, genreField]) setShown(part, films && genres !== null);
    if (films) void askForGenres();
  };
  for (const select of [kind, mode, ratingScope, dateScope]) select.addEventListener("change", sync);

  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Utwórz"));
  const status = el("span", { className: "form-status", attrs: { role: "status" } });
  const form = el("form", { className: "collection-create" },
    field(t("Nazwa"), name), field(t("Opis"), description), field(t("Biblioteka"), kind), field(t("Tryb"), mode),
    rules,
    el("div", { className: "collection-create__footer" }, submit, status));
  const read = (): CollectionRules => {
    const films = kind.value === "movies";
    return {
      query: query.value.trim() || null,
      favorite: favorite.value as CollectionRules["favorite"],
      rating_status: ratingStatus.value as CollectionRules["rating_status"],
      play_scope: playScope.value as CollectionRules["play_scope"],
      date_scope: dateScope.value as CollectionRules["date_scope"],
      played_from: dateScope.value === "any" ? null : (playedFrom.value || null),
      played_to: dateScope.value === "any" ? null : (playedTo.value || null),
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
      genres: films ? genres?.read() ?? [] : []
    };
  };
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit.disabled = true;
    status.textContent = t("Zapisywanie…");
    const wanted = name.value.trim();
    createCollection({
      name: wanted, description: description.value.trim(), media_kind: kind.value as LibraryKind, rules: mode.value === "smart" ? read() : null
    }).then((id) => {
      status.textContent = t("Utworzono listę „{name}”.", { name: wanted });
      form.reset();
      genres?.element.dispatchEvent(new Event("change"));
      sync();
      // The list is made; failing to read it back costs its card, not the list.
      return onCreated(id).catch(() => undefined);
    }, (error: unknown) => { status.textContent = failureText(error, t("Nie udało się utworzyć listy.")); })
      .finally(() => { submit.disabled = false; });
  });
  sync();
  return form;
}
