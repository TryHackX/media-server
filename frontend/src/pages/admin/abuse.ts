import { failureText, releaseStepUp } from "../../shared/api";
import { el } from "../../shared/dom";
import { checkbox, field, numberInput, numberValue, toggle } from "../../shared/fields";
import { formatCount } from "../../shared/format";
import { t } from "../../shared/i18n";
import type { AdminSettings, StepUpContext, StepUpSubject } from "../../shared/types";
import { outcomeLine, sectionHeading, table } from "./parts";

/** What is counted, each on its own. */
function contextLabels(): Array<[StepUpContext, string]> {
  return [
    ["request", t("Każde żądanie do serwera")],
    ["download", t("Pobrania (pliki i archiwa)")],
    ["compat", t("Strumienie trybu zgodnego")],
    ["guest_link", t("Nowe linki gościnne")],
    ["device_code", t("Kody do logowania telefonem")],
    ["register", t("Rejestracje")],
    ["resend", t("Ponowne wysłanie linku aktywacyjnego")]
  ];
}

/** The limits of StepUpGuard.php: from when on somebody has to show they are a person, and from when on everybody waits. */
export function abuseSettings(settings: AdminSettings): { element: HTMLElement; read(): Record<string, unknown>; show(saved: AdminSettings): void } {
  const enabled = checkbox(true);
  const staffExempt = checkbox(true);
  const passMinutes = numberInput(30, 1, 1440);
  const blockAfter = numberInput(5, 1, 100);
  const blockMinutes = numberInput(60, 1, 10080);
  const columns = [t("Pytanie od"), t("Pauza od"), t("Okno (s)")];
  const rows = contextLabels().map(([context, label]) => {
    const soft = numberInput(1, 1, 100000);
    const hard = numberInput(1, 1, 100000);
    const window = numberInput(60, 10, 604800);
    [soft, hard, window].forEach((input, index) => input.setAttribute("aria-label", `${label}: ${columns[index]}`));
    const compare = (): void => hard.setCustomValidity(
      Number(hard.value) < Number(soft.value) ? t("Pauza nie może zaczynać się wcześniej niż pytanie.") : "");
    soft.addEventListener("input", compare);
    hard.addEventListener("input", compare);
    return { context, label, soft, hard, window };
  });
  const show = (saved: AdminSettings): void => {
    enabled.checked = saved.stepup_enabled !== false;
    staffExempt.checked = saved.stepup_staff_exempt !== false;
    passMinutes.value = String(saved.stepup_pass_minutes ?? 30);
    blockAfter.value = String(saved.stepup_block_after ?? 5);
    blockMinutes.value = String(saved.stepup_block_minutes ?? 60);
    for (const row of rows) {
      const limits = saved.stepup_thresholds?.[row.context] ?? { soft: 1, hard: 1, window: 60 };
      row.soft.value = String(limits.soft);
      row.hard.value = String(limits.hard);
      row.window.value = String(limits.window);
    }
  };
  show(settings);
  const limits = table([t("Co liczymy"), ...columns], el("tbody", {}, ...rows.map((row) => el("tr", {},
    el("th", { text: row.label, attrs: { scope: "row" } }),
    // On a phone every row is a block with the column names over the fields (styles/admin-panel.css).
    ...[row.soft, row.hard, row.window].map((input, index) => el("td", { dataset: { label: columns[index] } }, input))))));
  limits.firstElementChild!.classList.add("stepup-thresholds");
  return {
    element: el("section", { className: "admin-settings__group admin-settings__group--ladder stepup-settings" },
      sectionHeading("", t("Ochrona przed nadużyciami"), t("Kto robi czegoś za dużo, najpierw dostaje pytanie, czy jest człowiekiem (przeglądarka rozwiązuje zadanie sama). Kto robi jeszcze więcej, czeka, aż minie okno czasu, a gdy mimo to próbuje dalej, zostaje na jakiś czas zablokowany. Liczy się konto, adres i urządzenie."), "h3"),
      el("div", { className: "admin-settings__grid" },
        toggle(enabled, t("Włącz ochronę przed nadużyciami")),
        toggle(staffExempt, t("Nie dotyczy administratorów")),
        field(t("Odpowiedź na pytanie ważna (minuty)"), passMinutes),
        field(t("Blokada po tylu próbach w czasie pauzy"), blockAfter),
        field(t("Długość blokady (minuty)"), blockMinutes)),
      limits),
    show,
    read: () => ({
      stepup_enabled: enabled.checked,
      stepup_staff_exempt: staffExempt.checked,
      stepup_pass_minutes: numberValue(passMinutes, 30),
      stepup_block_after: numberValue(blockAfter, 5),
      stepup_block_minutes: numberValue(blockMinutes, 60),
      ...Object.fromEntries(rows.flatMap((row) => [
        [`stepup_${row.context}_soft`, numberValue(row.soft, 1)],
        [`stepup_${row.context}_hard`, numberValue(row.hard, 1)],
        [`stepup_${row.context}_window`, numberValue(row.window, 60)]
      ]))
    })
  };
}

