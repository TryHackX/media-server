import { closeHouseLink, failureText, getActiveSessions, getActivity, getDigest, getHouseLinks, revokeSession, sendDigestNow } from "../../shared/api";
import { isPast } from "../../shared/datetime";
import { deviceName } from "../../shared/device-label";
import { el } from "../../shared/dom";
import { choice, field } from "../../shared/fields";
import { downloadsText, formatCount, formatDateTime } from "../../shared/format";
import { t, tn } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import type { AdminData } from "../../shared/types";
import { roleLabel } from "./accounts";
import { describeDetails, describeTarget, eventNames, type Known } from "./activity-names";
import { outcomeLine, sectionHeading, sectionPanel, table, type Section } from "./parts";

const card = (heading: HTMLElement, ...children: Array<HTMLElement | null>): HTMLElement => el("article", { className: "panel admin-card" }, heading, ...children);

/** Who is signed in now, and the way to close a session; it ends with that session's next request. */
function sessionsCard(): { element: HTMLElement; load(): Promise<void> } {
  const rows = el("tbody");
  const outcome = outcomeLine();
  const load = async (): Promise<void> => {
    try {
      const sessions = await getActiveSessions();
      rows.replaceChildren(...sessions.map((session) => {
        const close = el("button", { className: "button button--danger", attrs: { type: "button" } }, t("Wyloguj"));
        close.addEventListener("click", () => {
          close.disabled = true;
          revokeSession({ fingerprint: session.fingerprint }).then(load, (error: unknown) => {
            outcome.say(failureText(error, t("Nie udało się zamknąć sesji.")), "error");
            close.disabled = false;
          });
        });
        return el("tr", {},
          el("td", { text: session.username }),
          el("td", { text: deviceName(session.device_label) }),
          el("td", { text: formatDateTime(session.created_at, "seconds") }),
          el("td", { text: formatDateTime(session.last_seen_at, "seconds") }),
          el("td", {}, session.is_current ? el("span", { className: "status-pill status-pill--success", text: t("ta przeglądarka") }) : close));
      }));
      outcome.say(tn(sessions.length, { one: "{count} otwarta sesja", few: "{count} otwarte sesje", many: "{count} otwartych sesji" }));
    } catch (error) {
      outcome.say(failureText(error, t("Nie udało się pobrać sesji.")), "error");
    }
  };
  return {
    element: card(
      sectionHeading(t("Sesje"), t("Kto jest zalogowany teraz"), t("Wylogowanie zadziała, gdy tamta przeglądarka następny raz odezwie się do serwera."), "h3"),
      outcome.element,
      table([t("Konto"), t("Urządzenie"), t("Zalogowano"), t("Ostatnia aktywność"), t("Akcja")], rows)),
    load
  };
}

/** What people without an account can open, whoever let them, and the way to close it. */
function linksCard(): { element: HTMLElement; load(): Promise<void> } {
  const which = choice([["open", t("Czynne")], ["all", t("Wszystkie")]], "open", t("Które linki"));
  const rows = el("tbody");
  const outcome = outcomeLine();
  const more = el("button", { className: "button button--secondary hidden", attrs: { type: "button" } }, t("Pokaż starsze"));
  let page = 1;
  let asked = 0;
  const load = async (wanted = 1): Promise<void> => {
    const request = ++asked;
    more.disabled = true;
    try {
      const { links, total } = await getHouseLinks(which.value === "open", wanted);
      if (request !== asked) return;
      page = wanted;
      if (page === 1) rows.replaceChildren();
      for (const link of links) {
        const over = link.revoked_at ? t("wycofany") : isPast(link.expires_at) ? t("wygasł") : null;
        const close = el("button", { className: "button button--danger", attrs: { type: "button" } }, t("Wycofaj"));
        close.addEventListener("click", () => {
          close.disabled = true;
          closeHouseLink(link.id).then(() => load(), (error: unknown) => {
            outcome.say(failureText(error, t("Nie udało się wycofać linku.")), "error");
            close.disabled = false;
          });
        });
        rows.append(el("tr", {},
          el("td", { text: link.username }),
          el("td", { text: link.label + (link.has_password ? ` (${t("z hasłem")})` : "") }),
          el("td", { text: formatDateTime(link.expires_at) }),
          el("td", { text: downloadsText(link.downloads_used, link.max_downloads) }),
          el("td", { text: link.last_used_at ? formatDateTime(link.last_used_at) : "—" }),
          el("td", {}, over ? el("span", { className: "status-pill", text: over }) : close)));
      }
      if (rows.childElementCount === 0) rows.append(el("tr", {}, el("td", { attrs: { colspan: 6 }, text: t("Nikt niczego nie udostępnia.") })));
      outcome.say(tn(total, { one: "{count} link", few: "{count} linki", many: "{count} linków" }));
      more.classList.toggle("hidden", rows.childElementCount >= total);
    } catch (error) {
      if (request === asked) outcome.say(failureText(error, t("Nie udało się pobrać linków.")), "error");
    } finally {
      if (request === asked) more.disabled = false;
    }
  };
  which.addEventListener("change", () => void load());
  more.addEventListener("click", () => void load(page + 1));
  return {
    element: card(
      sectionHeading(t("Goście"), t("Co otwierają osoby bez konta"), t("Linki, które rozdali domownicy. Wycofany przestaje działać od razu."), "h3"),
      el("div", { className: "admin-activity__filters" }, field(t("Linki"), which), outcome.element),
      table([t("Od kogo"), t("Co"), t("Ważny do"), t("Pobrania"), t("Ostatnio użyty"), t("Akcja")], rows), more),
    load: () => load()
  };
}

