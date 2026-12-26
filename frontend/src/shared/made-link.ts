import { copyText } from "./clipboard";
import { createDialog } from "./dialog";
import { el } from "./dom";
import { icon } from "./icons";
import { t } from "./i18n";
import { encodeQr, qrSvg } from "./qr";

/** A link that is a key: it is shown once, with a code to scan and the ways to send it on. */
interface MadeLink {
  element: HTMLElement;
  buttons: HTMLElement[];
  show(url: string): void;
  /** Whether it was copied or sent on. */
  taken(): boolean;
  /** Puts the reader back on the address and says it is not taken yet. */
  remind(): void;
}

export function madeLink(name: string, say: (text: string) => void): MadeLink {
  const address = el("input", { className: "input", attrs: { type: "text", readonly: true, "aria-label": t("Adres linku") } });
  const code = el("div", { className: "qr-beside__code" });
  const element = el("div", { className: "qr-beside hidden" }, code,
    el("div", { className: "qr-beside__text" },
      el("p", { className: "muted", text: t("Skopiuj adres teraz albo pokaż kod do zeskanowania. Później nie da się ich odczytać, można tylko wydać nowy link.") }),
      address));
  // The system's own window for sending things on, where there is one: a phone's holds the messengers.
  const send = el("button", { className: "button button--primary hidden", attrs: { type: "button" } }, icon("share"), t("Udostępnij"));
  const copy = el("button", { className: "button button--secondary hidden", attrs: { type: "button" } }, icon("link"), t("Kopiuj link"));
  let taken = false;
  const point = (): void => {
    address.focus();
    address.select();
  };
  address.addEventListener("copy", () => { taken = true; });
  send.addEventListener("click", () => {
    // Closed without a choice, the system's window changes nothing here.
    void navigator.share({ title: name, url: address.value }).then(() => { taken = true; }, () => undefined);
  });
  copy.addEventListener("click", () => {
    void copyText(address.value).then(() => {
      taken = true;
      say(t("Link skopiowany"));
    }, () => {
      // The clipboard can be refused (no permission, a page not in front). The address is right there.
      point();
      say(t("Nie udało się skopiować — adres jest zaznaczony, skopiuj go ręcznie."));
    });
  });
  return {
    element,
    buttons: [send, copy],
    show(url) {
      address.value = url;
      code.replaceChildren(qrSvg(encodeQr(url), t("Kod QR do zeskanowania telefonem")));
      element.classList.remove("hidden");
      copy.classList.remove("hidden");
      send.classList.toggle("hidden", typeof navigator.share !== "function");
      point();
    },
    taken: () => taken,
    remind() {
      point();
      say(t("Adres nie jest jeszcze skopiowany, a drugi raz się nie pokaże."));
    }
  };
}

/** A window for a link that has just been made. Nothing but its X closes it before the link is taken. */
export function showMadeLink(title: string, about: string, url: string): void {
  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const link = madeLink(title, (text) => { status.textContent = text; });
  const dialog = createDialog({ title, panelClass: "dialog__panel--compact", leave: () => link.taken() ? dialog.close() : link.remind() },
    el("div", { className: "dialog__body" },
      el("p", { className: "muted", text: about }), link.element,
      el("div", { className: "dialog__actions" }, ...link.buttons, status)));
  dialog.open();
  link.show(url);
}
