import { mountCaptcha } from "./captcha";
import { appUrl } from "./config";
import { createDialog } from "./dialog";
import { el } from "./dom";
import { field } from "./fields";
import { t } from "./i18n";
import { icon } from "./icons";
import { codeInput } from "./two-factor-ui";
import type { SignInStep } from "./types";

/** Kept free of api.ts, which calls these, so that the two do not import each other. */

type Presence = "same" | "other" | "nobody";

interface SignInDesk {
  username: string;
  look(): Promise<{ who: Presence; provider: string }>;
  password(username: string, password: string, captchaToken: string): Promise<SignInStep>;
  code(code: string): Promise<unknown>;
}

interface Question {
  body: HTMLElement;
  finish(answer: boolean): void;
  closed(): boolean;
}

function ask(title: string, resolve: (answer: boolean) => void): Question {
  const body = el("div", { className: "dialog__body" });
  let answer = false;
  let finished = false;
  const dialog = createDialog({ title, panelClass: "dialog__panel--compact", insists: true, closed: () => { finished = true; resolve(answer); } }, body);
  dialog.open();
  return { body, finish: (given) => { answer = given; dialog.close(); }, closed: () => finished };
}

function passwordInput(): HTMLInputElement {
  return el("input", { className: "input", attrs: { type: "password", name: "password", autocomplete: "current-password", required: true } });
}

function form(question: Question, text: string, fields: Node[], send: string, submit: () => Promise<void>, wrong: (error: unknown) => string): HTMLFormElement {
  const status = el("p", { className: "form-status", attrs: { role: "alert" } });
  const cancel = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Anuluj"));
  const proceed = el("button", { className: "button button--primary", attrs: { type: "submit" } }, send);
  const view = el("form", { className: "stack", attrs: { novalidate: true } },
    el("p", { className: "muted", text }), ...fields, status, el("div", { className: "dialog__actions" }, cancel, proceed));
  cancel.addEventListener("click", () => question.finish(false));
  view.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!view.reportValidity()) return;
    proceed.disabled = true;
    status.textContent = "";
    void submit()
      .catch((error: unknown) => {
        status.textContent = wrong(error);
        view.querySelector<HTMLInputElement>("input[type=password], .twofa-code")?.select();
      })
      .finally(() => { proceed.disabled = false; });
  });
  return view;
}

export function askToSignIn(desk: SignInDesk, explain: (error: unknown) => string): Promise<boolean> {
  return new Promise<boolean>((resolve) => {
    const question = ask(t("Sesja wygasła"), (answer) => {
      document.removeEventListener("visibilitychange", lookAgain);
      window.removeEventListener("focus", lookAgain);
      resolve(answer);
    });
    const kept = t("Zaloguj się ponownie. To, co jest wpisane na stronie, zostaje.");
    const settled = (who: Presence): boolean => {
      if (who === "other") window.location.reload();
      if (who === "same") question.finish(true);
      return who !== "nobody";
    };
    const lookAgain = (): void => {
      if (document.visibilityState === "visible" && !question.closed()) void desk.look().then(({ who }) => settled(who)).catch(() => undefined);
    };
    const show = (view: HTMLElement): void => {
      question.body.replaceChildren(view);
      (view.querySelector<HTMLElement>("input[type=password], .twofa-code") ?? view.querySelector<HTMLElement>("a, button"))?.focus();
    };
    /** The application's CSP admits no other site's script, and a second factor is set up on the sign-in page only. */
    const showElsewhere = (): void => {
      const open = el("a", { className: "button button--primary", attrs: { href: appUrl("login/"), target: "_blank", rel: "noopener" } }, icon("link"), t("Otwórz stronę logowania"));
      const cancel = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Anuluj"));
      cancel.addEventListener("click", () => question.finish(false));
      show(el("div", { className: "stack" },
        el("p", { className: "muted", text: `${kept} ${t("Zrób to w nowej karcie i wróć tutaj.")}` }), el("div", { className: "dialog__actions" }, cancel, open)));
    };
    const showCode = (): void => {
      const input = codeInput(false);
      const label = field(t("Kod z aplikacji"), input);
      let recovery = false;
      const swap = el("button", { className: "link-button", attrs: { type: "button" } }, t("Nie mam telefonu — użyję kodu odzyskiwania"));
      let current = input;
      swap.addEventListener("click", () => {
        recovery = !recovery;
        const next = codeInput(recovery);
        current.replaceWith(next);
        current = next;
        label.firstElementChild!.textContent = recovery ? t("Kod odzyskiwania") : t("Kod z aplikacji");
        swap.textContent = recovery ? t("Mam telefon — wpiszę kod z aplikacji") : t("Nie mam telefonu — użyję kodu odzyskiwania");
        next.focus();
      });
      show(form(question, t("Wpisz 6-cyfrowy kod z aplikacji uwierzytelniającej."), [label, swap], t("Potwierdź"), async () => {
        await desk.code(current.value.trim());
        settled((await desk.look()).who);
      }, explain));
    };
    const showPassword = (provider: string): void => {
      const username = el("input", { className: "input", attrs: { type: "text", name: "username", autocomplete: "username", required: true, maxlength: 32, value: desk.username } });
      const password = passwordInput();
      const captcha = provider === "" ? null : mountCaptcha(provider, "");
      show(form(question, kept, [field(t("Użytkownik"), username), field(t("Hasło"), password), ...(captcha ? [captcha.element] : [])], t("Zaloguj się"), async () => {
        let step: SignInStep;
        try {
          step = await desk.password(username.value.trim(), password.value, captcha ? await captcha.token("login") : "");
        } catch (error) {
          captcha?.reset();
          if ((error as { code?: string }).code === "captcha_required") {
            showElsewhere();
            return;
          }
          throw error;
        }
        if (step.two_factor === "code") showCode();
        else if (step.two_factor) showElsewhere();
        else settled((await desk.look()).who);
      }, explain));
    };
    document.addEventListener("visibilitychange", lookAgain);
    window.addEventListener("focus", lookAgain);
    void desk.look()
      .then(({ who, provider }) => {
        if (settled(who) || question.closed()) return;
        if (provider === "" || provider === "pow") showPassword(provider);
        else showElsewhere();
      })
      .catch(() => { if (!question.closed()) showPassword(""); });
  });
}

export function askForPassword(twoFactor: boolean, submit: (password: string, code: string) => Promise<void>, explain: (error: unknown) => string): Promise<boolean> {
  return new Promise<boolean>((resolve) => {
    const question = ask(t("Podaj swoje hasło"), resolve);
    const password = passwordInput();
    const code = twoFactor ? codeInput(false) : null;
    question.body.replaceChildren(form(
      question,
      t("Ta zmiana daje komuś stały dostęp albo dotyczy zabezpieczeń. Przez 10 minut nie zapytamy ponownie."),
      [field(t("Hasło"), password), ...(code ? [field(t("Kod z aplikacji"), code)] : [])],
      t("Potwierdź"),
      async () => {
        await submit(password.value, code?.value.trim() ?? "");
        question.finish(true);
      },
      explain
    ));
    password.focus();
  });
}