/** How many accounts asked for the weekly digest, when it last went out, and "send now". */
function digestCard(): { element: HTMLElement; load(): Promise<void> } {
  const outcome = outcomeLine();
  const facts = el("p", { className: "muted" });
  const send = el("button", { className: "button button--secondary", attrs: { type: "button", disabled: true } }, icon("share"), t("Wyślij teraz"));
  const load = async (): Promise<void> => {
    try {
      const { server } = await getDigest();
      if (!server) return;
      facts.textContent = [
        t("Zapisanych kont: {count}", { count: formatCount(server.subscribers) }),
        server.last_sent_at ? t("ostatnio wysłany {when}", { when: formatDateTime(server.last_sent_at) }) : t("jeszcze nie był wysyłany"),
        server.spooled ? t("wiadomości trafiają do folderu logs/mail na serwerze") : t("wysyłka pocztą")
      ].join(" · ");
      send.disabled = server.subscribers === 0;
    } catch (error) {
      facts.textContent = failureText(error, t("Nie udało się pobrać ustawień powiadomień."));
    }
  };
  send.addEventListener("click", () => {
    send.disabled = true;
    outcome.say(t("Wysyłanie…"));
    sendDigestNow().then((result) => {
      const lost = result.failed_recipients ?? [];
      outcome.say([
        t("Wysłano: {sent}, bez nowości: {empty}", { sent: formatCount(result.sent), empty: formatCount(result.empty) }),
        // Named: a mailbox that refuses mail is something the operator can go and fix.
        lost.length > 0 ? t("nie dotarło do: {names}", { names: lost.join(", ") }) : ""
      ].filter(Boolean).join(" · "), lost.length > 0 ? "error" : "success");
    }, (error: unknown) => outcome.say(failureText(error, t("Nie udało się wysłać przeglądu.")), "error")).finally(() => void load());
  });
  return {
    element: card(
      sectionHeading(t("Powiadomienia"), t("Cotygodniowy przegląd nowości"), t("Wychodzi sam, raz w tygodniu, tylko do kont, które go włączyły w „Moim koncie”. Każdy widzi w nim tylko te biblioteki, do których ma dostęp."), "h3"),
      el("div", { className: "admin-activity__filters" }, send, outcome.element),
      facts),
    load
  };
}

function lastSignIns(): { element: HTMLElement; show(data: AdminData): void } {
  const host = el("div");
  return {
    element: card(sectionHeading(t("Konta"), t("Ostatnie logowania"), "", "h3"), host),
    show({ users }) {
      const seen = users.filter((user) => Boolean(user.last_login_at))
        .sort((left, right) => String(right.last_login_at).localeCompare(String(left.last_login_at))).slice(0, 8);
      host.replaceChildren(seen.length === 0
        ? el("p", { className: "muted", text: t("Nikt się jeszcze nie logował.") })
        : table([t("Konto"), t("Rola"), t("Ostatnie logowanie")], el("tbody", {}, ...seen.map((user) => el("tr", {},
            el("td", { text: user.username }), el("td", { text: roleLabel(user.role) }), el("td", { text: formatDateTime(String(user.last_login_at), "seconds") }))))));
    }
  };
}

