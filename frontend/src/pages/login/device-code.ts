import { ApiError, askForDeviceCode, collectDeviceSignIn, failureText } from "../../shared/api";
import { appUrl } from "../../shared/config";
import { el } from "../../shared/dom";
import { t } from "../../shared/i18n";
import { encodeQr, qrSvg } from "../../shared/qr";

const ASK_EVERY_MS = 3000;
/** Codes shown one after another before the page waits for a press: a television left on this page asks for half an hour. */
const CODES_IN_A_ROW = 6;

/** Where a phone lands from the QR code: the account page, which asks about the device (account/device-sign-in.ts). */
const confirmAddress = (code: string): string => new URL(`${appUrl("account/")}?device=${code}`, window.location.href).href;

/**
 * Signing in with a phone (DeviceLogins.php): a code on this screen, confirmed on another where somebody is signed in.
 * The page asks until it is let in, turned away, or left.
 */
export function deviceCode(signedIn: () => void): { element: HTMLElement; stop(): void } {
  const screen = el("div", { className: "device-code" });
  let timer = 0, codes = 0, stopped = false;
  const wait = (then: () => Promise<void>): void => {
    if (!stopped) timer = window.setTimeout(() => void then(), ASK_EVERY_MS);
  };
  const say = (text: string): void => {
    const again = el("button", { className: "button button--primary", attrs: { type: "button" } }, t("Pokaż nowy kod"));
    again.addEventListener("click", () => {
      codes = 0;
      void show();
    });
    screen.replaceChildren(el("p", { className: "notice notice--info", text, attrs: { role: "status" } }), again);
    again.focus();
  };
  const show = async (): Promise<void> => {
    codes += 1;
    let code: string;
    try {
      ({ code } = await askForDeviceCode());
    } catch (error) {
      if (!stopped) say(failureText(error, t("Nie udało się pobrać kodu.")));
      return;
    }
    if (stopped) return;
    screen.replaceChildren(
      el("div", { className: "device-code__qr" }, qrSvg(encodeQr(confirmAddress(code)), t("Kod QR do zeskanowania telefonem"))),
      el("p", { className: "device-code__letters", text: `${code.slice(0, 3)} ${code.slice(3)}`, attrs: { "aria-label": code.split("").join(" ") } }),
      el("p", { className: "muted", text: t("Zeskanuj kod telefonem albo wpisz go w telefonie: Moje konto, Bezpieczeństwo, Zaloguj telewizor. Kod zmienia się co 5 minut.") })
    );
    wait(ask);
  };
  const ask = async (): Promise<void> => {
    let state: string;
    try {
      ({ state } = await collectDeviceSignIn());
    } catch (error) {
      // Nobody answered: the code is as good as it was. An account that may not come in is another matter.
      if (error instanceof ApiError && error.status < 500) say(failureText(error, t("Nie udało się zalogować.")));
      else wait(ask);
      return;
    }
    if (stopped) return;
    if (state === "signed_in") signedIn();
    else if (state === "refused") say(t("Na telefonie odmówiono tego logowania."));
    else if (state === "waiting") wait(ask);
    else if (codes < CODES_IN_A_ROW) void show();
    else say(t("Kod stracił ważność."));
  };
  void show();
  return {
    element: screen,
    stop: () => {
      stopped = true;
      window.clearTimeout(timer);
    }
  };
}
