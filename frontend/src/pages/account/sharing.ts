import { failureText, getGuestLinks, revokeGuestLink } from "../../shared/api";
import { isPast } from "../../shared/datetime";
import { el } from "../../shared/dom";
import { downloadsText, formatCount, formatDateTime } from "../../shared/format";
import { t } from "../../shared/i18n";
import type { GuestLinkRow } from "../../shared/types";

/** Every link this account has handed out, and the way to withdraw one. */
export function guestLinksPanel(): HTMLElement {
  const list = el("div", { className: "account-sessions" });
  const status = el("p", { className: "form-status", attrs: { role: "status" } });

  const describe = (link: GuestLinkRow): string => {
    if (link.revoked_at) return t("wycofany {when}", { when: formatDateTime(link.revoked_at) });
    if (isPast(link.expires_at)) return t("wygasł");
    return t("ważny do {when}", { when: formatDateTime(link.expires_at) });
  };

  const load = async (): Promise<void> => {
    status.textContent = t("Pobieranie…");
    try {
      const { links, total, limit } = await getGuestLinks();
      list.replaceChildren(...links.map((link) => {
        const revoke = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Wycofaj"));
        revoke.addEventListener("click", () => {
          revoke.disabled = true;
          void revokeGuestLink(link.id).then(load).catch((error: unknown) => {
            status.textContent = failureText(error, t("Nie udało się wycofać linku."));
            revoke.disabled = false;
          });
        });
        const active = !link.revoked_at && !isPast(link.expires_at);
        return el("div", { className: "account-sessions__row" },
          el("div", { className: "account-sessions__copy" },
            el("strong", { text: link.label || (link.target_kind === "collection" ? t("Playlista") : t("Folder")) }),
            el("span", { text: describe(link) }),
            el("small", {
              text: (link.has_password ? t("z hasłem") + " · " : "") + downloadsText(link.downloads_used, link.max_downloads) + (link.last_used_at ? " · " + t("użyty {when}", { when: formatDateTime(link.last_used_at) }) : "")
            })),
          active ? revoke : el("span", { className: "status-pill", text: t("nieaktywny") }));
      }));
      // Of the closed ones the bridge lists only the newest; say so rather than pass them off as all.
      status.textContent = links.length === 0
        ? t("Nie masz żadnych linków gościnnych.")
        : total > links.length
          ? t("Linków: {count}. Widać wszystkie czynne i ostatnie {limit} nieczynnych.", { count: formatCount(total), limit: formatCount(limit) })
          : t("Linków: {count}", { count: formatCount(links.length) });
    } catch (error) {
      status.textContent = failureText(error, t("Nie udało się pobrać linków."));
    }
  };
  void load();

  return el(
    "section",
    { className: "panel account-panel" },
    el("div", { className: "section-heading" },
      el("div", {}, el("span", { className: "eyebrow", text: t("Udostępnianie") }), el("h2", { text: t("Linki gościnne") })),
      el("p", { text: t("Tworzysz je w menu folderu, playlisty, filmu albo utworu. Działają bez konta, otwierają tylko to jedno i same wygasają.") })
    ),
    list,
    el("div", { className: "account-sessions__actions" }, status)
  );
}