/** The audit trail, a page at a time, filtered by event and account. */
function trailCard(): { element: HTMLElement; load(): Promise<void>; know(data: AdminData): void } {
  const event = el("select", { className: "input" }, el("option", { text: t("Wszystkie zdarzenia"), attrs: { value: "" } }));
  const actor = el("select", { className: "input" }, el("option", { text: t("Wszystkie konta"), attrs: { value: "" } }));
  const outcome = outcomeLine();
  const rows = el("tbody");
  const more = el("button", { className: "button button--secondary hidden", attrs: { type: "button" } }, t("Pokaż starsze"));
  const retention = el("p", { className: "muted" });
  let known: Known = { users: [], groups: [] };
  let page = 1;
  let asked = 0;

  /** The list's first entry stays; the rest is made again with the same one chosen. */
  const offer = (select: HTMLSelectElement, options: Array<[string, string]>): void => {
    const chosen = select.value;
    select.replaceChildren(select.options[0]!, ...options.map(([value, text]) => el("option", { text, attrs: { value } })));
    select.value = options.some(([value]) => value === chosen) ? chosen : "";
  };
  const load = async (wanted = 1): Promise<void> => {
    const request = ++asked;
    more.disabled = true;
    try {
      const result = await getActivity({ event: event.value, actor: actor.value ? Number(actor.value) : null, page: wanted, limit: 25 });
      if (request !== asked) return;
      page = wanted;
      const names = eventNames();
      if (page === 1) {
        rows.replaceChildren();
        // Only what the log holds, so nobody is offered an event that never happened.
        offer(event, result.actions.map(({ value, count }) => [value, `${names[value] ?? value} (${formatCount(count)})`]));
        retention.textContent = tn(Math.round(result.retention_days / 30), { one: "Wpisy starsze niż miesiąc są usuwane automatycznie.", few: "Wpisy starsze niż {count} miesiące są usuwane automatycznie.", many: "Wpisy starsze niż {count} miesięcy są usuwane automatycznie." });
      }
      for (const entry of result.entries) {
        const details = describeDetails(entry, known);
        rows.append(el("tr", {},
          el("td", { text: formatDateTime(entry.created_at, "seconds") }),
          el("td", { text: entry.actor_name ?? t("konto usunięte") }),
          el("td", { text: names[entry.action] ?? entry.action }),
          el("td", { text: describeTarget(entry, known) }),
          el("td", { className: "admin-activity__details", text: details, attrs: { title: details || null } })));
      }
      if (rows.childElementCount === 0) rows.append(el("tr", {}, el("td", { attrs: { colspan: 5 }, text: t("Brak zdarzeń dla tych filtrów.") })));
      outcome.say(tn(result.total, { one: "{count} zdarzenie w dzienniku", few: "{count} zdarzenia w dzienniku", many: "{count} zdarzeń w dzienniku" }));
      more.classList.toggle("hidden", !result.has_more);
    } catch (error) {
      if (request === asked) outcome.say(failureText(error, t("Nie udało się pobrać dziennika.")), "error");
    } finally {
      if (request === asked) more.disabled = false;
    }
  };
  for (const control of [event, actor]) control.addEventListener("change", () => void load());
  more.addEventListener("click", () => void load(page + 1));
  return {
    element: card(
      sectionHeading(t("Dziennik"), t("Kto, co i kiedy"), t("Zmiany kont, grup, ustawień, playlist, ocen i tagów oraz linki dla gości."), "h3"),
      el("div", { className: "admin-activity__filters" }, field(t("Zdarzenie"), event), field(t("Konto"), actor), outcome.element),
      table([t("Kiedy"), t("Kto"), t("Zdarzenie"), t("Cel"), t("Szczegóły")], rows),
      more, retention),
    load,
    know(data) {
      known = data;
      offer(actor, [...data.users].sort((left, right) => left.username.localeCompare(right.username, "pl")).map((user) => [String(user.id), user.username]));
    }
  };
}

export function activitySection(data: AdminData): Section {
  const sessions = sessionsCard();
  const links = linksCard();
  const digest = digestCard();
  const signIns = lastSignIns();
  const trail = trailCard();
  const update = (fresh: AdminData): void => {
    signIns.show(fresh);
    trail.know(fresh);
  };
  update(data);
  return {
    element: sectionPanel(
      sectionHeading(t("Aktywność"), t("Dziennik i logowania"), t("Kto jest tu teraz, kto był ostatnio i co się zmieniło.")),
      el("div", { className: "admin-activity" }, sessions.element, digest.element, signIns.element),
      links.element,
      trail.element),
    update,
    // What happened on the other tabs is in the log already.
    opened: () => { for (const part of [sessions, links, digest, trail]) void part.load(); }
  };
}
