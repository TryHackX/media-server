import { beginTwoFactor, changePassword, confirmTwoFactor, disableTwoFactor, failureText, getTwoFactor, regenerateRecoveryCodes, requestEmailChange, revokeAllGuestLinks } from "../../shared/api";
import { confirmDialog } from "../../shared/confirm";
import { el } from "../../shared/dom";
import { passwordPair } from "../../shared/fields";
import { t, tn } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import { isAdministrator } from "../../shared/permissions";
import { codeInput, recoveryCodesView, setupView } from "../../shared/two-factor-ui";
import type { SessionResponse, TwoFactorStatus } from "../../shared/types";

/** Self-service password and e-mail change, shown only on the owner's profile. */
export function securityPanel(session: SessionResponse): HTMLElement {
  const currentForPassword = el("input", {
    className: "input", attrs: { type: "password", required: true, autocomplete: "current-password", placeholder: t("Obecne hasło") }
  }) as HTMLInputElement;
  const newPassword = el("input", {
    className: "input", attrs: { type: "password", required: true, minlength: "12", autocomplete: "new-password", placeholder: t("Minimum 12 znaków") }
  }) as HTMLInputElement;
  const newPasswordConfirm = el("input", {
    className: "input", attrs: { type: "password", required: true, minlength: "12", autocomplete: "new-password", placeholder: t("Powtórz nowe hasło") }
  }) as HTMLInputElement;
  const passwordStatus = el("span", { className: "form-status", attrs: { role: "status" } });
  const passwordForm = el(
    "form",
    { className: "account-security__form" },
    el("h3", { text: t("Zmiana hasła") }),
    el("label", { className: "field" }, el("span", { className: "field__label", text: t("Obecne hasło") }), currentForPassword),
    el("label", { className: "field" }, el("span", { className: "field__label", text: t("Nowe hasło") }), newPassword),
    el("label", { className: "field" }, el("span", { className: "field__label", text: t("Powtórz nowe hasło") }), newPasswordConfirm),
    el("div", { className: "account-security__actions" },
      el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Zmień hasło")),
      passwordStatus
    )
  );
  passwordPair(newPassword, newPasswordConfirm);
  passwordForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const submit = passwordForm.querySelector<HTMLButtonElement>('button[type="submit"]');
    if (submit) submit.disabled = true;
    passwordStatus.textContent = t("Zapisywanie…");
    void changePassword(currentForPassword.value, newPassword.value, newPasswordConfirm.value)
      .then(async ({ guest_links: links }) => {
        passwordForm.reset();
        passwordStatus.textContent = t("Hasło zmienione. Pozostałe urządzenia zostały wylogowane.");
        if (links === 0) return;
        const withdraw = await confirmDialog({
          title: t("Wycofać linki dla gości?"),
          message: tn(links, {
            one: "Nadal działa {count} link dla gości utworzony na tym koncie. Jeśli zmieniasz hasło, bo ktoś je poznał, wycofaj go.",
            few: "Nadal działają {count} linki dla gości utworzone na tym koncie. Jeśli zmieniasz hasło, bo ktoś je poznał, wycofaj je.",
            many: "Nadal działa {count} linków dla gości utworzonych na tym koncie. Jeśli zmieniasz hasło, bo ktoś je poznał, wycofaj je."
          }),
          confirmLabel: t("Wycofaj wszystkie"),
          danger: true
        });
        if (!withdraw) return;
        await revokeAllGuestLinks();
        passwordStatus.textContent = t("Hasło zmienione. Pozostałe urządzenia zostały wylogowane, a linki wycofane.");
      })
      .catch((error: unknown) => {
        passwordStatus.textContent = failureText(error, t("Nie udało się zmienić hasła."));
      })
      .finally(() => { if (submit) submit.disabled = false; });
  });

  const newEmail = el("input", {
    className: "input", attrs: { type: "email", required: true, maxlength: "254", autocomplete: "email", placeholder: t("nowy@adres.pl") }
  }) as HTMLInputElement;
  const currentForEmail = el("input", {
    className: "input", attrs: { type: "password", required: true, autocomplete: "current-password", placeholder: t("Obecne hasło") }
  }) as HTMLInputElement;
  const emailStatus = el("span", { className: "form-status", attrs: { role: "status" } });
  const emailForm = el(
    "form",
    { className: "account-security__form" },
    el("h3", { text: t("Zmiana adresu e-mail") }),
    el("p", { className: "muted", text: t("Na nowy adres wyślemy link potwierdzający; adres zmieni się dopiero po jego otwarciu. Zmiana hasła unieważnia wysłany link.") }),
    el("label", { className: "field" }, el("span", { className: "field__label", text: t("Nowy adres e-mail") }), newEmail),
    el("label", { className: "field" }, el("span", { className: "field__label", text: t("Obecne hasło") }), currentForEmail),
    el("div", { className: "account-security__actions" },
      el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("share"), t("Wyślij link potwierdzający")),
      emailStatus
    )
  );
  emailForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!emailForm.reportValidity()) return;
    const submit = emailForm.querySelector<HTMLButtonElement>('button[type="submit"]');
    if (submit) submit.disabled = true;
    emailStatus.textContent = t("Wysyłanie…");
    void requestEmailChange(newEmail.value.trim(), currentForEmail.value)
      .then((result) => {
        emailForm.reset();
        // "Spooled" means this server sends no mail and wrote the message to a folder on its own disk.
        emailStatus.textContent = !result.spooled
          ? t("Sprawdź nową skrzynkę i kliknij link potwierdzający.")
          : isAdministrator(session)
            ? t("Wiadomość zapisana w logs/mail — otwórz link, aby potwierdzić.")
            : t("Ten serwer nie wysyła poczty — poproś administratora o link potwierdzający.");
      })
      .catch((error: unknown) => {
        emailStatus.textContent = failureText(error, t("Nie udało się rozpocząć zmiany adresu."));
      })
      .finally(() => { if (submit) submit.disabled = false; });
  });

  return el(
    "section",
    { className: "panel account-panel account-security" },
    el("div", { className: "section-heading" },
      el("div", {}, el("span", { className: "eyebrow", text: t("Bezpieczeństwo") }), el("h2", { text: t("Hasło i adres e-mail") })),
      el("p", { text: t("Zmiany wymagają potwierdzenia obecnym hasłem.") })
    ),
    el("div", { className: "account-security__grid" }, passwordForm, emailForm)
  );
}

