import { collectionPreviewUrl, failureText, saveCollectionArtwork } from "../../shared/api";
import { closeOrAsk } from "../../shared/confirm";
import { CoverPicker } from "../../shared/cover-picker";
import { createDialog } from "../../shared/dialog";
import { el } from "../../shared/dom";
import { icon } from "../../shared/icons";
import { t } from "../../shared/i18n";

/** A playlist's own cover, with the tag editor's picker. `onSaved` draws the page again; the window closes after it has. */
export function openCoverDialog(collectionId: number, hasArtwork: boolean, onSaved: () => Promise<void>): void {
  const status = el("span", { className: "form-status", attrs: { role: "status" } });
  const cover = new CoverPicker({
    hint: t("Wybierz obraz, ustaw kadr 1:1 i zapisz. Bez własnej okładki playlista pokazuje okładki swoich utworów."),
    placeholder: "list",
    onMessage: (text) => { status.textContent = text; }
  });
  const cancel = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Anuluj"));
  const save = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("check"), t("Zapisz okładkę"));
  const dialog = createDialog(
    {
      eyebrow: t("Playlista"),
      title: t("Okładka playlisty"),
      panelClass: "dialog__panel--metadata",
      escape: () => cover.cancelCrop(),
      leave: closeOrAsk(() => cover.unsaved(), () => dialog.close()),
      closed: () => cover.cancelCrop()
    },
    el("div", { className: "metadata-form metadata-form--status" }, cover.element, el("div", { className: "metadata-form__actions" }, status, cancel, save)));
  cancel.addEventListener("click", dialog.close);
  const store = async (): Promise<void> => {
    await cover.finishCrop();
    const change = cover.change();
    if (change === undefined) {
      status.textContent = t("Najpierw wybierz nową okładkę albo ją usuń.");
      return;
    }
    status.textContent = t("Zapisywanie…");
    await saveCollectionArtwork(collectionId, change);
    cover.markSaved();
    status.textContent = change === null ? t("Okładka usunięta.") : t("Okładka zapisana.");
    await onSaved();
    window.setTimeout(dialog.close, 700);
  };
  save.addEventListener("click", () => {
    save.disabled = true;
    store()
      .catch((error: unknown) => { status.textContent = failureText(error, t("Nie udało się zapisać okładki.")); })
      .finally(() => { save.disabled = false; });
  });
  cover.reset(hasArtwork ? collectionPreviewUrl(collectionId, String(Date.now())) : null);
  dialog.open();
}
