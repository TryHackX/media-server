import { createDialog } from "./dialog";
import { el } from "./dom";
import { t } from "./i18n";
import { showToast } from "./toast";

/** Copy text to the clipboard; a page without HTTPS has only the old way, which may refuse as well. Rejected when nothing was copied. */
export async function copyText(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const input = document.createElement("textarea");
  input.setAttribute("readonly", "");
  input.setAttribute("aria-hidden", "true");
  input.value = text;
  input.style.setProperty("position", "fixed");
  input.style.setProperty("opacity", "0");
  const held = document.activeElement;
  // Inside an open dialog, which would take the focus back from anywhere else.
  (held?.closest("[aria-modal]") ?? document.body).append(input);
  input.select();
  const copied = document.execCommand("copy");
  input.remove();
  if (held instanceof HTMLElement) held.focus({ preventScroll: true });
  if (!copied) throw new DOMException("The browser refused to copy.", "NotAllowedError");
}

/**
 * Copy an address and say so. A browser may refuse the clipboard (Safari does, once the press that asked for it is
 * over): the address is then shown, ready to be copied by hand. `published` adds what has already been done.
 */
export async function copyAddress(address: string, published = false): Promise<void> {
  try {
    await copyText(address);
    showToast(published ? t("Lista jest udostępniona, a link skopiowany") : t("Link skopiowany"), "success");
  } catch {
    const shown = el("input", { className: "input", attrs: { type: "text", readonly: true, value: address, "aria-label": t("Adres") } });
    const done = el("button", { className: "button button--primary", attrs: { type: "button" }, text: t("Gotowe") });
    const dialog = createDialog({ title: t("Skopiuj link"), panelClass: "dialog__panel--compact" },
      el("div", { className: "dialog__body stack" },
        el("p", { className: "muted", text: published
          ? t("Lista jest już udostępniona, ale przeglądarka nie pozwoliła skopiować linku. Jest zaznaczony, skopiuj go ręcznie.")
          : t("Przeglądarka nie pozwoliła skopiować linku. Jest zaznaczony, skopiuj go ręcznie.") }),
        shown,
        el("div", { className: "dialog__actions" }, done)));
    done.addEventListener("click", dialog.close);
    dialog.open(shown);
    shown.select();
  }
}

/** Copy the current page address with the given query parameters (share links). */
export function copyShareLink(parameters: Record<string, string>): Promise<void> {
  const url = new URL(window.location.href);
  url.search = "";
  for (const [key, value] of Object.entries(parameters)) url.searchParams.set(key, value);
  return copyAddress(url.href);
}