/**
 * Two-factor sign-in for this account (TOTP): on with the password, a QR code
 * and a first code; off, or a fresh set of recovery codes, with the password
 * and a code. The secret is shown only while it is being set up.
 */
export function twoFactorPanel(): HTMLElement {
  const body = el("div", { className: "twofa-panel__body" });
  const status = el("span", { className: "form-status", attrs: { role: "status" } });
  const passwordField = (): HTMLInputElement => el("input", {
    className: "input", attrs: { type: "password", required: true, autocomplete: "current-password", placeholder: t("Obecne hasło") }
  }) as HTMLInputElement;

  const showCodes = (codes: string[]): void => {
    // Codes only exist once 2FA is on (or was already, for a new set).
    pill.className = "status-pill status-pill--success";
    pill.textContent = t("Włączona");
    body.replaceChildren(recoveryCodesView(codes, () => void load(), t("Gotowe")));
  };

  const paintDisabled = (state: TwoFactorStatus): void => {
    const password = passwordField();
    const form = el("form", { className: "account-security__form" },
      el("p", { className: "muted", text: t("Po włączeniu logowanie wymaga też 6-cyfrowego kodu z aplikacji uwierzytelniającej na telefonie.") }),
      state.required ? el("p", { className: "notice notice--info", text: t("Konta administratorów muszą mieć weryfikację dwuetapową. Strona poprosi o nią przy następnym logowaniu.") }) : null,
      el("label", { className: "field" }, el("span", { className: "field__label", text: t("Obecne hasło") }), password),
      el("div", { className: "account-security__actions" },
        el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("lock"), t("Włącz weryfikację dwuetapową")),
        status
      )
    );
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!form.reportValidity()) return;
      status.textContent = t("Sprawdzanie…");
      void beginTwoFactor(password.value)
        .then((setup) => {
          status.textContent = "";
          const code = codeInput(false);
          const confirm = el("form", { className: "account-security__form" },
            setupView(setup.secret, setup.otpauth_uri),
            el("label", { className: "field" }, el("span", { className: "field__label", text: t("Kod z aplikacji") }), code),
            el("div", { className: "account-security__actions" },
              el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Potwierdź i włącz")),
              status
            )
          );
          confirm.addEventListener("submit", (submitEvent) => {
            submitEvent.preventDefault();
            if (!confirm.reportValidity()) return;
            status.textContent = t("Sprawdzanie…");
            void confirmTwoFactor(code.value.trim())
              .then(showCodes)
              .catch((error: unknown) => { status.textContent = failureText(error, t("Nie udało się sprawdzić kodu.")); code.select(); });
          });
          body.replaceChildren(confirm);
          code.focus();
        })
        .catch((error: unknown) => { status.textContent = failureText(error, t("Nie udało się rozpocząć konfiguracji.")); });
    });
    body.replaceChildren(form);
  };

  const paintEnabled = (state: TwoFactorStatus): void => {
    const password = passwordField();
    const code = codeInput(false);
    code.removeAttribute("pattern");
    code.setAttribute("maxlength", "16");
    code.setAttribute("placeholder", t("Kod z aplikacji lub kod odzyskiwania"));
    const regenerate = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("refresh"), t("Nowe kody odzyskiwania"));
    const disable = el("button", { className: "button button--danger", attrs: { type: "button" } }, icon("close"), t("Wyłącz"));
    const form = el("form", { className: "account-security__form" },
      el("p", { text: tn(state.recovery_left, {
        one: "Został {count} niewykorzystany kod odzyskiwania.",
        few: "Zostały {count} niewykorzystane kody odzyskiwania.",
        many: "Zostało {count} niewykorzystanych kodów odzyskiwania."
      }) }),
      el("label", { className: "field" }, el("span", { className: "field__label", text: t("Obecne hasło") }), password),
      el("label", { className: "field" }, el("span", { className: "field__label", text: t("Kod") }), code),
      el("div", { className: "account-security__actions" }, regenerate, disable, status)
    );
    const run = (action: () => Promise<void>): void => {
      if (!form.reportValidity()) return;
      status.textContent = t("Sprawdzanie…");
      // A code works once: a second press would be told that it is wrong, whatever came of the first.
      regenerate.disabled = disable.disabled = true;
      void action()
        .catch((error: unknown) => { status.textContent = failureText(error, t("Nie udało się zmienić weryfikacji dwuetapowej.")); })
        .finally(() => { regenerate.disabled = disable.disabled = false; });
    };
    regenerate.addEventListener("click", () => run(async () => showCodes(await regenerateRecoveryCodes(password.value, code.value.trim()))));
    disable.addEventListener("click", () => run(async () => {
      await disableTwoFactor(password.value, code.value.trim());
      await load();
    }));
    form.addEventListener("submit", (event) => event.preventDefault());
    body.replaceChildren(form);
  };

  const pill = el("span", { className: "status-pill" });
  const load = async (): Promise<void> => {
    status.textContent = "";
    try {
      const state = await getTwoFactor();
      pill.className = "status-pill" + (state.enabled ? " status-pill--success" : "");
      pill.textContent = state.enabled ? t("Włączona") : t("Wyłączona");
      if (state.enabled) paintEnabled(state);
      else paintDisabled(state);
    } catch (error) {
      body.replaceChildren(el("p", { className: "muted", text: failureText(error, t("Nie udało się wczytać ustawień weryfikacji dwuetapowej.")) }));
    }
  };
  void load();
  return el("section", { className: "panel account-panel" },
    el("div", { className: "section-heading" },
      el("div", {}, el("span", { className: "eyebrow", text: t("Bezpieczeństwo") }), el("h2", { text: t("Weryfikacja dwuetapowa") })),
      pill
    ),
    body
  );
}
