import { failureText, saveAdminSettings } from "../../shared/api";
import { el } from "../../shared/dom";
import { checkbox, choice, toggle } from "../../shared/fields";
import { t, tn } from "../../shared/i18n";
import type { AdminData } from "../../shared/types";
import { outcomeLine, savedAtOnce, sectionHeading } from "./parts";

const MINUTES = [1, 3, 5, 10, 30, 60];

/** Files that were just copied into a library: whether they are added by themselves, and after how long a silence. */
export function libraryWatchPanel({ settings }: AdminData): HTMLElement {
  const outcome = outcomeLine();
  const on = checkbox(settings.library_watch !== false);
  const kept = settings.library_watch_minutes ?? 3;
  const minutes = choice([...new Set([...MINUTES, kept])].sort((a, b) => a - b).map((count) => [String(count), tn(count, {
    one: "Po {count} minucie spokoju", few: "Po {count} minutach spokoju", many: "Po {count} minutach spokoju"
  })] as const), String(kept), t("Jak długo plik ma leżeć bez zmian"));
  minutes.disabled = !on.checked;
  savedAtOnce(on, outcome, async (wanted) => {
    await saveAdminSettings({ library_watch: wanted });
    return wanted ? t("Zapisano. Nowe pliki będą się dodawać same.") : t("Zapisano. Nowe pliki poczekają na nocny skan.");
  }, () => { minutes.disabled = !on.checked; });
  minutes.addEventListener("change", () => {
    outcome.say(t("Zapisywanie…"));
    saveAdminSettings({ library_watch_minutes: Number(minutes.value) }).then(
      () => outcome.say(t("Zapisano."), "success"),
      (error: unknown) => outcome.say(failureText(error, t("Nie udało się zapisać ustawień.")), "error"));
  });
  return el("article", { className: "panel admin-card" },
    sectionHeading(t("Nowe pliki"), t("W bibliotece zaraz po skopiowaniu"), t("Serwer słucha zmian w folderach bibliotek. Plik, który przez kilka minut leży bez zmian, trafia do biblioteki razem z opisem, bez czekania na noc. Śpiących dysków to nie budzi, a foldery na innych komputerach serwer sprawdza co kwadrans."), "h3"),
    toggle(on, t("Dodawaj nowe pliki na bieżąco")),
    el("p", { className: "muted", text: t("Zanim bezpiecznie odłączysz dysk USB, wyłącz to na chwilę. Dopóki serwer słucha, system uważa dysk za używany.") }),
    el("div", { className: "admin-card__actions" }, minutes, outcome.element));
}
