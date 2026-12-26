import { decideTitleFolder, decideTitleLookup, failureText, getTitleFolders, getTitleFolderWorks, getTitleLookups } from "../../shared/api";
import { el } from "../../shared/dom";
import { choice, field } from "../../shared/fields";
import { genrePicker } from "../../shared/genre-picker";
import { t, tn } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import type { TitleLookupEntry, TitleLookupFolder, TitleLookupPage } from "../../shared/types";
import { fileCount, outcomeLine, prettyPath, sectionHeading, sectionPanel, told, type Section } from "./parts";

type Genres = TitleLookupPage["genres"];

/** The matcher explains itself in short English notes (src/media_server/filmweb.py); an unknown one is shown as it is. */
function matcherReason(reason: string): string {
  const fixed: Record<string, string> = {
    "year exact": t("rok zgodny"),
    "year ±1": t("rok ±1"),
    "year unknown on one side": t("rok znany tylko z jednej strony"),
    "runtime matches": t("czas trwania zgodny"),
    "runtime not comparable": t("czasu trwania nie da się porównać"),
    "another part of the series": t("inna część serii"),
    "exact title and year, nothing else close": t("dokładny tytuł i rok, bez rywali"),
    "no plausible candidate": t("brak wiarygodnej propozycji"),
    "nothing found": t("nic nie znaleziono")
  };
  if (fixed[reason]) return fixed[reason]!;
  let match = /^title (\d+)%$/.exec(reason);
  if (match) return t("tytuł zgodny w {percent}%", { percent: match[1]! });
  match = /^year off by (\d+)$/.exec(reason);
  if (match) return tn(Number(match[1]), { one: "rok różni się o {count} rok", few: "rok różni się o {count} lata", many: "rok różni się o {count} lat" });
  match = /^runtime (~?)(\d+) min out$/.exec(reason);
  if (match) return t("czas trwania różni się o {minutes} min", { minutes: `${match[1]}${match[2]}` });
  match = /^wrong kind \((serial|film)\)$/.exec(reason);
  if (match) return match[1] === "serial" ? t("inny rodzaj: serial") : t("inny rodzaj: film");
  match = /^too close to call \((\d+) vs (\d+)\)$/.exec(reason);
  if (match) return t("dwie propozycje zbyt blisko siebie ({first} i {second})", { first: match[1]!, second: match[2]! });
  return reason;
}

function yearInput(label = t("Rok")): HTMLInputElement {
  return el("input", { className: "input", attrs: { type: "number", min: 1888, max: 2049, placeholder: t("Rok"), "aria-label": label } });
}

/** One folder: a genre for everything in it, a year for everything or for each work. */
function folderCard(folder: TitleLookupFolder, genres: Genres, onDone: () => void): HTMLElement {
  const box = el("article", { className: "panel admin-folder" });
  const picker = genrePicker(genres);
  const year = yearInput();
  const outcome = outcomeLine();
  // Every episode of a cartoon is animation, but a run of one spans decades.
  const years = new Map<number, number>();
  const works = el("div", { className: "admin-folder__works hidden" });
  const showWorks = el("button", { className: "button button--secondary", attrs: { type: "button", "aria-expanded": "false" } }, icon("list"), t("Rok osobno dla każdego odcinka"));
  const loadWorks = async (): Promise<void> => {
    works.replaceChildren(el("p", { className: "muted", text: t("Pobieranie…") }));
    try {
      const page = await getTitleFolderWorks(folder.folder);
      works.replaceChildren(
        ...(page.works.length === 0 ? [el("p", { className: "empty-copy", text: t("Nic tu nie czeka.") })] : []),
        // The list stops at 500; the genre still lands on every work in the folder.
        ...(page.truncated && page.total !== undefined
          ? [el("p", { className: "muted", text: t("Na liście jest pierwsze {shown} z {total} pozycji.", { shown: String(page.works.length), total: String(page.total) }) })]
          : []),
        ...page.works.map((work) => {
          const own = yearInput(work.title);
          if (work.year !== null) own.value = String(work.year);
          own.addEventListener("change", () => {
            if (own.value && own.validity.valid) years.set(work.id, Number(own.value));
            else years.delete(work.id);
          });
          return el("div", { className: "admin-folder__work" },
            el("div", { className: "admin-folder__work-copy" }, el("strong", { text: work.title }), el("small", { className: "admin-lookup__path", text: prettyPath(work.path) })),
            own);
        }));
    } catch (error) {
      works.replaceChildren(el("p", { className: "empty-copy", text: failureText(error, t("Nie udało się pobrać pozycji folderu.")) }));
    }
  };
  let worksAsked = false;
  showWorks.addEventListener("click", () => {
    const open = !works.classList.toggle("hidden");
    showWorks.setAttribute("aria-expanded", String(open));
    if (open && !worksAsked) void loadWorks();
    worksAsked = true;
  });

  const apply = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("check"),
    tn(folder.works, { one: "Ustaw dla {count} pozycji", few: "Ustaw dla {count} pozycji", many: "Ustaw dla {count} pozycji" }));
  apply.addEventListener("click", () => {
    if (!year.reportValidity()) return;
    apply.disabled = true;
    outcome.say(t("Zapisywanie…"));
    decideTitleFolder({ folder: folder.folder, genres: picker.read(), year: year.value ? Number(year.value) : null, years: Object.fromEntries(years) })
      .then((result) => {
        box.replaceChildren(el("p", { className: "form-status is-success", attrs: { role: "status" }, text: t("Ustawiono. Pozycje: {works}, pliki: {files}.", { works: result.works, files: result.files }) }));
        onDone();
      }, (error: unknown) => {
        outcome.say(failureText(error, t("Nie udało się ustawić folderu.")), "error");
        apply.disabled = false;
      });
  });
  box.append(
    el("header", { className: "admin-lookup__heading" },
      el("div", { className: "admin-lookup__title" }, el("h3", { text: folder.folder }), el("small", { className: "muted", text: folder.samples.join(" · ") })),
      el("span", { className: "admin-lookup__badge", text: `${tn(folder.works, { one: "{count} pozycja", few: "{count} pozycje", many: "{count} pozycji" })} · ${fileCount(folder.files)}` })),
    picker.element,
    el("div", { className: "admin-folder__form" }, field(t("Rok dla wszystkich"), year), apply, showWorks, outcome.element),
    works);
  return box;
}

