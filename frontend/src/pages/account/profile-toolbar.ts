import { failureText, isAborted, searchProfiles, setProfileVisibility } from "../../shared/api";
import { copyText } from "../../shared/clipboard";
import { appUrl } from "../../shared/config";
import { createDialog } from "../../shared/dialog";
import { el } from "../../shared/dom";
import { t } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import type { AccountData } from "../../shared/types";

export function profileToolbar(account: AccountData, ownUsername: string, canBrowse: boolean, canShare: boolean): HTMLElement {
  const currentUsername = account.profile.username;
  const profileUrl = new URL(appUrl(`account/${encodeURIComponent(currentUsername)}/`), window.location.origin);
  const link = el("input", { className: "input account-profile__link", attrs: { type: "text", readonly: true, "aria-label": t("Link profilu") } });
  link.value = profileUrl.href;
  const copy = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("share"), t("Kopiuj link"));
  copy.disabled = account.profile.is_own && !account.profile.is_public;
  copy.addEventListener("click", () => {
    void copyText(profileUrl.href)
      .then(() => { status.textContent = t("Link skopiowany"); })
      // The clipboard can be refused; the address is in the field beside the button.
      .catch(() => {
        link.focus();
        link.select();
        status.textContent = t("Nie udało się skopiować — adres jest zaznaczony, skopiuj go ręcznie.");
      });
  });
  const publicToggle = el("input", { attrs: { type: "checkbox" } });
  publicToggle.checked = account.profile.is_public;
  const status = el("p", { className: "form-status" });
  const describeVisibility = (): void => {
    status.textContent = account.profile.is_public
      ? t("Profil publiczny. Osoby z uprawnieniem przeglądania profili zobaczą, co odtwarzasz i ile razy, Twoje oceny, ulubione i udostępnione playlisty.")
      : t("Profil prywatny. Widzisz go Ty i administratorzy serwera.");
  };
  describeVisibility();
  const save = el("button", { className: "button button--primary", attrs: { type: "button" } }, icon("check"), t("Zapisz widoczność"));
  save.addEventListener("click", () => {
    save.disabled = true;
    status.textContent = t("Zapisywanie…");
    void setProfileVisibility(publicToggle.checked)
      .then((saved) => {
        account.profile.is_public = saved.is_public;
        publicToggle.checked = saved.is_public;
        copy.disabled = account.profile.is_own && !saved.is_public;
        describeVisibility();
      })
      .catch((error: unknown) => { status.textContent = failureText(error, t("Nie udało się zapisać widoczności profilu.")); })
      .finally(() => { save.disabled = false; });
  });
  const dialog = createDialog({ title: t("Udostępnij profil"), panelClass: "dialog__panel--profile-share" },
    el("div", { className: "account-profile__share-dialog" },
      account.profile.is_own
        ? el("label", { className: "account-profile__visibility" }, publicToggle, el("span", { text: t("Profil publiczny") }))
        : null,
      status,
      el("div", { className: "account-profile__link-row" }, link, copy),
      account.profile.is_own ? el("div", { className: "account-profile__share-actions" }, save) : null));
  const share = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("share"), t("Udostępnij profil"));
  share.addEventListener("click", () => dialog.open());
  const own = el("a", { className: "button button--secondary", attrs: { href: appUrl(`account/${encodeURIComponent(ownUsername)}/`) } }, t("Własny profil"));
  // A combobox: the field keeps the focus and the keyboard walks the list from it.
  const search = el("input", {
    className: "input",
    attrs: {
      type: "search", placeholder: t("Znajdź użytkownika…"), autocomplete: "off",
      role: "combobox", "aria-label": t("Znajdź użytkownika"), "aria-autocomplete": "list",
      "aria-expanded": "false", "aria-controls": "profile-suggestions"
    }
  });
  const suggestions = el("div", {
    className: "account-profile__suggestions",
    attrs: { id: "profile-suggestions", role: "listbox", "aria-label": t("Znalezieni użytkownicy") }
  });
  let timer = 0;
  let lookup: AbortController | null = null;
  let activeOption = -1;
  const optionLinks = (): HTMLAnchorElement[] => Array.from(suggestions.querySelectorAll<HTMLAnchorElement>("a"));
  const markOption = (index: number): void => {
    const links = optionLinks();
    activeOption = links.length === 0 ? -1 : (index + links.length) % links.length;
    links.forEach((option, position) => {
      const selected = position === activeOption;
      option.classList.toggle("is-active", selected);
      option.setAttribute("aria-selected", String(selected));
      if (selected) option.scrollIntoView({ block: "nearest" });
    });
    const current = links[activeOption];
    if (current) search.setAttribute("aria-activedescendant", current.id);
    else search.removeAttribute("aria-activedescendant");
  };
  const closeSuggestions = (): void => {
    window.clearTimeout(timer);
    lookup?.abort();
    lookup = null;
    suggestions.replaceChildren();
    activeOption = -1;
    search.setAttribute("aria-expanded", "false");
    search.removeAttribute("aria-activedescendant");
  };
  search.addEventListener("input", () => {
    closeSuggestions();
    const query = search.value.trim();
    if (query.length < 2) return;
    timer = window.setTimeout(() => {
      // The answer to an earlier, shorter query is not waited for.
      const request = new AbortController();
      lookup = request;
      void searchProfiles(query, request.signal).then((profiles) => {
        if (lookup !== request) return;
        suggestions.replaceChildren(...profiles.map((profile, index) => el(
          "a",
          {
            attrs: {
              href: appUrl(`account/${encodeURIComponent(profile.username)}/`),
              id: `profile-option-${index}`, role: "option", tabindex: "-1", "aria-selected": "false"
            }
          },
          icon("user"),
          el("span", { text: profile.username }),
          profile.is_public ? null : el("small", { text: t("Prywatny") })
        )));
        activeOption = -1;
        search.setAttribute("aria-expanded", String(profiles.length > 0));
      }).catch((error: unknown) => {
        if (!isAborted(error) && lookup === request) closeSuggestions();
      });
    }, 220);
  });
  search.addEventListener("keydown", (event) => {
    const open = suggestions.childElementCount > 0;
    if (event.key === "ArrowDown" && open) {
      event.preventDefault();
      markOption(activeOption + 1);
    } else if (event.key === "ArrowUp" && open) {
      event.preventDefault();
      markOption(activeOption < 0 ? -1 : activeOption - 1);
    } else if (event.key === "Enter" && open && activeOption >= 0) {
      event.preventDefault();
      optionLinks()[activeOption]?.click();
    } else if (event.key === "Escape" && open) {
      // The list closes; the page's own Escape (the menu, a dialog) is not what was meant.
      event.preventDefault();
      event.stopPropagation();
      closeSuggestions();
    }
  });
  // Leaving the field closes the list — after a moment, so a press on one of
  // its links still lands on the link.
  search.addEventListener("blur", () => window.setTimeout(() => {
    if (document.activeElement !== search && !suggestions.contains(document.activeElement)) closeSuggestions();
  }, 180));
  return el(
    "section",
    { className: "panel account-profile" },
    el("div", { className: "account-profile__identity" },
      el("span", { className: "account-profile__avatar", attrs: { "aria-hidden": "true" }, text: Array.from(currentUsername)[0] ?? "?" }),
      el("div", {}, el("span", { className: "eyebrow", text: t("Profil użytkownika") }), el("h2", { text: currentUsername }))
    ),
    canShare ? share : null,
    canBrowse ? el("div", { className: "account-profile__browser" }, account.profile.is_own ? null : own, el("div", { className: "account-profile__search" }, search, suggestions)) : null
  );
}
