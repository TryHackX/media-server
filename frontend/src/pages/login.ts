import "../styles/core.css";

import {
  ApiError,
  activateAccount,
  confirmEmailChange,
  forgottenPassword,
  getAuthState,
  getSession,
  passwordByLink,
  resendActivation,
  signIn,
  signInSecondFactor,
  signUp,
  type AuthState
} from "../shared/api";
import { mountCaptcha, type CaptchaWidget } from "../shared/captcha";
import { codeInput, recoveryCodesView, setupView } from "../shared/two-factor-ui";
import type { SignInStep } from "../shared/types";
import { appBase, appUrl } from "../shared/config";
import { safeLanding } from "../shared/landing";
import { el, requireRoot } from "../shared/dom";
import { passwordPair } from "../shared/fields";
import { loadLanguage, t, visitorLanguage } from "../shared/i18n";
import { icon, primeIconFont } from "../shared/icons";
import { StreamRecovery } from "../shared/stream-recovery";
import { walkWithArrows } from "../shared/spatial-nav";
import { isTelevision } from "../shared/device-label";
import { deviceCode } from "./login/device-code";

type Mode = "login" | "register";

primeIconFont();
walkWithArrows();

// Signing in happens before there is an account to read a preference from, so this one page follows the browser instead.
document.documentElement.lang = await loadLanguage(visitorLanguage());

const root = requireRoot();
// An error interrupts (`alert`), anything else waits its turn (`status`).
const notice = el("div", { className: "notice hidden", attrs: { role: "status" } });
const card = el("div", { className: "login-card" });
let authState: AuthState | null = null;
let captcha: CaptchaWidget | null = null;
let openResend: () => void = () => undefined;
/** Sent before the server said what the form needs: it goes out once that is known. */
let sending: "too early" | "once ready" | "at once" = "too early";

/**
 * Where to land after signing in. api.ts sends an expired session here with `?next=` naming the page it was thrown
 * out of, so the trip back to sign in costs the reader their place only once.
 */
function landingUrl(): string {
  return safeLanding(new URLSearchParams(window.location.search).get("next"), window.location.origin, appBase, appUrl("login/"), appUrl());
}

function field(id: string, label: string, attrs: Record<string, unknown>): { wrap: HTMLElement; input: HTMLInputElement } {
  const input = el("input", { className: "input", attrs: { id, name: id, ...attrs } }) as HTMLInputElement;
  const wrap = el(
    "label",
    { className: "field", attrs: { for: id } },
    el("span", { className: "field__label", text: label }),
    input
  );
  return { wrap, input };
}

function say(text: string, kind: "error" | "success" | "info" = "error"): void {
  notice.className = `notice notice--${kind === "error" ? "error" : kind === "success" ? "success" : "info"}`;
  notice.setAttribute("role", kind === "error" ? "alert" : "status");
  notice.textContent = text;
}

function clearNotice(): void {
  notice.className = "notice hidden";
  notice.textContent = "";
}

/** Turn a bridge failure into something a person can act on. */
function explain(error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return t("Serwer nie odpowiada. Spróbuj za chwilę.");
  if (error.status === 401) return t("Nieprawidłowy login lub hasło.");
  // The challenge was closed without being solved (the request layer asked for it).
  if (error.status === 428) return t("Potwierdź, że nie jesteś robotem.");
  // Of a link the bridge says only that it is wrong; the page's own sentence says more.
  if (error.fromServer && error.status !== 404) return error.message;
  return error.status < 500 ? fallback : t("Usługa jest chwilowo niedostępna.");
}

/** The code on screen, while it is the way in. */
let phone: ReturnType<typeof deviceCode> | null = null;

