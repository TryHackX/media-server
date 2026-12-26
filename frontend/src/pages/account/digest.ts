import { failureText, getDigest, setDigestFrequency } from "../../shared/api";
import { el } from "../../shared/dom";
import { formatDateTime } from "../../shared/format";
import { t } from "../../shared/i18n";
import type { DigestFrequency, DigestSubscription } from "../../shared/types";

/**
 * "What is new in the library", once a week, or not at all. Off by default and off until somebody says otherwise:
 * mail that starts arriving because a version was installed is mail people learn to filter.
 */
export function digestPanel(): HTMLElement {
  const choice = el("select", { className: "input", attrs: { "aria-label": t("Przegląd nowości") } },
    el("option", { text: t("Nie wysyłaj"), attrs: { value: "off" } }),
    el("option", { text: t("Raz w tygodniu"), attrs: { value: "weekly" } })
  ) as HTMLSelectElement;
  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const facts = el("p", { className: "muted" });

  let saved: DigestFrequency = "off";
  const paint = (digest: DigestSubscription): void => {
    saved = digest.frequency;
    choice.value = saved;
    choice.disabled = !digest.has_email;
    facts.textContent = !digest.has_email
      ? t("Najpierw dodaj adres e-mail do konta, żeby było dokąd wysłać przegląd.")
      : digest.last_sent_at
        ? t("Ostatnia wiadomość: {when}", { when: formatDateTime(digest.last_sent_at) })
        : t("Nie wysłano jeszcze żadnej wiadomości.");
  };

  void getDigest().then(paint).catch((error: unknown) => { status.textContent = failureText(error, t("Nie udało się pobrać ustawień powiadomień.")); });
  choice.addEventListener("change", () => {
    choice.disabled = true;
    status.textContent = t("Zapisywanie…");
    void setDigestFrequency(choice.value as DigestFrequency)
      .then((digest) => {
        paint(digest);
        status.textContent = digest.frequency === "weekly"
          ? t("Przegląd będzie wysyłany raz w tygodniu.")
          : t("Powiadomienia wyłączone.");
      })
      .catch((error: unknown) => {
        choice.value = saved;
        status.textContent = failureText(error, t("Nie udało się zapisać ustawień."));
      })
      .finally(() => { choice.disabled = false; });
  });

  return el(
    "article",
    { className: "panel account-panel" },
    el("div", { className: "account-panel__heading" }, el("h2", { text: t("Przegląd nowości") })),
    el("p", { className: "muted", text: t("Lista tytułów, które pojawiły się w bibliotece — tylko z tych bibliotek, do których masz dostęp. Bez ścieżek i nazw plików.") }),
    el("div", { className: "account-sessions__actions" }, choice, status),
    facts
  );
}
