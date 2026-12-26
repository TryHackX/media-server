import { el, type Child } from "./dom";
import { t } from "./i18n";
import { icon } from "./icons";
import { openModal } from "./modal";
import { dismiss } from "./motion";

interface DialogOptions {
  title: string;
  /** The small line over the title. */
  eyebrow?: string;
  className?: string;
  panelClass?: string;
  role?: "dialog" | "alertdialog";
  /** The element that says what the question is about. */
  describedBy?: string;
  /** Escape, Back, a pull or a press beside it; the cross always closes. */
  leave?: () => void;
  /** What Escape does first: true when it had something else to do. */
  escape?: () => boolean;
  /** A press beside it does nothing: it was not asked for, and may not be waved away by accident. */
  insists?: boolean;
  closed?: () => void;
}

interface Dialog {
  readonly heading: HTMLElement;
  readonly cross: HTMLButtonElement;
  open(focus?: HTMLElement | null): void;
  close(): void;
}

let sequence = 0;

/** The one frame of every window: a backdrop, a header with a cross, a sheet on a phone. On the page only while it is open. */
export function createDialog(options: DialogOptions, ...body: Child[]): Dialog {
  const id = `dialog-${++sequence}`;
  const heading = el("h2", { text: options.title, attrs: { id } });
  const cross = el("button", { className: "icon-button", attrs: { type: "button", "aria-label": t("Zamknij") } }, icon("close"));
  const backdrop = el("button", { className: "dialog__backdrop", attrs: { type: "button", tabindex: "-1", "aria-label": t("Zamknij") } });
  const element = el("div", {
    className: `dialog ${options.className ?? ""}`.trimEnd(),
    attrs: { role: options.role ?? "dialog", "aria-modal": "true", "aria-labelledby": id, "aria-describedby": options.describedBy }
  }, backdrop, el("section", { className: `dialog__panel ${options.panelClass ?? ""}`.trimEnd() },
    el("header", { className: "dialog__header" },
      options.eyebrow ? el("div", {}, el("span", { className: "eyebrow", text: options.eyebrow }), heading) : heading, cross),
    ...body));
  let release: (() => void) | null = null;
  const close = (): void => {
    if (!release) return;
    release();
    release = null;
    dismiss(element);
    options.closed?.();
  };
  const leave = options.leave ?? close;
  cross.addEventListener("click", close);
  if (!options.insists) backdrop.addEventListener("click", leave);
  return {
    heading,
    cross,
    open(focus): void {
      release?.();
      element.setAttribute("aria-hidden", "false");
      document.body.append(element);
      release = openModal(element, { onEscape: () => { if (!options.escape?.()) leave(); }, initialFocus: focus });
    },
    close
  };
}
