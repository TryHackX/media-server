import { failureText, serverStats } from "../../shared/api";
import { el } from "../../shared/dom";
import { choice } from "../../shared/fields";
import { formatBytes, formatCount } from "../../shared/format";
import { t, tn } from "../../shared/i18n";
import { areaChart } from "./chart";
import { metric, outcomeLine, sectionHeading, sectionPanel, table, type Section } from "./parts";

/** What the service wrote down minute by minute (runtime/stats/history.jsonl). */
export function statsSection(): Section {
  const range = choice([["1", t("Ostatnia godzina")], ["24", t("Ostatnia doba")], ["168", t("Ostatni tydzień")]], "24", t("Zakres statystyk"));
  const outcome = outcomeLine();
  const summary = el("div", { className: "admin-metrics" });
  const charts = el("div", { className: "stats-charts" });
  const caches = el("div");
  let asked = 0;

  const load = async (): Promise<void> => {
    const request = ++asked;
    outcome.say(t("Pobieranie…"));
    try {
      const stats = await serverStats(Number(range.value));
      if (request !== asked) return;
      const { current, totals, samples } = stats;
      const up = Number(current.uptime_seconds ?? 0);
      summary.replaceChildren(
        metric("play", Number(current.transfers_active ?? 0), t("aktywnych transferów")),
        metric("download", totals.transfers, t("transferów w oknie")),
        metric("server", totals.peak_active, t("szczyt równoległych")),
        up >= 3600 ? metric("history", Math.round(up / 3600), t("godzin działania")) : metric("history", Math.round(up / 60), t("minut działania")),
        metric("admin", totals.errors, t("błędów 5xx"))
      );
      // A point of a longer range is several minutes joined together.
      const perMinute = (name: "bytes" | "requests"): number[] => samples.map((sample) => sample[name] / (sample.minutes ?? 1));
      charts.replaceChildren(...(samples.length === 0
        ? [el("p", { className: "muted", text: t("Usługa nie zapisała jeszcze żadnej próbki — pierwsza pojawi się po minucie działania.") })]
        : [
            areaChart(perMinute("bytes"), t("Wysłane dane"), (value) => `${formatBytes(value)}/min`),
            areaChart(samples.map((sample) => sample.active), t("Aktywne transfery"), (value) => formatCount(Math.round(value))),
            areaChart(perMinute("requests"), t("Żądania"), (value) => `${formatCount(Math.round(value))}/min`)
          ]));
      const cacheNames: Record<string, string> = { thumbnails: t("Miniatury"), subtitles: t("Napisy"), filmweb: t("Odpowiedzi z Filmwebu") };
      const sizes = Object.entries(stats.cache);
      caches.replaceChildren(sizes.length === 0
        ? el("p", { className: "muted", text: t("Rozmiary cache pojawią się przy kolejnym pomiarze.") })
        : table([t("Gotowe pliki na dysku"), t("Rozmiar"), t("Plików")], el("tbody", {}, ...sizes.map(([name, entry]) => el("tr", {},
            el("td", { text: cacheNames[name] ?? name }), el("td", { text: formatBytes(entry.bytes) }), el("td", { text: formatCount(entry.files) }))))));
      outcome.say(tn(totals.samples, {
        one: "{count} próbka · {bytes} wysłane", few: "{count} próbki · {bytes} wysłane", many: "{count} próbek · {bytes} wysłane"
      }, { bytes: formatBytes(totals.bytes) }) + (totals.restarts > 0 ? ` · ${t("restartów: {count}", { count: String(totals.restarts) })}` : ""));
    } catch (error) {
      if (request === asked) outcome.say(failureText(error, t("Nie udało się pobrać statystyk. Usługa wysyłająca pliki może być zatrzymana.")), "error");
    }
  };
  range.addEventListener("change", () => void load());
  void load();
  return {
    element: sectionPanel(
      sectionHeading(t("Serwer"), t("Ruch, transfery i cache"), t("Usługa zapisuje jedną próbkę na minutę. Okładki i miniatury nie liczą się do transferów.")),
      el("div", { className: "admin-activity__filters" }, range, outcome.element),
      summary, charts, caches),
    opened: () => void load()
  };
}
