import { failureText, getActiveSessions, revokeSession } from "../../shared/api";
import { deviceName } from "../../shared/device-label";
import { el } from "../../shared/dom";
import { formatDateTime } from "../../shared/format";
import { t, tn } from "../../shared/i18n";
import { showToast } from "../../shared/toast";
import type { SessionResponse } from "../../shared/types";

/**
 * Where this account is signed in, and how to sign it out elsewhere. The current session has no button: ending it
 * is what "Wyloguj" in the menu is for.
 */
export function sessionsPanel(session: SessionResponse): HTMLElement {
  const list = el("div", { className: "account-sessions" });
  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const others = el("button", { className: "button button--secondary", attrs: { type: "button" } },
    t("Wyloguj wszystkie oprócz tej"));

  const load = async (): Promise<void> => {
    status.textContent = t("Pobieranie…");
    try {
      // Named explicitly: an administrator asking for "sessions" gets every
      // account's, and this page is about one account — the one reading it.
      const sessions = await getActiveSessions(session.user.id);
      list.replaceChildren(...sessions.map((session) => {
        const close = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Wyloguj"));
        close.addEventListener("click", () => {
          close.disabled = true;
          void revokeSession({ fingerprint: session.fingerprint })
            .then(load)
            .catch((error: unknown) => { status.textContent = failureText(error, t("Nie udało się zamknąć sesji.")); close.disabled = false; });
        });
        return el(
          "div",
          { className: "account-sessions__row" },
          el("div", { className: "account-sessions__copy" },
            el("strong", { text: deviceName(session.device_label) }),
            el("span", { text: t("Zalogowano {when}", { when: formatDateTime(session.created_at) }) }),
            el("small", { text: t("Ostatnia aktywność {when}", { when: formatDateTime(session.last_seen_at) }) })),
          session.is_current
            ? el("span", { className: "status-pill status-pill--success", text: t("ta przeglądarka") })
            : close
        );
      }));
      status.textContent = tn(sessions.length, { one: "{count} otwarta sesja", few: "{count} otwarte sesje", many: "{count} otwartych sesji" });
      others.disabled = false;
    } catch (error) {
      status.textContent = failureText(error, t("Nie udało się pobrać sesji."));
    }
  };

  others.addEventListener("click", () => {
    others.disabled = true;
    void revokeSession({ others: true })
      .then((closed) => {
        showToast(tn(closed, { one: "Wylogowano {count} przeglądarkę.", few: "Wylogowano {count} przeglądarki.", many: "Wylogowano {count} przeglądarek." }), "success");
        return load();
      })
      .catch((error: unknown) => { status.textContent = failureText(error, t("Nie udało się zamknąć sesji.")); others.disabled = false; });
  });
  void load();

  return el(
    "section",
    { className: "panel account-panel" },
    el("div", { className: "section-heading" },
      el("div", {}, el("span", { className: "eyebrow", text: t("Bezpieczeństwo") }), el("h2", { text: t("Aktywne sesje") })),
      el("p", { text: t("Przeglądarki, w których to konto jest zalogowane. Wylogowana prosi o hasło przy następnym kliknięciu.") })
    ),
    list,
    el("div", { className: "account-sessions__actions" }, others, status)
  );
}
