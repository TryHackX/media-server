import { failureText, retryMetadata, saveAdminSettings, startCatalogScan, startMetadataWorker, startTitleWorker } from "../../shared/api";
import { el } from "../../shared/dom";
import { checkbox, choice, toggle } from "../../shared/fields";
import { formatCount, formatDateTime } from "../../shared/format";
import { t, tn } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import type { AdminData, AdminMetadataFailure, ToldNote } from "../../shared/types";
import { cleaningPanel } from "./cleaning";
import { duplicatesPanel } from "./duplicates";
import { libraryWatchPanel } from "./library-watch";
import { sourceFacts, sourceName } from "./overview";
import { outcomeLine, prettyPath, rowList, savedAtOnce, sectionHeading, sectionPanel, told, type Row, type Section } from "./parts";
import { subtitlesPanel } from "./subtitles";

type CatalogRow = AdminData["catalog"][number];
type ScanRow = AdminData["scans"][number];

function sourceCard(source: CatalogRow): Row<CatalogRow> {
  let facts = sourceFacts(source);
  const update = (row: CatalogRow): void => {
    const fresh = sourceFacts(row);
    facts.replaceWith(fresh);
    facts = fresh;
  };
  const outcome = outcomeLine("admin-catalog__scan-status");
  const scan = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("server"), t("Skanuj teraz"));
  scan.addEventListener("click", () => {
    scan.disabled = true;
    outcome.say(t("Zlecanie skanu…"));
    startCatalogScan(source.slug, source.media_kind)
      .then(() => outcome.say(t("Skan uruchomiony w tle."), "success"), (error: unknown) => outcome.say(failureText(error, t("Nie udało się uruchomić skanu.")), "error"))
      .finally(() => { scan.disabled = false; });
  });
  return {
    element: el("article", { className: "admin-catalog__card" }, facts, el("footer", { className: "admin-catalog__actions" }, scan, outcome.element)),
    update
  };
}

/** A scan that did not finish says why at once; what else it met is behind a word, because it may be long. */
function scanNotes({ status, notes }: ScanRow): HTMLElement | null {
  const line = (note: ToldNote): HTMLElement => el("li", {}, ...told(note));
  const [reason, rest] = status === "completed" ? [[], notes] : [notes.slice(0, 1), notes.slice(1)];
  if (notes.length === 0) return null;
  return el("div", { className: "admin-scan__notes" },
    ...(reason.length > 0 ? [el("ul", {}, ...reason.map(line))] : []),
    ...(rest.length > 0 ? [el("details", {}, el("summary", { text: t("Szczegóły") }), el("ul", {}, ...rest.map(line)))] : []));
}

function scanRow(scan: ScanRow): Row<ScanRow> {
  const element = el("tr");
  let drawn = "";
  const update = (row: ScanRow): void => {
    // Drawn again only when it says something else, or an open list of notes would close every few seconds.
    if (drawn === (drawn = JSON.stringify(row))) return;
    const [tone, text] = ({
      completed: ["success", t("zakończony")], running: ["muted", t("w toku")], failed: ["warning", t("błąd")], cancelled: ["muted", t("przerwany")]
    } as Record<string, [string, string]>)[row.status] ?? ["muted", row.status];
    const changes = [
      Number(row.new_count) > 0 ? t("nowe: {count}", { count: formatCount(Number(row.new_count)) }) : "",
      Number(row.missing_count) > 0 ? t("zniknęły: {count}", { count: formatCount(Number(row.missing_count)) }) : ""
    ].filter(Boolean).join(" · ");
    element.replaceChildren(
      el("td", { text: String(row.id) }),
      el("td", {}, row.slug, row.part ? el("small", { className: "admin-scan__changes", text: prettyPath(row.part) }) : null),
      el("td", {}, el("span", { className: `status-pill status-pill--${tone}`, text }), scanNotes(row)),
      el("td", {}, formatCount(Number(row.discovered_count)), changes ? el("small", { className: "admin-scan__changes", text: changes }) : null),
      el("td", { text: String(row.error_count) }),
      el("td", { text: row.finished_at ? formatDateTime(row.finished_at) : "—" }));
  };
  update(scan);
  return { element, update };
}

