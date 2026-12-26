import { answerDevice, failureText, lookAtDevice } from "../../shared/api";
import { createDialog } from "../../shared/dialog";
import { deviceName } from "../../shared/device-label";
import { el } from "../../shared/dom";
import { t } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import { showToast } from "../../shared/toast";
import type { SessionResponse } from "../../shared/types";

/** "Let this television in?": what the code belongs to, a word of warning, and the answer. Throws when there is no such code. */
export async function askAboutDevice(code: string, session: SessionResponse): Promise<void> {
  const { device, nearby } = await lookAtDevice(code);
  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const refuse = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Odmów"));
  const allow = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("check"), t("Zaloguj to urządzenie"));
  const dialog = createDialog(
    { title: t("Zalogować to urządzenie?"), panelClass: "dialog__panel--compact" },
    el("div", { className: "dialog__body" },
      el("p", { text: t("{device} prosi o zalogowanie na konto {username} i zostanie na nim, aż go wylogujesz.", { device: deviceName(device), username: session.user.username }) }),
      el("p", { className: `notice ${nearby ? "notice--info" : "notice--error"}`, text: nearby
        ? t("Zgódź się tylko wtedy, gdy ten kod widzisz teraz na swoim ekranie.")
        : t("To urządzenie łączy się z innego miejsca niż Ty. Jeśli ktoś przysłał Ci ten kod, chce wejść na Twoje konto.") }),
      status,
      el("div", { className: "dialog__actions" }, refuse, allow)));
  const answer = (yes: boolean): void => {
    refuse.disabled = allow.disabled = true;
    answerDevice(code, yes).then(() => {
      dialog.close();
      showToast(yes ? t("Urządzenie jest zalogowane. Znajdziesz je na liście sesji.") : t("Urządzenie dostało odmowę."), "success");
    }, (error: unknown) => {
      refuse.disabled = allow.disabled = false;
      status.textContent = failureText(error, t("Nie udało się odpowiedzieć."));
    });
  };
  refuse.addEventListener("click", () => answer(false));
  allow.addEventListener("click", () => answer(true));
  dialog.open(nearby ? allow : refuse);
}

/** The code typed by hand, for a phone whose camera reads no codes. */
export function deviceSignInPanel(session: SessionResponse): HTMLElement {
  const code = el("input", { className: "input twofa-code", attrs: { type: "text", autocomplete: "off", autocapitalize: "characters", spellcheck: "false", maxlength: "8", required: true, placeholder: "ABC DEF", "aria-label": t("Kod z telewizora") } });
  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("arrow"), t("Dalej"));
  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const form = el("form", { className: "account-security__form" }, code, el("div", { className: "account-security__actions" }, submit, status));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit.disabled = true;
    status.textContent = "";
    askAboutDevice(code.value, session).then(() => form.reset(), (error: unknown) => { status.textContent = failureText(error, t("Nie udało się sprawdzić kodu.")); })
      .finally(() => { submit.disabled = false; });
  });
  return el("article", { className: "panel account-panel" },
    el("div", { className: "account-panel__heading" },
      el("div", {}, el("span", { className: "eyebrow", text: t("Bezpieczeństwo") }), el("h2", { text: t("Zaloguj telewizor") }))),
    el("p", { className: "muted", text: t("Na telewizorze otwórz stronę logowania i wybierz „Zaloguj telefonem”. Zeskanuj kod z ekranu albo wpisz go tutaj.") }),
    form);
}