/** Nobody types a long password with a remote: a code for a phone stands in its place. */
function renderPhone(): void {
  clearNotice();
  phone?.stop();
  phone = deviceCode(() => void getSession().then(() => window.location.assign(landingUrl())));
  const back = el("button", { className: "button button--ghost", attrs: { type: "button" } }, t("Zaloguj hasłem"));
  back.addEventListener("click", () => {
    render("login");
    card.querySelector<HTMLInputElement>("#username")?.focus();
  });
  document.title = `${t("Logowanie")} · TryHackX Media`;
  card.replaceChildren(el("div", { className: "stack" }, el("h2", { text: t("Zaloguj telefonem"), attrs: { id: "login-title" } })), notice, phone.element, el("div", { className: "login-card__footer" }, back));
}

function render(mode: Mode): void {
  clearNotice();
  phone?.stop();
  phone = null;
  const registering = mode === "register";
  const heading = registering ? t("Załóż konto") : t("Zaloguj się");
  const nameRule = t("3–32 znaki: litery bez polskich znaków, cyfry, kropka, myślnik, podkreślenie");
  const lead = !registering ? t("Użyj obecnego konta. Hasło nie jest zapisywane w przeglądarce.")
    : !authState?.requires_activation ? t("Zalogujesz się od razu po założeniu konta.")
    : authState.sends_mail ? t("Po wysłaniu formularza potwierdź adres e-mail linkiem, który do Ciebie wyślemy.")
    : t("Konto uruchomi administrator. Ten serwer nie wysyła poczty.");

  document.title = `${registering ? t("Rejestracja") : t("Logowanie")} · TryHackX Media`;
  const username = field("username", t("Użytkownik"), {
    type: "text",
    autocomplete: "username",
    required: true,
    maxlength: 32,
    ...(registering ? { pattern: "[A-Za-z0-9._\\-]{3,32}", title: nameRule, "aria-describedby": "username-rule" } : {})
  });
  if (registering) username.wrap.append(el("small", { className: "field__hint", text: nameRule, attrs: { id: "username-rule" } }));
  const email = field("email", t("Adres e-mail"), { type: "email", autocomplete: "email", required: true, maxlength: 254 });
  const password = field("password", registering ? t("Hasło (min. 12 znaków)") : t("Hasło"), {
    type: "password",
    autocomplete: registering ? "new-password" : "current-password",
    required: true,
    ...(registering ? { minlength: 12 } : {})
  });

  const borrowed = el("input", { attrs: { type: "checkbox", id: "borrowed", name: "borrowed" } });
  const device = el("label", { className: "login-form__device", attrs: { for: "borrowed" } }, borrowed,
    el("span", { text: t("To nie jest moje urządzenie. Wyloguj mnie po zamknięciu przeglądarki.") }));

  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } },
    registering ? t("Załóż konto") : t("Zaloguj się")) as HTMLButtonElement;

  const form = el("form", { className: "login-form", attrs: { novalidate: true } },
    username.wrap,
    ...(registering ? [email.wrap] : []),
    password.wrap,
    ...(registering ? [] : [device])
  );

  captcha = authState && (registering ? authState.captcha.register : authState.captcha.login)
    ? mountCaptcha(authState.captcha.provider, authState.captcha.site_key)
    : null;
  if (captcha) form.append(captcha.element);
  form.append(notice, submit);

  const footer = el("div", { className: "login-card__footer" });
  if (authState?.registration_enabled) {
    const swap = el("button", { className: "button button--ghost", attrs: { type: "button" } },
      registering ? t("Mam już konto") : t("Nie masz konta? Załóż je"));
    swap.addEventListener("click", () => {
      render(registering ? "login" : "register");
      card.querySelector<HTMLInputElement>("#username")?.focus();
    });
    footer.append(swap);
  }
  if (!registering) {
    const byPhone = el("button", { className: "link-button", attrs: { type: "button" } }, t("Zaloguj telefonem"));
    byPhone.addEventListener("click", renderPhone);
    footer.append(passwordForgotten(), byPhone);
    if (authState?.sends_mail) footer.append(activationResend());
  }

  card.replaceChildren(
    el("div", { className: "stack" },
      el("span", { className: "status-pill status-pill--success", text: t("Bezpieczna sesja") }),
      el("h2", { text: heading, attrs: { id: "login-title" } }),
      el("p", { className: "muted", text: lead })
    ),
    form,
    footer
  );

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    submit.disabled = true;
    const original = submit.textContent;
    submit.textContent = registering ? t("Zakładanie…") : t("Sprawdzanie…");
    clearNotice();
    if (sending !== "at once") {
      sending = "once ready";
      return;
    }
    try {
      // Asynchronous for every provider: v3 runs here, proof of work may still be searching.
      const token = captcha ? await captcha.token(registering ? "register" : "login") : "";
      if (captcha && token === "") {
        say(captcha.trouble() || t("Potwierdź, że nie jesteś robotem."));
        return;
      }
      if (registering) {
        const result = await signUp(username.input.value.trim(), email.input.value.trim(), password.input.value, token);
        render("login");
        say(
          result.status === "active"
            ? t("Konto gotowe. Możesz się zalogować.")
            : result.spooled ? t("Konto założone. Ten serwer nie wysyła poczty, więc konto uruchomi administrator.")
            : t("Konto założone. Sprawdź pocztę i kliknij link aktywacyjny."),
          "success"
        );
        return;
      }
      const step = await signIn(username.input.value.trim(), password.input.value, token, borrowed.checked);
      if (step.two_factor) {
        renderSecondFactor(step);
        return;
      }
      await getSession();
      window.location.assign(landingUrl());
    } catch (error) {
      say(explain(error, registering
        ? t("Sprawdź dane: nazwa 3-32 znaki, poprawny adres i hasło min. 12 znaków. Nazwa lub adres mogą być zajęte.")
        : t("Nieprawidłowy login lub hasło.")));
      if (error instanceof ApiError && error.status === 401) password.input.value = "";
      if (error instanceof ApiError && error.code === "account_pending") openResend();
      else password.input.focus();
      captcha?.reset();
    } finally {
      submit.disabled = false;
      submit.textContent = original;
    }
  });
}

