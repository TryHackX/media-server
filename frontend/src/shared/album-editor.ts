import { correctMany, failureText, type SharedWords } from "./api";
import { closeOrAsk } from "./confirm";
import { createDialog } from "./dialog";
import { el } from "./dom";
import { field } from "./fields";
import { t, tn } from "./i18n";
import { icon } from "./icons";
import { showToast } from "./toast";
import type { MediaItem } from "./types";

type Word = keyof Required<SharedWords>;

/** The words the tracks of one folder share, corrected at once. Titles stay, and so do the files. */
export function editAlbum(folder: string, tracks: MediaItem[], changed: () => void): void {
  const names: Record<Word, string> = { artist: t("Artysta"), album: t("Album"), year: t("Rok"), genre: t("Gatunek") };
  const inputs = {} as Record<Word, HTMLInputElement>;
  const were = {} as Record<Word, string>;
  for (const name of Object.keys(names) as Word[]) {
    const had = new Set(tracks.map((track) => track[name] ?? ""));
    were[name] = had.size === 1 ? [...had][0]! : "";
    inputs[name] = el("input", { className: "input", attrs: { type: "text", maxlength: name === "year" ? "16" : name === "genre" ? "191" : "512", value: were[name],
      ...(had.size > 1 ? { placeholder: t("Różne: {count}", { count: had.size }) } : {}) } });
  }
  const changes = (): SharedWords => Object.fromEntries((Object.keys(inputs) as Word[])
    .filter((name) => inputs[name].value.trim() !== were[name]).map((name) => [name, inputs[name].value.trim()]));
  const list = el("ol", { className: "album-form__tracks" });
  const preview = (): void => {
    const words = changes();
    list.replaceChildren(...tracks.map((track) => el("li", {}, el("span", { text: track.title }),
      ...(Object.keys(words) as Word[]).filter((name) => (track[name] ?? "") !== words[name]).map((name) => el("small", { className: "muted", text: `${names[name]}: ${track[name] || "—"} → ${words[name] || "—"}` })))));
    save.disabled = Object.keys(words).length === 0;
  };
  const status = el("span", { className: "form-status", attrs: { role: "status" } });
  const cancel = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Anuluj"));
  const save = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Zapisz zmiany"));
  const form = el("form", { className: "metadata-form" },
    el("div", { className: "metadata-form__words" }, field(names.artist, inputs.artist), field(names.album, inputs.album),
      el("div", { className: "form-grid" }, field(names.year, inputs.year), field(names.genre, inputs.genre))),
    el("p", { className: "form-note", text: t("Zmieni się tylko to pole, które poprawisz. Tytuły zostają, a pliki na dysku pozostają bez zmian.") }),
    list, status, el("div", { className: "metadata-form__actions" }, cancel, save));
  const dialog = createDialog({
    eyebrow: tn(tracks.length, { one: "{count} utwór", few: "{count} utwory", many: "{count} utworów" }), title: t("Popraw opisy: {folder}", { folder }),
    panelClass: "dialog__panel--metadata", leave: closeOrAsk(() => Object.keys(changes()).length > 0, () => dialog.close())
  }, form);
  cancel.addEventListener("click", dialog.close);
  for (const input of Object.values(inputs)) input.addEventListener("input", preview);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    save.disabled = true;
    correctMany([{ ...changes(), media_item_ids: tracks.map(({ id }) => id) }]).then((before) => {
      dialog.close();
      changed();
      showToast(tn(tracks.length, { one: "Poprawiono opis {count} utworu.", few: "Poprawiono opisy {count} utworów.", many: "Poprawiono opisy {count} utworów." }), "success", {
        label: t("Cofnij"),
        run: () => void correctMany(before).then(changed, (error: unknown) => showToast(failureText(error, t("Nie udało się cofnąć zmiany.")), "error"))
      });
    }, (error: unknown) => {
      status.textContent = failureText(error, t("Nie udało się zapisać zmian."));
      save.disabled = false;
    });
  });
  preview();
  dialog.open(inputs.artist);
}
