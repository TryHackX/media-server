import { activateUser, createUser, deleteUser, failureText, makePasswordLink, previewUserDeletion, resendUserActivation, resetUserTwoFactor, updateUser } from "../../shared/api";
import { appUrl } from "../../shared/config";
import { confirmDialog } from "../../shared/confirm";
import { el } from "../../shared/dom";
import { checkbox, field, fieldChanges, passwordPair, toggle } from "../../shared/fields";
import { t } from "../../shared/i18n";
import { icon, type IconName } from "../../shared/icons";
import { showMadeLink } from "../../shared/made-link";
import { showToast } from "../../shared/toast";
import type { AdminData, AdminUser, PermissionGroup, UserRole } from "../../shared/types";
import { outcomeLine, rowList, sectionHeading, sectionPanel, type Panel, type Row, type Section } from "./parts";

/** Waiting for its activation link; an account that was switched off waits for nothing. */
export function isPending(user: AdminUser): boolean {
  return user.email_verified_at === null && Boolean(user.email) && !user.disabled_at;
}

export function roleLabel(role: UserRole): string {
  return role === "super_admin" ? t("Superadministrator") : role === "admin" ? t("Administrator") : t("Użytkownik");
}

function roleSelect(value: UserRole, enabled: boolean): HTMLSelectElement {
  return el("select", { className: "input", attrs: { disabled: !enabled, "aria-label": t("Rola użytkownika") } },
    ...(["user", "admin", "super_admin"] as const).map((role) => el("option", { text: roleLabel(role), attrs: { value: role, selected: role === value } })));
}

/** The groups as they are now, with the same one chosen; when it is gone, or nothing was chosen, the ordinary one. */
function offerGroups(select: HTMLSelectElement, groups: PermissionGroup[], chosen = Number(select.value)): void {
  const usual = groups.find((group) => group.slug === "user") ?? groups[0];
  const selected = groups.find((group) => group.id === chosen) ?? usual;
  select.replaceChildren(...groups.map((group) =>
    // "selected" in the markup is what a form goes back to when it is cleared.
    el("option", { text: group.name, attrs: { value: String(group.id), selected: group === usual } })));
  if (selected) select.value = String(selected.id);
}

function passwordInput(placeholder: string, required: boolean): HTMLInputElement {
  return el("input", { className: "input", attrs: { type: "password", minlength: 12, required, placeholder, autocomplete: "new-password" } });
}

/** The link on the screen, for whoever it is to be handed to. */
const handOver = (title: string, username: string, link: string): void => showMadeLink(title,
  t("Pod tym adresem {username} ustawi sobie hasło. Link działa 7 dni i tylko raz.", { username }), link);

interface Account {
  user: AdminUser;
  groups: PermissionGroup[];
}