/**
 * The second step of signing in, when the account has two-factor sign-in on (a code from the app, or a recovery
 * code) or an operator requires it of administrators and this one has none yet (set it up here, then the code).
 * The server holds a ticket for a few minutes between the steps; the session itself only opens once the code is
 * accepted.
 */
function renderSecondFactor(step: SignInStep): void {
  clearNotice();
  const setup = step.two_factor === "setup" && step.secret && step.otpauth_uri;
  let recovery = false;
  const label = el("span", { className: "field__label" });
  let input = codeInput(false);
  const wrap = el("label", { className: "field" }, label, input);
  const paintLabel = (): void => {
    label.textContent = recovery ? t("Kod odzyskiwania") : t("Kod z aplikacji");
  };
  paintLabel();
  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, t("Potwierdź")) as HTMLButtonElement;
  const form = el("form", { className: "login-form", attrs: { novalidate: true } },
    ...(setup ? [setupView(step.secret ?? "", step.otpauth_uri ?? "")] : []),
    wrap,
    notice,
    submit
  );
  const footer = el("div", { className: "login-card__footer" });
  const back = el("button", { className: "button button--ghost", attrs: { type: "button" } }, t("Wróć do logowania"));
  back.addEventListener("click", () => render("login"));
  footer.append(back);
  if (!setup) {
    const toggle = el("button", { className: "link-button", attrs: { type: "button" } }, t("Nie mam telefonu — użyję kodu odzyskiwania"));
    toggle.addEventListener("click", () => {
      recovery = !recovery;
      const next = codeInput(recovery);
      input.replaceWith(next);
      input = next;
      paintLabel();
      toggle.textContent = recovery ? t("Mam telefon — wpiszę kod z aplikacji") : t("Nie mam telefonu — użyję kodu odzyskiwania");
      input.focus();
    });
    footer.append(toggle);
  }
  card.replaceChildren(
    el("div", { className: "stack" },
      el("span", { className: "status-pill status-pill--success", text: t("Bezpieczna sesja") }),
      el("h2", { text: t("Weryfikacja dwuetapowa"), attrs: { id: "login-title" } }),
      el("p", { className: "muted", text: setup
        ? t("Administrator wymaga weryfikacji dwuetapowej od kont administratorów. Dodaj konto w aplikacji uwierzytelniającej i wpisz pokazany kod.")
        : t("Wpisz 6-cyfrowy kod z aplikacji uwierzytelniającej.") })
    ),
    form,
    footer
  );
  input.focus();
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (input.value.trim() === "") {
      input.focus();
      return;
    }
    submit.disabled = true;
    clearNotice();
    try {
      const result = await signInSecondFactor(input.value.trim());
      if (result.recovery_codes && result.recovery_codes.length > 0) {
        // Shown once, right after the forced setup; the session is already open.
        card.replaceChildren(
          el("div", { className: "stack" },
            el("h2", { text: t("Weryfikacja dwuetapowa włączona"), attrs: { id: "login-title" } })
          ),
          recoveryCodesView(result.recovery_codes, () => window.location.assign(landingUrl()), t("Dalej"))
        );
        return;
      }
      await getSession();
      window.location.assign(landingUrl());
    } catch (error) {
      const message = explain(error, t("Nieprawidłowy kod."));
      const over = error instanceof ApiError
        && (error.status === 429 || error.status === 403 || message === t("Logowanie wygasło. Zaloguj się ponownie."));
      if (over) render("login");
      say(message);
      if (over) return;
      input.value = "";
      input.focus();
    } finally {
      submit.disabled = false;
    }
  });
}

