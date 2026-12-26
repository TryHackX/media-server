import { failureText, startSubtitleCache, subtitleCacheStatus } from "../../shared/api";
import { el } from "../../shared/dom";
import { choice, field } from "../../shared/fields";
import { t, tn } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import type { AdminData, SubtitleCacheStatus } from "../../shared/types";
import { sourceName } from "./overview";
import { outcomeLine, sectionHeading } from "./parts";

const EVERY_MS = 1500;
const AFTER_FAILURE_MS = 5000;

/** Prepares the subtitles of films ahead of time. Asks how far it is while it works and somebody is looking. */
export function subtitlesPanel(data: AdminData): { element: HTMLElement; resume(): void } {
  const films = data.catalog.filter((row) => Number(row.video) > 0);
  const root = choice([
    ["all", t("Wszystkie źródła filmów")] as const,
    ...films.map((row) => [row.slug, `${sourceName(row)} (${tn(Number(row.video), { one: "{count} film", few: "{count} filmy", many: "{count} filmów" })})`] as const)
  ], "all");
  const mode = choice([["missing", t("Tylko brakujące napisy")], ["refresh", t("Wszystkie od nowa")]], "missing");
  const progress = el("progress", { className: "admin-subtitle-cache__progress", attrs: { max: "1", value: "0" } });
  const outcome = outcomeLine("admin-subtitle-cache__status");
  const start = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("server"), t("Przygotuj napisy"));
  let timer = 0;

  const counts = (state: SubtitleCacheStatus): string => [
    t("nowe ścieżki: {count}", { count: state.generated_tracks }),
    ...(state.picture_tracks ? [t("w tym obrazkowe: {count}", { count: state.picture_tracks })] : []),
    t("gotowe wcześniej: {count}", { count: state.cached_tracks }),
    ...(state.skipped_files ? [t("pominięte filmy: {count}", { count: state.skipped_files })] : []),
    t("błędy: {count}", { count: state.errors })
  ].join(" · ");
  const paint = (state: SubtitleCacheStatus): void => {
    const total = Math.max(1, Number(state.total_files) || 0);
    const done = Number(state.processed_files) || 0;
    const running = state.state === "running";
    progress.max = total;
    progress.value = Math.min(done, total);
    start.disabled = running;
    if (running) outcome.say([t("Filmy: {done} z {total}", { done, total: state.total_files }), counts(state), state.current_file].filter(Boolean).join(" · "));
    else if (state.state === "completed") outcome.say(`${t("Gotowe. Filmy: {done}", { done })} · ${counts(state)}`, "success");
    else if (state.state === "failed") outcome.say(t("Przygotowanie napisów przerwał błąd. Szczegóły są w dzienniku usługi."), "error");
    else outcome.say(t("Nic teraz nie trwa."));
    if (running) askLater(EVERY_MS);
  };
  const askLater = (wait: number): void => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => { if (element.isConnected) ask(); }, wait);
  };
  const ask = (): void => {
    window.clearTimeout(timer);
    subtitleCacheStatus().then(paint, () => {
      outcome.say(t("Brak odpowiedzi, pytam dalej…"), "error");
      start.disabled = false;
      askLater(AFTER_FAILURE_MS);
    });
  };
  start.addEventListener("click", () => {
    start.disabled = true;
    outcome.say(t("Uruchamianie…"));
    startSubtitleCache({ root: root.value, mode: mode.value as "missing" | "refresh" }).then(paint, (error: unknown) => {
      outcome.say(failureText(error, t("Nie udało się uruchomić przygotowania napisów.")), "error");
      start.disabled = false;
    });
  });
  const element = el("article", { className: "panel admin-card" },
    sectionHeading(t("Napisy"), t("Napisy filmów"), t("Przygotowuje napisy filmów po kolei, tekstowe i obrazkowe. Gotowe zostają na serwerze, więc przy oglądaniu nie trzeba ich tworzyć od nowa."), "h3"),
    el("div", { className: "admin-subtitle-cache__fields" }, field(t("Zakres"), root), field(t("Tryb"), mode)),
    progress,
    el("div", { className: "admin-card__actions" }, start, outcome.element));
  return { element, resume: ask };
}
