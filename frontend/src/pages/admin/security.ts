import { failureText, saveAdminSettings } from "../../shared/api";
import { CaptchaKeys, isKeyedProvider, type CaptchaKeyFields } from "../../shared/captcha-keys";
import { confirmDialog } from "../../shared/confirm";
import { el } from "../../shared/dom";
import { checkbox, choice, field, fieldChanges, numberInput, numberValue, setShown, toggle } from "../../shared/fields";
import { t } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import type { AdminData, KeyedCaptchaProvider } from "../../shared/types";
import { abuseSettings, limitedList } from "./abuse";
import { outcomeLine, sectionHeading, sectionPanel, type Panel, type Section } from "./parts";

/** Sign-up, the question for robots, download limits, links for guests. The form sends only its own fields. */
export function securitySection(panel: Panel, data: AdminData): Section {
  const { settings } = data;
  const registration = checkbox(settings.registration_enabled);
  const activation = checkbox(settings.registration_requires_activation);
  const keepWaiting = numberInput(settings.unconfirmed_account_days ?? 14, 0, 365);
  const waiting = field(t("Po ilu dniach usunąć konto z niepotwierdzonym adresem (0 = nigdy)"), keepWaiting);
  const byHand = el("p", { className: "admin-settings__note", text: t("Ten serwer nie wysyła poczty, więc każde nowe konto musisz uruchomić w zakładce Użytkownicy.") });
  const explainActivation = (): void => {
    setShown(waiting, activation.checked);
    setShown(byHand, activation.checked && registration.checked && data.sends_mail === false);
  };
  for (const control of [registration, activation]) control.addEventListener("change", explainActivation);
  explainActivation();

  const provider = choice([
    ["none", t("Wyłączona")], ["recaptcha", "Google reCAPTCHA v2"], ["recaptcha_v3", t("Google reCAPTCHA v3 (niewidoczna)")],
    ["hcaptcha", "hCaptcha"], ["turnstile", "Cloudflare Turnstile"], ["pow", t("Wbudowane zadanie dla przeglądarki")]
  ], settings.captcha_provider);
  const keys = new CaptchaKeys(settings.captcha_site_keys ?? {});
  const secretsSet: Partial<Record<KeyedCaptchaProvider, boolean>> = { ...settings.captcha_secrets_configured };
  const siteKey = el("input", { className: "input", attrs: { type: "text", maxlength: 191, placeholder: t("Klucz publiczny (site key)") } });
  const secret = el("input", { className: "input", attrs: { type: "password", maxlength: 191, autocomplete: "new-password" } });
  const minScore = numberInput(settings.captcha_v3_min_score ?? 0.5, 0, 1, 0.05);
  const difficulty = numberInput(settings.captcha_pow_max_number ?? 200000, 1000, 10000000, 1000);
  const loginMode = choice([
    ["always", t("Zawsze")], ["after", t("Po kilku nieudanych próbach")], ["never", t("Nigdy")]
  ], settings.captcha_login_mode ?? (settings.captcha_protect_login ? "always" : "after"));
  const loginAfter = numberInput(settings.captcha_login_after ?? 3, 1, 50);
  const protectRegister = checkbox(settings.captcha_protect_registration);
  const downloadLimit = numberInput(settings.download_rate_limit, 0, 10000);
  const downloadWindow = numberInput(settings.download_rate_window_minutes, 1, 10080);
  const speedOne = numberInput(settings.download_speed_one ?? 0, 0, 100000);
  const speedAll = numberInput(settings.download_speed_all ?? 0, 0, 100000);
  const guestLinks = checkbox(settings.guest_links_enabled === true);
  const requireTwoFactor = checkbox(settings.twofa_require_admins === true);
  const alerts = checkbox(settings.account_alerts !== false);
  const idleDays = numberInput(settings.session_idle_days ?? 14, 1, 90);
  const abuse = abuseSettings(settings);
  const limited = limitedList();

  const keyFields = el("div", { className: "admin-settings__grid" }, field(t("Klucz publiczny"), siteKey), field(t("Klucz prywatny"), secret));
  const scoreField = field(t("Minimalny wynik reCAPTCHA v3 (0–1)"), minScore);
  const hint = el("p", { className: "muted" });
  const typedKeys = (): CaptchaKeyFields => ({ site: siteKey.value, secret: secret.value });
  /** What the choices above add up to, in a sentence. */
  const explain = (): void => {
    loginAfter.disabled = loginMode.value !== "after";
    const chosen = provider.value;
    if (chosen === "none") {
      hint.textContent = t("Nikt nie dostaje pytania na stronie logowania. Gdy ktoś przekroczy limity, jego przeglądarka i tak rozwiąże wbudowane zadanie.");
      return;
    }
    if (isKeyedProvider(chosen) && !(siteKey.value.trim() !== "" && (secretsSet[chosen] === true || secret.value !== ""))) {
      hint.textContent = t("Wpisz oba klucze. Bez nich ochrona nie działa, żeby nikomu nie zablokować logowania.");
      return;
    }
    const places = [
      loginMode.value === "always" ? t("przy każdym logowaniu") : loginMode.value === "after" ? t("przy logowaniu po kilku błędach") : "",
      protectRegister.checked ? t("przy zakładaniu konta") : ""
    ].filter(Boolean).join(", ");
    hint.textContent = places === ""
      ? t("Pytanie nie pojawia się nigdzie: logowanie ustawiono na „Nigdy”, a rejestracja nie jest chroniona.")
      : t("Pytanie pojawia się: {places}.", { places });
  };
  const showKeys = (): void => {
    const chosen = provider.value;
    const shown = keys.choose(chosen, typedKeys());
    siteKey.value = shown.site;
    secret.value = shown.secret;
    setShown(keyFields, isKeyedProvider(chosen));
    setShown(scoreField, chosen === "recaptcha_v3");
    secret.placeholder = isKeyedProvider(chosen) && secretsSet[chosen] ? t("Zapisany — wpisz, aby zmienić") : t("Klucz prywatny (secret)");
    explain();
  };
  provider.addEventListener("change", showKeys);
  for (const control of [siteKey, secret]) control.addEventListener("input", explain);
  for (const control of [loginMode, protectRegister]) control.addEventListener("change", explain);
  showKeys();

  // Where each card stands is up to the stylesheet (the security tab in styles/admin-panel.css).
  const group = (area: string, title: string, text: string, ...children: HTMLElement[]): HTMLElement =>
    el("section", { className: `admin-settings__group admin-settings__group--${area}` }, sectionHeading("", title, text, "h3"), ...children);
  const grid = (...children: HTMLElement[]): HTMLElement => el("div", { className: "admin-settings__grid" }, ...children);
  const outcome = outcomeLine();
  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Zapisz"));
  const form = el("form", { className: "admin-settings admin-settings--security" },
    group("bots", t("Ochrona przed robotami"), t("Klucz prywatny jest zapisywany, ale nigdy nie jest odsyłany do przeglądarki."),
      grid(field(t("Kto sprawdza"), provider), scoreField, el("div", { className: "admin-settings__explained" },
        field(t("Trudność wbudowanego zadania (więcej = dłużej)"), difficulty),
        el("p", { className: "admin-settings__note", text: t("200 000 to najwyżej pół sekundy na komputerze i kilka sekund na starszym telefonie.") }))),
      keyFields,
      grid(field(t("Pytanie przy logowaniu"), loginMode), field(t("Po ilu nieudanych próbach"), loginAfter), toggle(protectRegister, t("Chroń rejestrację"))),
      hint),
    group("twofa", t("Logowanie"), t("Weryfikację dwuetapową każde konto może włączyć w „Moje konto”. Gdy jest wymagana od administratorów, administrator bez niej ustawi ją przy następnym logowaniu."),
      grid(field(t("Po ilu dniach bez używania wylogować"), idleDays), toggle(requireTwoFactor, t("Weryfikacja dwuetapowa administratorów")),
        el("div", { className: "admin-settings__explained" }, toggle(alerts, t("List po ważnej zmianie na koncie")),
          el("p", { className: "admin-settings__note", text: t("Po zmianie hasła, adresu, weryfikacji dwuetapowej albo praw administratora. Bez ustawionej poczty nic nie wychodzi.") })))),
    group("registration", t("Rejestracja"), "", grid(
      toggle(registration, t("Rejestracja otwarta")),
      toggle(activation, t("Wymagaj potwierdzenia adresu e-mail")), waiting), byHand),
    group("limits", t("Limity pobierania"), t("Ile plików i archiwów zwykłe konto może pobrać w podanym czasie. Grupa może mieć jeszcze własny limit. Administratorów limity nie obejmują."), grid(
      field(t("Pobrań w oknie (0 = bez limitu)"), downloadLimit),
      field(t("Okno czasu (minuty)"), downloadWindow)),
      grid(field(t("Prędkość jednego pobrania (Mb/s, 0 = bez limitu)"), speedOne), field(t("Prędkość wszystkich pobrań razem (Mb/s, 0 = bez limitu)"), speedAll)),
      el("p", { className: "admin-settings__note", text: t("Ustaw prędkość, gdy film oglądany spoza domu zacina się, kiedy ktoś inny pobiera: wpisz mniej, niż wynosi prędkość wysyłania Twojego łącza. Gdy ktoś ogląda albo słucha, pobrania zwalniają jeszcze o połowę. W sieci domowej limitu nie ma.") })),
    group("sharing", t("Udostępnianie na zewnątrz"), t("Link gościnny otwiera osobie bez konta jeden folder, playlistę, film albo utwór. Po wyłączeniu przestają działać także linki już wydane."),
      grid(toggle(guestLinks, t("Zezwól na linki gościnne")))),
    abuse.element,
    el("div", { className: "admin-settings__actions" }, submit, outcome.element));
  const changes = fieldChanges(form);

  const save = async (): Promise<void> => {
    const { patch: keyPatch, removed } = keys.changes(typedKeys());
    if (removed.length > 0 && !await confirmDialog({
      title: t("Usunąć klucz publiczny?"),
      message: t("Bez klucza ochrona formularzy przez tego dostawcę przestanie działać. Klucz trzeba będzie wpisać od nowa."),
      confirmLabel: t("Usuń klucz"),
      danger: true
    })) return;
    outcome.say(t("Zapisywanie…"));
    try {
      const saved = await saveAdminSettings({
        registration_enabled: registration.checked,
        registration_requires_activation: activation.checked,
        unconfirmed_account_days: numberValue(keepWaiting, 14),
        captcha_provider: provider.value as typeof settings.captcha_provider,
        captcha_login_mode: loginMode.value as NonNullable<typeof settings.captcha_login_mode>,
        captcha_login_after: numberValue(loginAfter, 3),
        captcha_v3_min_score: numberValue(minScore, 0.5),
        captcha_pow_max_number: numberValue(difficulty, 200000),
        captcha_protect_registration: protectRegister.checked,
        download_rate_limit: numberValue(downloadLimit, 0),
        download_rate_window_minutes: numberValue(downloadWindow, 60),
        download_speed_one: numberValue(speedOne, 0),
        download_speed_all: numberValue(speedAll, 0),
        guest_links_enabled: guestLinks.checked,
        twofa_require_admins: requireTwoFactor.checked,
        account_alerts: alerts.checked,
        session_idle_days: numberValue(idleDays, 14),
        ...abuse.read(),
        ...keyPatch
      });
      Object.assign(secretsSet, saved.captcha_secrets_configured);
      keys.saved(saved.captcha_site_keys ?? {});
      showKeys();
      abuse.show(saved);
      changes.keep();
      panel.settingsSaved(saved);
      outcome.say(t("Ustawienia zapisane."), "success");
    } catch (error) {
      outcome.say(failureText(error, t("Nie udało się zapisać ustawień.")), "error");
    }
  };
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit.disabled = true;
    void save().finally(() => { submit.disabled = false; });
  });

  const update = ({ stepup }: AdminData): void => limited.show(stepup ?? []);
  update(data);
  return {
    element: sectionPanel(
      sectionHeading(t("Rejestracja"), t("Konta i ochrona"), t("Kto może założyć konto, jak odróżnić człowieka od robota i ile wolno pobrać.")),
      el("div", { className: "admin-security" }, form, limited.element)),
    update,
    unsaved: () => changes.changed()
  };
}