/** What a scan left to be read (tags, length, resolution), and the files that could not be. */
function metadataPanel(): { element: HTMLElement; update(data: AdminData): void } {
  const outcome = outcomeLine();
  const figures = ([["queued", t("oczekuje")], ["running", t("w toku")], ["failed", t("nieudane")], ["done", t("gotowe")]] as const).map(([name, label]) => {
    const count = el("strong");
    return { name, count, element: el("div", { className: "admin-metric admin-metric--plain" }, count, el("span", { text: label })) };
  });
  const size = choice([["200", t("Porcja 200 plików")], ["2000", t("Porcja 2000 plików")], ["100000", t("Cała kolejka")]], "100000", t("Wielkość porcji"));
  const run = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("server"), t("Odczytaj teraz"));
  let waiting = 0;
  let working = false;
  /** One request at a time; the counters come by themselves, every few seconds. */
  const ask = async (doing: string, failed: string, work: () => Promise<string>, button: HTMLButtonElement): Promise<void> => {
    working = true;
    button.disabled = true;
    outcome.say(doing);
    try {
      outcome.say(await work(), "success");
    } catch (error) {
      outcome.say(failureText(error, failed), "error");
    } finally {
      working = false;
      button.disabled = button === run && waiting === 0;
    }
  };
  run.addEventListener("click", () => void ask(t("Uruchamianie…"), t("Nie udało się uruchomić odczytu plików."), async () =>
    (await startMetadataWorker(Number(size.value))).status === "already_running"
      ? t("Odczyt już trwa. Postęp pojawi się tu sam.")
      : t("Pliki są czytane w tle. Postęp pojawi się tu sam."), run));

  const retry = (id: number | null, button: HTMLButtonElement): void => void ask(t("Ponawianie…"), t("Nie udało się ponowić."), async () => {
    const result = await retryMetadata(id);
    if (result.requeued === 0) return t("Nie było czego ponowić.");
    return tn(result.requeued, {
      one: "Ponowiono: {count} plik. Wynik pojawi się tu sam.",
      few: "Ponowiono: {count} pliki. Wynik pojawi się tu sam.",
      many: "Ponowiono: {count} plików. Wynik pojawi się tu sam."
    });
  }, button);
  const failedFile = (failure: AdminMetadataFailure): Row<AdminMetadataFailure> => {
    const element = el("li", { className: "admin-failures__row" });
    const again = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("history"), t("Spróbuj ponownie"));
    let id = failure.media_item_id;
    again.addEventListener("click", () => retry(id, again));
    const actions = el("div", {}, again);
    const words = el("div", { className: "admin-failures__words" });
    element.append(words, actions);
    const update = (row: AdminMetadataFailure): void => {
      id = row.media_item_id;
      element.classList.toggle("is-resolved", row.resolved);
      // A file that left the catalogue has nothing left to be read again.
      actions.classList.toggle("hidden", row.missing);
      again.setAttribute("aria-label", t("Spróbuj ponownie odczytać {path}", { path: row.path ?? "" }));
      words.replaceChildren(
        el("span", { className: "admin-lookup__path", text: row.path ? prettyPath(`${row.root ?? ""}/${row.path}`) : t("Pozycja usunięta z katalogu") }),
        el("strong", { className: "admin-failures__reason" }, ...(row.reason.text ? told(row.reason) : [t("Bez opisu błędu.")])),
        el("small", { className: "muted", text: [
          tn(row.failures, { one: "{count} nieudana próba", few: "{count} nieudane próby", many: "{count} nieudanych prób" }),
          t("ostatnio {when}", { when: formatDateTime(row.failed_at) }),
          row.missing ? t("pozycji nie ma już w katalogu") : "",
          row.resolved ? t("później odczytany poprawnie") : ""
        ].filter(Boolean).join(" · ") }));
    };
    update(failure);
    return { element, update };
  };
  const list = el("ul", { className: "admin-failures__list" });
  const failures = rowList<AdminMetadataFailure>(list, (failure) => `${failure.media_item_id} ${failure.root}/${failure.path}`, failedFile);
  const summary = el("summary");
  const all = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("history"), t("Spróbuj ponownie wszystkie"));
  all.addEventListener("click", () => retry(null, all));
  const details = el("details", { className: "admin-failures" }, summary, list, el("div", { className: "admin-card__actions" }, all));

  return {
    element: el("article", { className: "panel admin-card" },
      sectionHeading(t("Metadane"), t("Kolejka odczytu plików"), t("Tagi utworów, a z filmów czas trwania, rozdzielczość i format. Kolejkę czyta nocny przebieg. Plik, którego nie udało się odczytać, próbuje jeszcze cztery razy, coraz rzadziej."), "h3"),
      el("div", { className: "admin-metrics" }, ...figures.map(({ element }) => element)),
      details,
      el("div", { className: "admin-card__actions" }, size, run, outcome.element)),
    update({ metadata, metadata_failures: failed = [] }) {
      waiting = metadata?.queued ?? 0;
      for (const { name, count } of figures) count.textContent = formatCount(metadata?.[name] ?? 0);
      if (!working) run.disabled = waiting === 0;
      details.classList.toggle("hidden", failed.length === 0);
      const text = tn(failed.length, {
        one: "Pokaż plik, którego nie udało się odczytać",
        few: "Pokaż {count} pliki, których nie udało się odczytać",
        many: "Pokaż {count} plików, których nie udało się odczytać"
      });
      if (summary.textContent !== text) summary.textContent = text;
      failures.show(failed);
    }
  };
}