function duration(seconds: number): string {
  if (seconds >= 3600) return t("{hours} g {minutes} min", { hours: Math.floor(seconds / 3600), minutes: Math.floor((seconds % 3600) / 60) });
  if (seconds >= 60) return t("{minutes} min", { minutes: Math.ceil(seconds / 60) });
  return t("{seconds} s", { seconds });
}

/** Who was asked, paused or blocked in the last day, with the way to let them go. */
export function limitedList(): { element: HTMLElement; show(subjects: StepUpSubject[]): void } {
  const host = el("div");
  const outcome = outcomeLine();
  const contexts = new Map<string, string>([...contextLabels(), ["login", t("Logowanie")]]);
  const who = (row: StepUpSubject): string => {
    if (row.kind === "u") return row.username ?? `ID ${row.subject.slice(2)}`;
    const digest = row.subject.slice(2, 12);
    const name = row.kind === "c" ? t("adres {digest}…", { digest }) : t("urządzenie {digest}…", { digest });
    return row.username ? `${name} (${row.username})` : name;
  };
  const state = (row: StepUpSubject): HTMLElement => {
    const time = duration(row.seconds_left);
    const [tone, text] = row.state === "blocked" ? ["danger", t("zablokowany jeszcze {time}", { time })]
      : row.state === "paused" ? ["warning", t("pauza jeszcze {time}", { time })]
        : ["muted", row.state === "challenged" ? t("dostał pytanie") : t("już wolny")];
    return el("span", { className: `status-pill status-pill--${tone}`, text });
  };
  const show = (subjects: StepUpSubject[]): void => host.replaceChildren(subjects.length === 0
    ? el("p", { className: "muted", text: t("Nikt nie przekroczył progów w ostatniej dobie.") })
    : table([t("Kto"), t("Co"), t("Stan"), t("Liczba"), t("Ostatnio"), ""], el("tbody", {}, ...subjects.map((row) => {
        const release = el("button", { className: "button button--secondary", attrs: { type: "button" } }, t("Odblokuj"));
        release.addEventListener("click", () => {
          release.disabled = true;
          outcome.say(t("Zapisywanie…"));
          releaseStepUp(row.subject).then((left) => {
            outcome.say(t("Odblokowano."), "success");
            show(left);
          }, (error: unknown) => {
            outcome.say(failureText(error, t("Nie udało się odblokować.")), "error");
            release.disabled = false;
          });
        });
        return el("tr", {},
          el("td", { text: who(row) }), el("td", { text: contexts.get(row.context) ?? row.context }), el("td", {}, state(row)),
          el("td", { text: formatCount(row.hits) }), el("td", { text: t("{time} temu", { time: duration(row.seconds_ago) }) }), el("td", {}, release));
      })))
  );
  return {
    element: el("section", { className: "stepup-list" },
      sectionHeading("", t("Ograniczeni i zablokowani"), t("Konta, adresy i urządzenia z ostatniej doby. Adres widać tylko jako skrót, bo sam adres nie jest zapisywany."), "h3"),
      host, outcome.element),
    show
  };
}
