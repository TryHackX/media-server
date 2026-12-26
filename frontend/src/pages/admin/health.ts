import { askForBackup, failureText, getServerHealth, saveAdminSettings } from "../../shared/api";
import { el } from "../../shared/dom";
import { checkbox, toggle } from "../../shared/fields";
import { t } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import type { AdminData, BackupState, HealthRow } from "../../shared/types";
import { outcomeLine, savedAtOnce, sectionHeading, told } from "./parts";

const MARKS: Record<HealthRow["state"], [string, () => string]> = {
  ok: ["success", () => t("w porządku")], warn: ["warning", () => t("uwaga")], bad: ["danger", () => t("nie działa")], unknown: ["muted", () => t("nie wiadomo")]
};

/** "Make a copy". It goes on by itself; the button only starts it and says how it ended. */
function backupLine(made: () => void): HTMLElement {
  const outcome = outcomeLine();
  const make = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("download"), t("Zrób kopię teraz"));
  const line = el("div", { className: "admin-card__actions" }, make, outcome.element);
  const say = (now: BackupState): void => {
    make.disabled = now.state === "running" || !now.ready;
    if (!now.ready) outcome.say(t("Kopie z panelu ruszą, gdy w pliku ustawień serwera będzie sekcja [backup]. Opisuje ją docs/BACKUP.md."));
    else if (now.state === "running") {
      outcome.say(t("Kopia się robi. Może to potrwać kilka minut, a stronę można zamknąć."));
      window.setTimeout(() => { if (line.isConnected) request("status"); }, 2000);
    } else if (now.state === "failed") {
      outcome.say("", "error");
      outcome.element.append(...(now.reason ? told(now.reason) : [t("Kopia się nie udała")]));
    }
  };
  const request = (operation: "start" | "status"): void => {
    askForBackup(operation).then((now) => {
      say(now);
      if (now.state === "done" && started) {
        started = false;
        outcome.say(t("Kopia gotowa."), "success");
        made();
      }
    }, (error: unknown) => outcome.say(failureText(error, t("Nie udało się zrobić kopii.")), "error"));
  };
  let started = false;
  make.addEventListener("click", () => {
    started = true;
    request("start");
  });
  request("status");
  return line;
}

/** Everything that can stop on the server without anybody noticing, asked about when the panel is opened. */
export function healthPanel({ settings, sends_mail: sendsMail }: AdminData): HTMLElement {
  const outcome = outcomeLine();
  const rows = el("ul", { className: "admin-health" });
  const sum = el("p", { className: "muted", attrs: { role: "status" }, text: t("Sprawdzanie…") });
  const look = (): void => void getServerHealth().then((found) => {
    const wrong = found.filter(({ state }) => state === "bad" || state === "warn").length;
    sum.textContent = wrong > 0 ? t("Coś wymaga uwagi. Pod spodem jest napisane, co zrobić.")
      : found.some(({ state }) => state === "unknown") ? t("To, co udało się sprawdzić, działa. O reszcie nic nie wiadomo.") : t("Wszystko działa.");
    rows.replaceChildren(...found.map(({ state, name, says, detail }) => el("li", { className: "admin-health__row" },
      el("span", { className: `status-pill status-pill--${MARKS[state][0]}`, text: MARKS[state][1]() }),
      el("div", {}, el("strong", { text: name }), el("p", { text: says }), detail ? el("small", { className: "muted", text: detail }) : null))));
  }, (error: unknown) => { sum.textContent = failureText(error, t("Nie udało się sprawdzić stanu serwera.")); });
  look();
  const letters = checkbox(settings.health_letters !== false);
  letters.disabled = sendsMail === false;
  savedAtOnce(letters, outcome, async (on) => {
    await saveAdminSettings({ health_letters: on });
    return on ? t("Zapisano. Administratorzy dostaną list.") : t("Zapisano. Serwer nie będzie o tym pisać.");
  });
  return el("section", { className: "panel admin-section" },
    sectionHeading(t("Serwer"), t("Stan serwera"), t("Sprawdzany przy każdym otwarciu panelu.")),
    sum, rows, backupLine(look),
    toggle(letters, t("Napisz do administratorów, gdy coś nie działa dłużej niż dobę")),
    ...(sendsMail === false ? [el("p", { className: "muted", text: t("Ten serwer nie ma ustawionej poczty, więc listu nie wyśle.") })] : []),
    outcome.element);
}
