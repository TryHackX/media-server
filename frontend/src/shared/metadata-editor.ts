import { failureText, previewUrl, saveArtwork, saveMetadata } from "./api";
import { closeOrAsk, confirmDialog } from "./confirm";
import { CoverPicker } from "./cover-picker";
import { createDialog } from "./dialog";
import { el } from "./dom";
import { field } from "./fields";
import { icon } from "./icons";
import { t } from "./i18n";
import type { ItemEdited, ItemWords, MediaItem } from "./types";

/** The words and the cover of one title. They stay in the catalogue; the file is not touched. */
export function editMetadata(item: MediaItem, onSaved: (change: ItemEdited) => void, onClosed?: () => void): void {
  const film = item.media_kind === "video";
  const input = (value: string | null | undefined): HTMLInputElement =>
    el("input", { className: "input", attrs: { type: "text", maxlength: "512", value: value ?? "" } });
  const title = input(item.title), artist = input(item.artist), album = input(item.album), year = input(item.year), genre = input(item.genre);
  const filename = input(item.relative_path.split("/").pop());
  filename.readOnly = true;
  filename.title = item.relative_path;
  const feedback = el("div", { className: "hidden", attrs: { role: "status", "aria-live": "polite" } });
  const say = (text: string, failed: boolean): void => {
    feedback.className = !text ? "hidden" : failed ? "notice notice--error" : "notice";
    feedback.textContent = text;
  };
  const artwork = new CoverPicker({ hint: t("Wybierz obraz i ustaw kadr."), placeholder: film ? "film" : "music", wide: film, onMessage: say });
  const words = el("div", { className: "metadata-form__words" },
    field(t("Tytuł"), title),
    field(film ? t("Reżyseria") : t("Artysta"), artist),
    field(film ? t("Seria lub kolekcja") : t("Album"), album),
    el("div", { className: "form-grid" }, field(t("Rok"), year), field(t("Gatunek"), genre)));
  const inputs: Record<keyof ItemWords, HTMLInputElement> = { title, artist, album, year, genre };
  /** Only what differs from what was shown: a field nobody touched goes on following the file. */
  const changes = (): Partial<Record<keyof ItemWords, string>> => Object.fromEntries(
    (Object.keys(inputs) as (keyof ItemWords)[]).filter((name) => inputs[name].value.trim() !== (item[name] ?? "")).map((name) => [name, inputs[name].value.trim()]));
  const show = (words: ItemWords): void => {
    Object.assign(item, words);
    for (const name of Object.keys(inputs) as (keyof ItemWords)[]) inputs[name].value = item[name] ?? "";
  };
  const cancel = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Anuluj"));
  const save = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Zapisz zmiany"));
  const restore = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("refresh"), t("Przywróć tagi z pliku"));
  const form = el("form", { className: "metadata-form" },
    field(t("Pełna nazwa pliku"), filename),
    artwork.element,
    words,
    el("div", {}, restore),
    el("p", { className: "form-note", text: film
      ? t("Zmiany są zapisywane w katalogu aplikacji. Plik filmu pozostaje bez zmian.")
      : t("Zmiany są zapisywane w katalogu aplikacji. Oryginalny plik audio pozostaje bez zmian.") }),
    feedback,
    el("div", { className: "metadata-form__actions" }, cancel, save));
  const dialog = createDialog(
    {
      eyebrow: t("Katalog"),
      title: film ? t("Edytuj opis filmu i okładkę") : t("Edytuj metadane i okładkę"),
      panelClass: "dialog__panel--metadata",
      escape: () => artwork.cancelCrop(),
      leave: closeOrAsk(() => Object.keys(changes()).length > 0 || artwork.unsaved(), () => dialog.close()),
      closed: () => {
        artwork.cancelCrop();
        onClosed?.();
      }
    }, form);
  cancel.addEventListener("click", dialog.close);

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void submit();
  });
  const tell = (): void => onSaved({
    id: item.id, title: item.title, artist: item.artist, album: item.album, year: item.year, genre: item.genre, artwork_revision: item.artwork_revision ?? null
  });
  const submit = async (): Promise<void> => {
    save.disabled = restore.disabled = true;
    // Two requests: when the second fails, the words are stored and only the cover is left to be sent again.
    let wordsSaved = false;
    try {
      await artwork.finishCrop();
      const words = changes(), cover = artwork.change();
      if (Object.keys(words).length > 0) {
        show(await saveMetadata(item.id, words));
        wordsSaved = true;
      }
      if (cover !== undefined) {
        item.artwork_revision = await saveArtwork(item.id, cover);
        artwork.markSaved();
      }
      say(wordsSaved ? cover === undefined ? t("Tagi zapisane.") : t("Tagi i okładka zapisane.")
        : cover === undefined ? t("Nic się nie zmieniło.") : cover === null ? t("Okładka usunięta.") : t("Okładka zapisana."), false);
      if (wordsSaved || cover !== undefined) tell();
    } catch (error) {
      if (wordsSaved) tell();
      say(wordsSaved
        ? t("Metadane zostały zapisane, ale okładki nie udało się zapisać. {reason}", { reason: failureText(error, t("Spróbuj ponownie.")) })
        : failureText(error, t("Nie udało się zapisać zmian.")), true);
    } finally {
      save.disabled = restore.disabled = false;
    }
  };
  restore.addEventListener("click", () => {
    void (async () => {
      if (!await confirmDialog({
        title: t("Przywrócić tagi z pliku?"), message: t("Wszystkie poprawki opisu tej pozycji znikną, a pokaże się to, co zapisano w pliku. Okładka zostaje."), confirmLabel: t("Przywróć")
      })) return;
      save.disabled = restore.disabled = true;
      try {
        show(await saveMetadata(item.id, { restore: true }));
        say(t("Przywrócono tagi z pliku."), false);
        tell();
      } catch (error) {
        say(failureText(error, t("Nie udało się zapisać zmian.")), true);
      } finally {
        save.disabled = restore.disabled = false;
      }
    })();
  });

  artwork.reset(previewUrl(item.id, item.artwork_revision));
  dialog.open(title);
}
