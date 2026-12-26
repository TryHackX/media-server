import { ApiError } from "./api";
import { el } from "./dom";
import { icon } from "./icons";
import { loadLanguage, t } from "./i18n";

/** The language this browser was last used in. Only a hint: the session decides. */
const LANGUAGE_HINT = "media-language";

export function hintedLanguage(): string | null {
  try { return localStorage.getItem(LANGUAGE_HINT); } catch { return null; }
}

export function rememberLanguage(language: string): void {
  try { localStorage.setItem(LANGUAGE_HINT, language); } catch { /* pamięć przeglądarki może być niedostępna */ }
}

/**
 * In place of a page that cannot be drawn: what happened, and a way to try
 * again — which also happens by itself once the network is back.
 */
export async function showUnreachable(host: HTMLElement, error: unknown, again: () => void): Promise<void> {
  // Without a session there is no account to say which language.
  document.documentElement.lang = await loadLanguage(hintedLanguage());
  const answered = error instanceof ApiError;
  const reason = answered && error.fromServer ? t(error.message) : "";
  const retry = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("refresh"), t("Spróbuj ponownie"));
  retry.addEventListener("click", again);
  const view = el(
    "div",
    { className: "unreachable", attrs: { role: "alert" } },
    el("span", { className: "unreachable__icon" }, icon("server")),
    el("h1", { text: reason ? t("Chwilowa przerwa") : answered ? t("Serwer nie odpowiada") : t("Brak połączenia z serwerem") }),
    el("p", {
      className: "muted",
      text: reason || (answered
        ? t("Biblioteka chwilowo nie działa. Spróbuj ponownie za moment.")
        : t("Biblioteka jest dostępna tylko wtedy, gdy serwer domowy jest w zasięgu."))
    }),
    retry
  );
  host.replaceChildren(view);
  const whileShown = (): void => { if (view.isConnected) again(); };
  window.addEventListener("online", whileShown, { once: true });
  if (reason) window.setTimeout(whileShown, 30_000);
}