function accountCard(account: Account, panel: Panel): Row<Account> {
  let { user, groups } = account;
  const self = user.id === panel.session.user.id;
  // The server's rules: administrators answer to a super administrator only, and one's own account is changed on its own page.
  const mayPromote = panel.session.user.role === "super_admin";
  const mayChange = user.role === "user" || mayPromote;
  const head = el("header", { className: "admin-user__identity" });
  const body = el("div", { className: "admin-user__controls" });
  const actions = el("div", { className: "admin-user__actions" });
  const outcome = outcomeLine("admin-user__message");
  const save = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("check"), t("Zapisz"));
  const element = el("article", { className: "admin-user" }, head, body, el("footer", { className: "admin-user__footer" }, actions, outcome.element, mayChange ? save : null));
  let role = roleSelect(user.role, false);
  let group = el("select");
  let active = checkbox(true);
  let password = passwordInput("", false);
  let again = password;
  let changes = fieldChanges(body);

  const pill = (text: string, tone: "success" | "warning" | "muted", title = ""): HTMLElement =>
    el("span", { className: `status-pill status-pill--${tone}`, text, attrs: { title: title || null } });
  const drawHead = (): void => {
    const on = Boolean(Number(user.is_active));
    element.classList.toggle("admin-user--pending", isPending(user));
    head.replaceChildren(
      el("span", { className: "user-chip__avatar", text: user.username.slice(0, 1).toUpperCase() }),
      el("div", {}, el("strong", { text: user.username }), el("small", { text: user.email ?? `ID ${user.id}` })),
      el("div", { className: "admin-user__pills" },
        ...(groups.find((entry) => entry.id === user.permission_group_id)?.slug === "guest" ? [pill(t("Gość"), "muted")] : []),
        ...(user.two_factor === true ? [pill("2FA", "success", t("Weryfikacja dwuetapowa włączona"))] : []),
        isPending(user) ? pill(t("Oczekuje na aktywację"), "warning") : on ? pill(t("Aktywne"), "success") : pill(t("Wyłączone"), "muted"))
    );
  };
  const drawFields = (): void => {
    role = roleSelect(user.role, mayPromote && !self);
    group = el("select", { className: "input", attrs: { disabled: !mayChange } });
    offerGroups(group, groups, user.permission_group_id ?? undefined);
    active = checkbox(Boolean(Number(user.is_active)));
    active.disabled = self || !mayChange;
    password = passwordInput(t("Pozostaw puste bez zmiany"), false);
    again = passwordInput(t("Powtórz nowe hasło"), false);
    passwordPair(password, again);
    body.replaceChildren(
      field(t("Rola"), role),
      field(t("Grupa uprawnień"), group),
      ...(self
        ? [el("p", { className: "muted" }, t("Własne hasło zmienisz na stronie") + " ", el("a", { text: t("Moje konto"), attrs: { href: appUrl("account/#security") } }))]
        : mayChange
          ? [field(t("Nowe hasło"), password), field(t("Powtórz nowe hasło"), again)]
          : [el("p", { className: "muted", text: t("Konto administratora zmienia tylko superadministrator.") })]),
      toggle(active, t("Konto aktywne"))
    );
    changes = fieldChanges(body);
  };

  /** One thing done to the account: what is happening, then how it ended. The list is read again after it. */
  const act = async (button: HTMLButtonElement, doing: string, failed: string, work: () => Promise<string>, readAgain = true): Promise<void> => {
    button.disabled = true;
    outcome.say(doing);
    try {
      const done = await work();
      outcome.say(done, "success");
      if (readAgain) await panel.refresh();
    } catch (error) {
      outcome.say(failureText(error, failed), "error");
    } finally {
      button.disabled = false;
    }
  };
  const button = (glyph: IconName, label: string, kind: string, run: (pressed: HTMLButtonElement) => void): HTMLButtonElement => {
    const made = el("button", { className: `button button--${kind}`, attrs: { type: "button" } }, icon(glyph), label);
    made.addEventListener("click", () => run(made));
    return made;
  };
  const remove = async (pressed: HTMLButtonElement): Promise<void> => {
    pressed.disabled = true;
    try {
      const footprint = await previewUserDeletion(user.id);
      const agreed = await confirmDialog({
        title: t("Usunąć konto {username}?", { username: user.username }),
        message: t(
          "Znikną konto i wszystko, co do niego należy: oceny ({ratings}), ulubione ({favorites}), playlisty ({collections}) z ich głosami i linkami, głosy na cudze playlisty ({votes}), historia odtwarzania ({history}), linki gościnne ({links}), kolejki i sesje ({sessions}). Średnie ocen przeliczą się od razu; ogólne liczniki odtworzeń zostają. Tego nie da się cofnąć.",
          {
            ratings: footprint.ratings, favorites: footprint.favorites, collections: footprint.collections, votes: footprint.collection_votes,
            history: footprint.history, links: footprint.guest_links, sessions: footprint.sessions
          }
        ),
        confirmLabel: t("Usuń konto"),
        danger: true,
        typeToConfirm: { label: t("Wpisz nazwę konta, aby potwierdzić"), expected: user.username }
      });
      if (!agreed) return;
      outcome.say(t("Usuwanie…"));
      await deleteUser(user.id, user.username);
      showToast(t("Konto {username} usunięte.", { username: user.username }), "success");
      await panel.refresh();
    } catch (error) {
      outcome.say(failureText(error, t("Nie udało się usunąć konta.")), "error");
    } finally {
      pressed.disabled = false;
    }
  };
  const resetTwoFactor = async (pressed: HTMLButtonElement): Promise<void> => {
    if (!await confirmDialog({
      title: t("Wyłączyć weryfikację dwuetapową?"),
      message: t("Wyłączyć weryfikację dwuetapową konta {username}? Zaloguje się samym hasłem, dopóki nie włączy jej ponownie.", { username: user.username }),
      confirmLabel: t("Zresetuj 2FA"),
      danger: true
    })) return;
    await act(pressed, t("Zapisywanie…"), t("Nie udało się wyłączyć weryfikacji dwuetapowej."), async () => {
      await resetUserTwoFactor(user.id);
      return t("Weryfikacja dwuetapowa wyłączona");
    });
  };
  const drawActions = (): void => {
    const held = actions.contains(document.activeElement);
    actions.replaceChildren(...availableActions());
    if (held) save.focus({ preventScroll: true });
  };
  const availableActions = (): HTMLButtonElement[] => [
    ...(isPending(user) ? [
      button("check", t("Aktywuj konto"), "primary", (pressed) => void act(pressed, t("Aktywowanie…"), t("Nie udało się aktywować konta."), async () => {
        await activateUser(user.id);
        return t("Konto aktywowane");
      })),
      button("share", t("Wyślij link ponownie"), "secondary", (pressed) => void act(pressed, t("Wysyłanie…"), t("Nie udało się wysłać wiadomości."), async () =>
        (await resendUserActivation(user.id)).spooled ? t("Wiadomość zapisana w logs/mail") : t("Wiadomość wysłana"), false)),
      // The "active" box of a waiting account is empty already, so it cannot say "stop this registration".
      button("close", t("Zablokuj konto"), "secondary", (pressed) => void act(pressed, t("Zapisywanie…"), t("Nie udało się zablokować konta."), async () => {
        await updateUser({ user_id: user.id, role: user.role, permission_group_id: user.permission_group_id ?? Number(group.value), disabled: true });
        return t("Konto zablokowane");
      }))
    ] : []),
    ...(user.two_factor === true && mayChange ? [button("lock", t("Zresetuj 2FA"), "secondary", (pressed) => void resetTwoFactor(pressed))] : []),
    ...(!self && mayChange && !user.disabled_at ? [button("link", t("Link do nowego hasła"), "secondary", (pressed) => void act(pressed, t("Tworzenie…"), t("Nie udało się utworzyć linku."), async () => {
      handOver(t("Nowe hasło dla {username}", { username: user.username }), user.username, await makePasswordLink(user.id));
      return "";
    }, false))] : []),
    ...(!self && mayChange ? [button("trash", t("Usuń konto"), "danger", (pressed) => void remove(pressed))] : [])
  ];

  save.addEventListener("click", () => {
    if (!password.reportValidity() || !again.reportValidity()) return;
    void act(save, t("Zapisywanie…"), t("Nie udało się zapisać konta."), async () => {
      await updateUser({
        user_id: user.id,
        role: role.value as UserRole,
        is_active: active.checked,
        permission_group_id: Number(group.value),
        ...(password.value ? { password: password.value, password_confirm: again.value } : {})
      });
      password.value = "";
      again.value = "";
      changes.keep();
      return t("Zapisano");
    });
  });

  const update = (next: Account): void => {
    ({ user, groups } = next);
    drawHead();
    drawActions();
    if (changes.changed()) offerGroups(group, groups);
    else drawFields();
  };
  update(account);
  return { element, update, unsaved: () => changes.changed() };
}

