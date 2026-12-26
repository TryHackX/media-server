import { createGuestLink, failureText } from "./api";
import { createDialog } from "./dialog";
import { el } from "./dom";
import { field } from "./fields";
import { formatDateTime, NO_DOWNLOAD_LIMIT } from "./format";
import { icon } from "./icons";
import { t } from "./i18n";
import { madeLink } from "./made-link";
import type { GuestTarget } from "./types";

/**
 * Handing one folder, playlist, film or track to somebody who has no account. Only its hash is kept, so a link that is not
 * copied here cannot be recovered later, only issued again; the dialog says so rather than letting somebody find
 * out afterwards.
 */
export function openGuestLinkDialog(target: {
  kind: GuestTarget;
  id: number;
  name: string;
}): void {
  const days = el("select", { className: "input", attrs: { "aria-label": t("Ważność linku") } },
    el("option", { text: t("1 dzień"), attrs: { value: "1" } }),
    el("option", { text: t("7 dni"), attrs: { value: "7", selected: true } }),
    el("option", { text: t("30 dni"), attrs: { value: "30" } }),
    el("option", { text: t("90 dni"), attrs: { value: "90" } })
  ) as HTMLSelectElement;
  const downloads = el("select", { className: "input", attrs: { "aria-label": t("Limit pobrań") } },
    el("option", { text: t("Bez pobierania (tylko odsłuch)"), attrs: { value: "0" } }),
    el("option", { text: t("10 pobrań"), attrs: { value: "10", selected: true } }),
    el("option", { text: t("100 pobrań"), attrs: { value: "100" } }),
    el("option", { text: t("Bez limitu"), attrs: { value: NO_DOWNLOAD_LIMIT } })
  ) as HTMLSelectElement;
  // Shown as it is typed: its author has to tell it to somebody.
  const password = el("input", { className: "input", attrs: { type: "text", maxlength: 64, autocomplete: "off", placeholder: t("bez hasła") } });
  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const create = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("share"), t("Utwórz link"));
  const link = madeLink(target.name, (text) => { status.textContent = text; });
  const choices = el("div", { className: "stack" }, field(t("Ważność"), days), field(t("Pobrania"), downloads), field(t("Hasło, jeśli chcesz (podaj je osobno)"), password));
  const dialog = createDialog({ title: t("Link gościnny"), panelClass: "dialog__panel--compact", leave: () => leave() },
    el("div", { className: "dialog__body" },
      el("p", { text: t("Udostępniasz: {name}", { name: target.name }) }),
      el("p", { className: "muted", text: t("Link działa bez konta, sam wygasa i otwiera tylko to. Odtwarzanie nie zużywa limitu pobrań. Administrator widzi Twoje linki i może je wycofać.") }),
      choices,
      link.element,
      el("div", { className: "dialog__actions" }, create, ...link.buttons, status)));
  // The address is shown once, and by then the link works: nothing but the X
  // closes the window before somebody has it.
  let stage: "none" | "being made" | "shown" = "none";
  const leave = (): void => {
    if (stage === "none" || (stage === "shown" && link.taken())) dialog.close();
    else if (stage === "shown") link.remind();
  };

  create.addEventListener("click", () => {
    stage = "being made";
    dialog.cross.disabled = true;
    create.disabled = days.disabled = downloads.disabled = password.disabled = true;
    status.classList.remove("is-error");
    status.textContent = t("Tworzenie…");
    void createGuestLink({
      target_kind: target.kind,
      target_id: target.id,
      days: Number(days.value),
      // Zero downloads is a real answer here ("listening only"), so "no limit"
      // is the largest budget the server accepts rather than a magic zero.
      max_downloads: Number(downloads.value),
      password: password.value.trim()
    })
      .then((made) => {
        stage = "shown";
        choices.classList.add("hidden");
        create.classList.add("hidden");
        link.show(made.url);
        status.textContent = [t("Link ważny do {when}", { when: formatDateTime(made.expires_at) }), password.value.trim() ? t("hasło: {password}", { password: password.value.trim() }) : ""].filter(Boolean).join(" · ");
      })
      .catch((error: unknown) => {
        stage = "none";
        status.classList.add("is-error");
        status.textContent = failureText(error, t("Nie udało się utworzyć linku."));
        create.disabled = days.disabled = downloads.disabled = password.disabled = false;
      })
      .finally(() => { dialog.cross.disabled = false; });
  });
  dialog.open(days);
}