/**
 * A line that opens a field for an address where it stands, and asks for a letter to it. The answer is the same either
 * way: whether an address has an account is not something this page should reveal.
 */
function askForLetter({ name, ask, address, button, done, send }: { name: string; ask: string; address: string; button: string; done: string; send: (email: string) => Promise<unknown> }): { element: HTMLElement; show(): void } {
  const open = el("button", { className: "link-button", attrs: { type: "button", "aria-expanded": "false" } }, ask);
  const email = el("input", { className: "input", attrs: { type: "email", name, autocomplete: "email", required: true, maxlength: 254, "aria-label": address, placeholder: address } });
  const submit = el("button", { className: "button button--secondary", attrs: { type: "submit" } }, button);
  const form = el("form", { className: "login-resend__form hidden", attrs: { novalidate: true } }, email, submit);
  const show = (visible: boolean): void => {
    form.classList.toggle("hidden", !visible);
    open.setAttribute("aria-expanded", String(visible));
    if (visible) email.focus();
  };
  open.addEventListener("click", () => show(form.classList.contains("hidden")));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    submit.disabled = true;
    void send(email.value.trim()).then(() => {
      show(false);
      email.value = "";
      say(done, "success");
    }, (error: unknown) => say(explain(error, t("Nie udało się wysłać linku.")))).finally(() => { submit.disabled = false; });
  });
  return { element: el("div", { className: "login-resend" }, open, form), show: () => show(true) };
}

function activationResend(): HTMLElement {
  const resend = askForLetter({
    name: "resend-email", ask: t("Nie dotarł link aktywacyjny?"), address: t("Adres e-mail użyty przy rejestracji"), button: t("Wyślij link ponownie"),
    done: t("Jeżeli konto czeka na potwierdzenie, link został wysłany ponownie."), send: resendActivation
  });
  openResend = resend.show;
  return resend.element;
}

function passwordForgotten(): HTMLElement {
  if (authState?.sends_mail) {
    return askForLetter({
      name: "forgotten-email", ask: t("Nie pamiętam hasła"), address: t("Adres e-mail konta"), button: t("Wyślij link"),
      done: t("Jeżeli to adres konta, przyjdzie na niego link do nowego hasła. Działa 30 minut."), send: forgottenPassword
    }).element;
  }
  const ask = el("button", { className: "link-button", attrs: { type: "button" } }, t("Nie pamiętam hasła"));
  ask.addEventListener("click", () => say(t("Ten serwer nie wysyła poczty. Poproś administratora o link do nowego hasła."), "info"));
  return ask;
}