function newAccountForm(panel: Panel): { element: HTMLFormElement; offer(groups: PermissionGroup[]): void; unsaved(): boolean } {
  const username = el("input", { className: "input", attrs: { type: "text", minlength: 3, maxlength: 191, required: true, placeholder: t("Nazwa konta"), autocomplete: "off" } });
  const password = passwordInput(t("Minimum 12 znaków"), true);
  const again = passwordInput(t("Powtórz hasło"), true);
  passwordPair(password, again);
  const role = roleSelect("user", panel.session.user.role === "super_admin");
  const group = el("select", { className: "input" });
  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("user"), t("Utwórz konto"));
  const invite = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("link"), t("Zaproś linkiem"));
  const outcome = outcomeLine();
  const element = el("form", { className: "admin-create" },
    field(t("Nazwa użytkownika"), username), field(t("Hasło"), password), field(t("Powtórz hasło"), again),
    field(t("Rola"), role), field(t("Grupa uprawnień"), group),
    el("div", { className: "admin-create__actions" }, submit, invite, outcome.element));
  const create = (secret: { password: string; password_confirm: string } | { invite: true }): void => {
    submit.disabled = invite.disabled = true;
    outcome.say(t("Tworzenie konta…"));
    const name = username.value;
    void createUser({ username: name, role: role.value as UserRole, permission_group_id: Number(group.value), ...secret }).then((link) => {
      element.reset();
      outcome.say(t("Konto {username} utworzone.", { username: name }), "success");
      if (link !== undefined) handOver(t("Zaproszenie dla {username}", { username: name }), name, link);
      return panel.refresh();
    }, (error: unknown) => outcome.say(failureText(error, t("Nie udało się utworzyć konta.")), "error"))
      .finally(() => { submit.disabled = invite.disabled = false; });
  };
  element.addEventListener("submit", (event) => {
    event.preventDefault();
    create({ password: password.value, password_confirm: again.value });
  });
  invite.addEventListener("click", () => { if (username.reportValidity()) create({ invite: true }); });
  return { element, offer: (groups) => offerGroups(group, groups), unsaved: () => username.value !== "" || password.value !== "" };
}

export function accountsSection(panel: Panel, data: AdminData): Section {
  const form = newAccountForm(panel);
  const host = el("div", { className: "admin-users" });
  const list = rowList<Account>(host, ({ user }) => user.id, (account) => accountCard(account, panel));
  const update = ({ users, groups }: AdminData): void => {
    form.offer(groups);
    // Accounts waiting for a decision come first.
    const ordered = [...users].sort((a, b) => Number(isPending(b)) - Number(isPending(a)) || a.username.localeCompare(b.username, "pl"));
    list.show(ordered.map((user) => ({ user, groups })));
  };
  update(data);
  return {
    element: el("div", { className: "stack" },
      sectionPanel(sectionHeading(t("Dostęp"), t("Nowe konto"), t("Podaj hasło albo zaproś linkiem, pod którym ta osoba ustawi własne. Konto działa od razu.")), form.element),
      sectionPanel(sectionHeading(t("Uprawnienia"), t("Użytkownicy"), t("Co konto może robić, decyduje jego grupa. Konto dla gościa to konto w grupie „Goście”.")), host)),
    update,
    unsaved: () => form.unsaved() || list.unsaved()
  };
}