/** The same queue read as folders: one genre for a whole series instead of one per episode. */
function folderView(genres: Genres, onDone: () => void): HTMLElement {
  const outcome = outcomeLine();
  const host = el("div", { className: "stack" });
  outcome.say(t("Pobieranie…"));
  getTitleFolders("review").then(({ folders }) => {
    outcome.say("");
    host.replaceChildren(
      folders.length === 0
        ? el("p", { className: "empty-copy", text: t("Nie ma folderu, w którym czeka więcej niż jedna pozycja.") })
        : el("p", { className: "muted", text: t("Folder ustawiony tutaj nadpisuje wszystkie czekające w nim pozycje. Decyzje wpisane ręcznie zostają nietknięte.") }),
      ...folders.map((folder) => folderCard(folder, genres, onDone)));
  }, (error: unknown) => outcome.say(failureText(error, t("Nie udało się pobrać listy folderów.")), "error"));
  return el("div", { className: "stack" }, outcome.element, host);
}

/** One work the lookup would not decide alone: what was searched for, what came back, why it hesitated. */
function workCard(entry: TitleLookupEntry, genres: Genres): HTMLElement {
  const host = el("article", { className: "panel admin-lookup" });
  const outcome = outcomeLine();
  const picker = genrePicker(genres);
  const year = yearInput();
  const decide = (decision: Omit<Parameters<typeof decideTitleLookup>[0], "id">): void => {
    host.setAttribute("aria-busy", "true");
    outcome.say(t("Zapisywanie…"));
    decideTitleLookup({ id: entry.id, ...decision })
      .then(
        () => host.replaceChildren(el("p", { className: "form-status is-success", attrs: { role: "status" }, text: t("Zapisano dla: {title}", { title: entry.query_title }) })),
        (error: unknown) => outcome.say(failureText(error, t("Nie udało się zapisać decyzji.")), "error"))
      .finally(() => host.removeAttribute("aria-busy"));
  };
  const button = (kind: string, glyph: "check" | "close", label: string, press: () => void): HTMLButtonElement => {
    const made = el("button", { className: `button button--${kind}`, attrs: { type: "button" } }, icon(glyph), label);
    made.addEventListener("click", press);
    return made;
  };
  const candidates = entry.candidates.map((candidate) => {
    // The server names the genres: Filmweb's numbers and this catalogue's overlap and mean different things.
    const names = (candidate.genres ?? []).map((genre) => t(genre.name_pl)).join(", ");
    return el("div", { className: "admin-lookup__candidate" },
      el("div", { className: "admin-lookup__candidate-copy" },
        el("strong", { text: candidate.title }),
        candidate.original_title && candidate.original_title !== candidate.title ? el("span", { className: "muted", text: candidate.original_title }) : null,
        el("small", { text: [
          candidate.year ? String(candidate.year) : t("rok nieznany"),
          candidate.duration_minutes ? t("{count} min", { count: candidate.duration_minutes }) : "",
          candidate.entity === "serial" ? t("serial") : t("film"),
          t("pewność {value}%", { value: candidate.confidence })
        ].filter(Boolean).join(" · ") }),
        el("small", { className: "muted", text: names || t("bez gatunku") }),
        el("a", { className: "admin-lookup__link", text: t("Zobacz na Filmwebie"), attrs: { href: candidate.url, target: "_blank", rel: "noopener noreferrer" } })),
      button("primary", "check", t("To jest to"), () => decide({ decision: "confirm", filmweb_id: candidate.filmweb_id })));
  });
  host.append(
    el("header", { className: "admin-lookup__heading" },
      el("div", { className: "admin-lookup__title" },
        el("h3", { text: entry.query_title }),
        el("small", { className: "admin-lookup__path", text: prettyPath(entry.path || entry.subject) })),
      el("span", { className: "admin-lookup__badge", text: `${entry.is_episode ? t("serial") : t("film")} · ${fileCount(entry.item_count)}` })),
    el("p", { className: "admin-lookup__reasons" }, ...(entry.reasons.length > 0
      ? [t("Dlaczego niepewne: {reasons}", { reasons: entry.reasons.map(matcherReason).join(", ") })]
      : entry.last_error ? told(entry.last_error) : [t("Brak wyniku wyszukiwania.")])),
    candidates.length > 0
      ? el("div", { className: "admin-lookup__candidates" }, ...candidates)
      : el("p", { className: "empty-copy", text: t("Wyszukiwarka nie zwróciła nic sensownego — ustaw gatunek ręcznie albo pomiń.") }),
    el("details", {},
      el("summary", { text: t("Ustaw ręcznie") }),
      el("div", { className: "admin-lookup__manual-body" }, picker.element, field(t("Rok"), year),
        button("secondary", "check", t("Zapisz ręcznie"), () => {
          if (year.reportValidity()) decide({ decision: "manual", genres: picker.read(), year: year.value ? Number(year.value) : null });
        }))),
    el("footer", { className: "admin-lookup__footer" }, button("secondary", "close", t("Żadne z tych"), () => decide({ decision: "skip" })), outcome.element));
  return host;
}

