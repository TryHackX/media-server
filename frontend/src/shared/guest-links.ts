import { createGuestLink, failureText } from "./api";
import { copyText } from "./clipboard";
import { createDialog } from "./dialog";
import { el } from "./dom";
import { field } from "./fields";
import { formatDateTime, NO_DOWNLOAD_LIMIT } from "./format";
import { icon } from "./icons";
import { t } from "./i18n";

/**
 * Handing one folder or one playlist to somebody who has no account. Only its hash is kept, so a link that is not
 * copied here cannot be recovered later, only issued again; the dialog says so rather than letting somebody find
 * out afterwards.
 */
export function openGuestLinkDialog(target: {
  kind: "directory" | "collection";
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
  const address = el("input", { className: "input", attrs: { type: "text", readonly: true, "aria-label": t("Adres linku") } }) as HTMLInputElement;
  const result = el("div", { className: "stack hidden" },
    el("p", { className: "muted", text: t("Skopiuj adres teraz — nie da się go później odczytać, można tylko wydać nowy.") }),
    address
  );
  const status = el("p", { className: "form-status", attrs: { role: "status" } });
  const create = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("share"), t("Utwórz link"));
  const copy = el("button", { className: "button button--secondary hidden", attrs: { type: "button" } }, icon("share"), t("Kopiuj link"));
  const dialog = createDialog({ title: t("Link gościnny"), panelClass: "dialog__panel--compact", leave: () => leave() },
    el("div", { className: "dialog__body" },
      el("p", { text: t("Udostępniasz: {name}", { name: target.name }) }),
      el("p", { className: "muted", text: t("Link działa bez konta, wygasa sam i pokazuje wyłącznie to jedno miejsce. Odtwarzanie nie zużywa limitu pobrań.") }),
      field(t("Ważność"), days),
      field(t("Pobrania"), downloads),
      result,
      el("div", { className: "dialog__actions" }, create, copy, status)));
  // The address is shown once, and by then the link works: nothing but the X
  // closes the window before somebody has it.
  let link: "none" | "being made" | "shown" | "copied" = "none";
  const leave = (): void => {
    if (link === "none" || link === "copied") dialog.close();
    if (link !== "shown") return;
    address.focus();
    address.select();
    status.textContent = t("Adres nie jest jeszcze skopiowany, a drugi raz się nie pokaże.");
  };
  address.addEventListener("copy", () => { link = "copied"; });

  create.addEventListener("click", () => {
    link = "being made";
    dialog.cross.disabled = true;
    create.disabled = days.disabled = downloads.disabled = true;
    status.classList.remove("is-error");
    status.textContent = t("Tworzenie…");
    void createGuestLink({
      target_kind: target.kind,
      target_id: target.id,
      days: Number(days.value),
      // Zero downloads is a real answer here ("listening only"), so "no limit"
      // is the largest budget the server accepts rather than a magic zero.
      max_downloads: Number(downloads.value)
    })
      .then((made) => {
        link = "shown";
        address.value = made.url;
        result.classList.remove("hidden");
        copy.classList.remove("hidden");
        create.classList.add("hidden");
        status.textContent = t("Link ważny do {when}", { when: formatDateTime(made.expires_at) });
        address.focus();
        address.select();
      })
      .catch((error: unknown) => {
        link = "none";
        status.classList.add("is-error");
        status.textContent = failureText(error, t("Nie udało się utworzyć linku."));
        create.disabled = days.disabled = downloads.disabled = false;
      })
      .finally(() => { dialog.cross.disabled = false; });
  });
  copy.addEventListener("click", () => {
    void copyText(address.value)
      .then(() => {
        link = "copied";
        status.textContent = t("Link skopiowany");
      })
      // The clipboard can be refused (no permission, a page not in front). The
      // address is right there: select it, and say what to do instead.
      .catch(() => {
        address.focus();
        address.select();
        status.textContent = t("Nie udało się skopiować — adres jest zaznaczony, skopiuj go ręcznie.");
      });
  });

  dialog.open(days);
}