/** Whoever came with a link from an invitation, or for a new password, sets it here and signs in with it. */
async function renderNewPassword(token: string): Promise<void> {
  let username: string;
  try {
    username = await passwordByLink(token);
  } catch (error) {
    say(explain(error, t("Ten link jest nieprawidłowy, wygasł lub został już użyty.")));
    return;
  }
  clearNotice();
  const password = field("new-password", t("Hasło (min. 12 znaków)"), { type: "password", autocomplete: "new-password", required: true, minlength: 12 });
  const again = field("again", t("Powtórz hasło"), { type: "password", autocomplete: "new-password", required: true });
  passwordPair(password.input, again.input);
  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, t("Zapisz hasło"));
  const form = el("form", { className: "login-form", attrs: { novalidate: true } },
    // Read by a browser that keeps passwords: whose this one is.
    el("input", { attrs: { type: "text", name: "username", autocomplete: "username", value: username, hidden: true } }),
    password.wrap, again.wrap, notice, submit);
  card.replaceChildren(
    el("div", { className: "stack" },
      el("h2", { text: t("Ustaw hasło"), attrs: { id: "login-title" } }),
      el("p", { className: "muted", text: t("Konto: {username}", { username }) })),
    form);
  password.input.focus();
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    submit.disabled = true;
    clearNotice();
    void passwordByLink(token, password.input.value, again.input.value).then(() => {
      render("login");
      card.querySelector<HTMLInputElement>("#username")!.value = username;
      card.querySelector<HTMLInputElement>("#password")!.focus();
      say(t("Hasło ustawione. Możesz się zalogować."), "success");
    }, (error: unknown) => {
      say(explain(error, t("Ten link jest nieprawidłowy, wygasł lub został już użyty.")));
      submit.disabled = false;
    });
  });
}

/** Consume an activation link before drawing the form, so the result is visible. */
async function consumeActivation(): Promise<void> {
  const token = new URLSearchParams(window.location.search).get("activate");
  if (token === null) return;
  // Drop the token from the address bar so it is not kept in history.
  window.history.replaceState(null, "", window.location.pathname);
  try {
    const result = await activateAccount(token);
    say(t("Konto {username} zostało potwierdzone. Możesz się zalogować.", { username: result.username }), "success");
  } catch (error) {
    say(explain(error, t("Link aktywacyjny jest nieprawidłowy, wygasł lub został już użyty.")));
  }
}

/** Consume an e-mail-change confirmation link, mailed to the new address. */
async function consumeEmailChange(): Promise<void> {
  const token = new URLSearchParams(window.location.search).get("email_change");
  if (token === null) return;
  window.history.replaceState(null, "", window.location.pathname);
  try {
    const result = await confirmEmailChange(token);
    say(t("Nowy adres e-mail konta {username} został potwierdzony.", { username: result.username }), "success");
  } catch (error) {
    say(explain(error, t("Link potwierdzający jest nieprawidłowy, wygasł lub został już użyty.")));
  }
}

root.replaceChildren(
  el("main", { className: "login-page" },
    el("section", { className: "login-visual", attrs: { "aria-label": "TryHackX Media" } },
      el("a", { className: "brand", attrs: { href: appUrl() } },
        el("span", { className: "brand__mark" }, icon("server")),
        el("span", { className: "brand__copy" }, "TryHackX Media", el("small", { text: t("Serwer domowy") }))
      ),
      el("div", { className: "login-visual__copy" },
        el("span", { className: "status-pill status-pill--success", text: t("Prywatna biblioteka") }),
        el("h1", { text: t("Muzyka i filmy. Jedno miejsce.") }),
        el("p", { className: "muted",
          text: t("Wspólny, lekki interfejs oraz transfer przygotowany do dużych plików i wznawiania.") })
      ),
      el("small", { text: t("Dostęp wyłącznie dla autoryzowanych użytkowników.") })
    ),
    el("section", { className: "login-panel", attrs: { "aria-labelledby": "login-title" } }, card)
  )
);

