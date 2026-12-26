import { createDialog } from "./dialog";
import { el } from "./dom";
import { field } from "./fields";
import { icon } from "./icons";
import { t } from "./i18n";

interface ConfirmOptions {
  title: string;
  /** What will happen, in a sentence. Shown under the title. */
  message: string;
  /** The button that goes ahead; "Potwierdź" when not named. */
  confirmLabel?: string;
  /** Draws the button as destructive and puts the first focus on "Anuluj". */
  danger?: boolean;
  /**
   * For what cannot be undone: a field where the given text has to be typed
   * (an account's name before it is deleted); the button stays off until it
   * matches exactly, and the first focus is the field.
   */
  typeToConfirm?: { label: string; expected: string };
}

let sequence = 0;

/** "Are you sure?" True only when the confirming button was pressed. */
export function confirmDialog(options: ConfirmOptions): Promise<boolean> {
  return new Promise<boolean>((resolve) => {
    const text = `confirm-text-${++sequence}`;
    let agreed = false;
    const confirm = el(
      "button",
      { className: `button ${options.danger ? "button--danger" : "button--primary"}`, attrs: { type: "button" } },
      icon(options.danger ? "trash" : "check"),
      options.confirmLabel ?? t("Potwierdź")
    );
    const cancel = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Anuluj"));
    const typed = options.typeToConfirm ? el("input", { className: "input", attrs: { type: "text", autocomplete: "off", spellcheck: "false", autocapitalize: "off" } }) : null;
    if (typed) {
      const matches = (): boolean => typed.value.trim() === options.typeToConfirm?.expected;
      confirm.disabled = true;
      typed.addEventListener("input", () => { confirm.disabled = !matches(); });
      typed.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" || !matches()) return;
        event.preventDefault();
        confirm.click();
      });
    }
    const dialog = createDialog(
      { title: options.title, role: "alertdialog", describedBy: text, panelClass: "dialog__panel--compact", closed: () => resolve(agreed) },
      el("div", { className: "dialog__body" },
        el("p", { text: options.message, attrs: { id: text } }),
        typed && options.typeToConfirm ? field(options.typeToConfirm.label, typed) : null,
        el("div", { className: "dialog__actions" }, cancel, confirm)));
    confirm.addEventListener("click", () => {
      agreed = true;
      dialog.close();
    });
    cancel.addEventListener("click", dialog.close);
    dialog.open(typed ?? (options.danger ? cancel : confirm));
  });
}

/**
 * For a window with something in it that would be lost: Escape, Back, a pull or
 * a press beside it close it at once only while there is nothing to lose.
 */
export function closeOrAsk(unsaved: () => boolean, close: () => void): () => void {
  let asking = false;
  return () => {
    if (asking) return;
    if (!unsaved()) {
      close();
      return;
    }
    asking = true;
    void confirmDialog({
      title: t("Porzucić zmiany?"),
      message: t("Zmiany w tym oknie nie są jeszcze zapisane."),
      confirmLabel: t("Porzuć zmiany"),
      danger: true
    }).then((agreed) => {
      asking = false;
      if (agreed) close();
    });
  };
}