export function genresSection(): Section {
  const status = choice([
    ["review", t("Do sprawdzenia")], ["none", t("Nic nie znaleziono")], ["matched", t("Dopasowane")],
    ["skipped", t("Pominięte")], ["pending", t("Oczekujące")], ["failed", t("Błędy")]
  ], "review", t("Stan dopasowania"));
  const view = choice([["single", t("Pojedynczo")], ["folders", t("Folderami")]], "single", t("Widok"));
  const summary = el("p", { className: "muted" });
  const outcome = outcomeLine();
  const list = el("div", { className: "admin-lookups" });
  const more = el("button", { className: "button button--secondary hidden", attrs: { type: "button" } }, t("Pokaż więcej"));
  let genres: Genres = [];
  let page = 0;
  let asked = 0;

  const load = async (wanted: number): Promise<void> => {
    const request = ++asked;
    more.disabled = true;
    if (wanted === 1) outcome.say(t("Pobieranie…"));
    try {
      const result = await getTitleLookups({ status: status.value, page: wanted, limit: 20 });
      if (request !== asked) return;
      genres = result.genres;
      page = wanted;
      if (page === 1) list.replaceChildren();
      list.append(...result.entries.map((entry) => workCard(entry, genres)));
      if (list.childElementCount === 0) list.append(el("p", { className: "empty-copy", text: t("Nic tu nie czeka.") }));
      const { matched = 0, review = 0, none = 0, pending = 0 } = result.counts;
      summary.textContent = t("Dopasowane: {matched} · Do sprawdzenia: {review} · Bez wyniku: {none} · Oczekujące: {pending}", { matched, review, none, pending });
      outcome.say("");
      more.classList.toggle("hidden", page * result.limit >= result.total);
    } catch (error) {
      if (request === asked) outcome.say(failureText(error, t("Nie udało się pobrać listy dopasowań.")), "error");
    } finally {
      if (request === asked) more.disabled = false;
    }
  };
  status.addEventListener("change", () => void load(1));
  more.addEventListener("click", () => void load(page + 1));
  void load(1);

  const single = el("div", { className: "stack" }, outcome.element, list, more);
  const folders = el("div", { className: "stack hidden" });
  view.addEventListener("change", () => {
    const grouped = view.value === "folders";
    for (const part of [single, status]) part.classList.toggle("hidden", grouped);
    folders.classList.toggle("hidden", !grouped);
    if (grouped) folders.replaceChildren(folderView(genres, () => void load(1)));
  });
  return {
    element: sectionPanel(
      sectionHeading(t("Gatunki"), t("Niepewne dopasowania"), t("Gatunek i rok wpisują się same tylko wtedy, gdy tytuł, rok i czas trwania się zgadzają. Reszta czeka tutaj: potwierdź jedną z propozycji, ustaw ręcznie albo pomiń.")),
      el("div", { className: "admin-lookup__toolbar" }, view, status, summary),
      single, folders)
  };
}