/** Looks film genres up. It waits a second or so between titles, so the whole queue takes a while. */
function titlesPanel({ settings, title_lookup_locked: locked = false, catalog }: AdminData): HTMLElement {
  const outcome = outcomeLine();
  const allowed = checkbox(!locked && settings.title_lookup_enabled !== false);
  allowed.disabled = locked;
  const size = choice([
    ["50", t("Porcja 50 tytułów")], ["200", t("Porcja 200 tytułów")], ["500", t("Porcja 500 tytułów")], ["5000", t("Cała kolejka")]
  ], "50", t("Wielkość porcji"));
  const films = catalog.filter((row) => Number(row.video) > 0);
  const source = choice(films.map((row) => [row.slug, sourceName(row)] as const), films[0]?.slug ?? "movies", t("Źródło"));
  const run = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("history"), t("Sprawdź gatunki"));
  run.addEventListener("click", () => {
    run.disabled = true;
    outcome.say(t("Uruchamianie…"));
    startTitleWorker(Number(size.value), source.value || "movies")
      .then((result) => outcome.say(
        result.status === "switched_off" ? t("Pytanie Filmwebu jest wyłączone.")
          : result.status === "already_running" ? t("Wyszukiwanie już trwa.")
          : size.value === "5000" ? t("Cała kolejka zajmie kilkadziesiąt minut, bo między zapytaniami są przerwy.")
            : t("Wyszukiwanie trwa w tle i potrwa kilka minut."), "success"),
      (error: unknown) => outcome.say(failureText(error, t("Nie udało się uruchomić wyszukiwania.")), "error"))
      .finally(() => { run.disabled = !allowed.checked; });
  });
  run.disabled = !allowed.checked;
  savedAtOnce(allowed, outcome, async (on) => {
    await saveAdminSettings({ title_lookup_enabled: on });
    return on ? t("Zapisano. Filmweb będzie pytany także w nocy.") : t("Zapisano. Nic nie wyjdzie do Filmwebu.");
  }, () => { run.disabled = !allowed.checked; });
  return el("article", { className: "panel admin-card" },
    sectionHeading(t("Gatunki"), t("Gatunki i rok filmów"), t("Pobiera gatunek, rok i czas trwania z Filmwebu. Niepewne dopasowania czekają na decyzję w sekcji Gatunki."), "h3"),
    el("p", { className: "muted", text: t("Co noc i po naciśnięciu przycisku serwer wysyła do filmweb.pl tytuły z nazw plików filmów, po jednym. Nie wysyła niczego o osobach.") }),
    toggle(allowed, t("Pytaj Filmweb o gatunki i lata")),
    ...(locked ? [el("p", { className: "muted", text: t("Wyłączone w pliku ustawień serwera: [titles] enabled = false.") })] : []),
    el("div", { className: "admin-card__actions" }, ...(films.length > 1 ? [source] : []), size, run, outcome.element));
}

/** Everything that works in the background, in the order it runs: find the files, read them, name them, prepare their subtitles. */
export function indexingSection(data: AdminData): Section {
  const cards = el("div", { className: "admin-catalog__sources" });
  const sources = rowList<CatalogRow>(cards, (row) => row.slug, sourceCard);
  const metadata = metadataPanel();
  const subtitles = subtitlesPanel(data);
  const scans = el("tbody");
  const scanRows = rowList<ScanRow>(scans, (scan) => scan.id, scanRow);
  const update = (fresh: AdminData): void => {
    sources.show(fresh.catalog);
    metadata.update(fresh);
    scanRows.show(fresh.scans);
  };
  update(data);
  return {
    element: sectionPanel(
      sectionHeading(t("Indeksowanie"), t("Wszystko, co dzieje się w tle"), t("Panele odświeżają się same, dopóki ta sekcja jest otwarta.")),
      // Folders are chosen on the server: a borrowed administrator session must not be a way to put a whole disk in the library.
      el("div", { className: "admin-catalog" }, cards),
      el("p", { className: "admin-catalog__note", text: t("Foldery bibliotek zmienia się na komputerze z serwerem, w instalatorze: na Windows uruchom Install.cmd i wybierz „Foldery z mediami”, na Debianie sudo bash install-debian.sh --reconfigure folders. Z panelu nie da się ich zmienić, żeby przejęte konto administratora nie wystawiło całego dysku.") }),
      el("div", { className: "admin-jobs" }, libraryWatchPanel(data), metadata.element, titlesPanel(data), subtitles.element, cleaningPanel(data), duplicatesPanel()),
      el("div", { className: "table-wrap" }, el("table", { className: "data-table" },
        el("thead", {}, el("tr", {}, ...["ID", t("Źródło"), t("Status"), t("Pozycje"), t("Pominięte"), t("Zakończenie")].map((text) => el("th", { text })))),
        scans))),
    update,
    opened: subtitles.resume
  };
}
