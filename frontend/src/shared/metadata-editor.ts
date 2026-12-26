import { failureText, previewUrl, saveArtwork, saveMetadata } from "./api";
import { closeOrAsk } from "./confirm";
import { CoverPicker } from "./cover-picker";
import { createDialog } from "./dialog";
import { el } from "./dom";
import { field, fieldChanges } from "./fields";
import { icon } from "./icons";
import { t } from "./i18n";
import type { MediaItem } from "./types";

/** The words and the cover of one title. They stay in the catalogue; the file is not touched. */
export function editMetadata(item: MediaItem, onSaved: (item: MediaItem) => void): void {
  const film = item.media_kind === "video";
  const input = (value: string | null | undefined): HTMLInputElement =>
    el("input", { className: "input", attrs: { type: "text", maxlength: "512", value: value ?? "" } });
  const title = input(item.title), artist = input(item.artist), album = input(item.album), year = input(item.year), genre = input(item.genre);
  const filename = input(item.relative_path.split("/").pop());
  filename.readOnly = true;
  filename.title = item.relative_path;
  const feedback = el("div", { className: "hidden", attrs: { role: "status", "aria-live": "polite" } });
  const say = (text: string, failed: boolean): void => {
    feedback.className = failed ? "notice notice--error" : "notice";
    feedback.textContent = text;
  };
  const artwork = new CoverPicker({ hint: t("Wybierz obraz, ustaw kadr 1:1 i zatwierdź podgląd."), placeholder: film ? "film" : "music", onMessage: say });
  const words = el("div", { className: "metadata-form__words" },
    field(t("Tytuł"), title),
    field(film ? t("Reżyseria") : t("Artysta"), artist),
    field(film ? t("Seria lub kolekcja") : t("Album"), album),
    el("div", { className: "form-grid" }, field(t("Rok"), year), field(t("Gatunek"), genre)));
  const written = fieldChanges(words);
  const cancel = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Anuluj"));
  const save = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Zapisz zmiany"));
  const form = el("form", { className: "metadata-form" },
    field(t("Pełna nazwa pliku"), filename),
    artwork.element,
    words,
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
      leave: closeOrAsk(() => written.changed() || artwork.unsaved(), () => dialog.close()),
      closed: () => artwork.cancelCrop()
    }, form);
  cancel.addEventListener("click", dialog.close);

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void submit();
  });
  const submit = async (): Promise<void> => {
    save.disabled = true;
    // Two requests: when the second fails, the words are stored and only the cover is left to be sent again.
    let wordsSaved = false;
    try {
      await saveMetadata(item.id, { title: title.value, artist: artist.value, album: album.value, year: year.value, genre: genre.value });
      wordsSaved = true;
      written.keep();
      Object.assign(item, {
        title: title.value.trim() || item.title,
        artist: artist.value.trim() || null,
        album: album.value.trim() || null,
        year: year.value.trim() || null,
        genre: genre.value.trim() || null
      });
      const change = artwork.change();
      if (change !== undefined) await saveArtwork(item.id, change);
      artwork.markSaved();
      say(t("Metadane i okładka zostały zapisane."), false);
      onSaved(item);
    } catch (error) {
      if (wordsSaved) onSaved(item);
      say(wordsSaved
        ? t("Metadane zostały zapisane, ale okładki nie udało się zapisać. {reason}", { reason: failureText(error, t("Spróbuj ponownie.")) })
        : failureText(error, t("Nie udało się zapisać zmian.")), true);
    } finally {
      save.disabled = false;
    }
  };

  artwork.reset(`${previewUrl(item.id)}&revision=${Date.now()}`);
  dialog.open(title);
}