// Another such link opened where this page is already open changes only what stands behind the "#".
window.addEventListener("hashchange", () => window.location.reload());

void (async () => {
  // A mailed link must be consumed even when a session is already open, so the
  // signed-in redirect waits until we know no token is in the address bar.
  const params = new URLSearchParams(window.location.search);
  // Behind the "#" it is sent to nobody; out of the address bar it is kept in no history either.
  const newPassword = new URLSearchParams(window.location.hash.slice(1)).get("password");
  if (newPassword !== null) window.history.replaceState(null, "", window.location.pathname + window.location.search);
  const hasMailToken = params.has("activate") || params.has("email_change") || newPassword !== null;
  const byPhone = isTelevision() && !hasMailToken;
  // The form first. It needs nothing from the server to be drawn; what the server adds — the anti-bot widget, the
  // link to registration — is laid in when the answer comes.
  if (byPhone) card.replaceChildren(notice);
  else render("login");
  if (params.has("logged_out")) say(t("Wylogowano."), "success");
  // One question answers both "is somebody signed in" and "what does the form need": asking for the session would
  // be a 401 in the console on every ordinary visit.
  const state = await askUntilAnswered();
  if (state.authenticated && !hasMailToken) {
    window.location.replace(landingUrl());
    return;
  }
  if (newPassword !== null) {
    authState = state;
    redrawKeepingInput();
    await renderNewPassword(newPassword);
    return;
  }
  if (state.authenticated) {
    // Signed in, and here only for a link from a letter: no form to fill in, just the answer and the way on.
    card.replaceChildren(
      el("div", { className: "stack" }, el("h2", { text: t("Potwierdzanie adresu"), attrs: { id: "login-title" } })),
      notice,
      el("a", { className: "button button--primary", attrs: { href: landingUrl() } }, t("Przejdź do biblioteki"))
    );
  } else {
    authState = state;
    redrawKeepingInput();
    if (byPhone) renderPhone();
  }
  await consumeActivation();
  await consumeEmailChange();
})();

async function askUntilAnswered(): Promise<AuthState> {
  const recovery = new StreamRecovery();
  for (;;) {
    try {
      const state = await getAuthState();
      if (recovery.unanswered) clearNotice();
      return state;
    } catch (error) {
      say(error instanceof ApiError && error.fromServer ? error.message : t("Serwer nie odpowiada. Próbuję ponownie…"), "info");
      await recovery.pause();
    }
  }
}

/**
 * Draw the form again with what the server said it needs, without taking away
 * what was typed while the answer was on its way — and send it, if it was sent.
 */
function redrawKeepingInput(): void {
  const typed = new Map<string, string>();
  for (const input of Array.from(card.querySelectorAll<HTMLInputElement>("input[id]"))) typed.set(input.id, input.type === "checkbox" ? String(input.checked) : input.value);
  const focused = document.activeElement instanceof HTMLInputElement ? document.activeElement.id : "";
  const kept = notice.className;
  const keptText = notice.textContent ?? "";
  const keptRole = notice.getAttribute("role") ?? "status";
  render("login");
  for (const [id, value] of typed) {
    const input = card.querySelector<HTMLInputElement>(`#${CSS.escape(id)}`);
    if (input?.type === "checkbox") input.checked = value === "true";
    else if (input) input.value = value;
  }
  if (focused) card.querySelector<HTMLInputElement>(`#${CSS.escape(focused)}`)?.focus();
  notice.className = kept;
  notice.textContent = keptText;
  notice.setAttribute("role", keptRole);
  const early = sending === "once ready";
  sending = "at once";
  if (early) card.querySelector("form")?.requestSubmit();
}
