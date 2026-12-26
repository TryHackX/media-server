import { failureText } from "../../shared/api";
import type { AudioPlayer } from "../../shared/audio-player";
import { el, placeChildren } from "../../shared/dom";
import { formatCount } from "../../shared/format";
import { t, tn } from "../../shared/i18n";
import { icon, type IconName } from "../../shared/icons";
import type { AdminData, AdminSettings, PermissionGroup, SessionResponse, ToldNote } from "../../shared/types";

/** One tab of the panel. It is built once per visit; later data changes what it shows and leaves alone what somebody is filling in. */
export interface Section {
  element: HTMLElement;
  update?(data: AdminData): void;
  /** On screen again after another tab was. */
  opened?(): void;
  unsaved?(): boolean;
}

/** What the tabs share. */
export interface Panel {
  session: SessionResponse;
  player: AudioPlayer;
  /** Reads the panel's data again after something was saved. The saving has already worked, so a failure here is only mentioned. */
  refresh(): Promise<void>;
  groupsSaved(groups: PermissionGroup[]): void;
  settingsSaved(settings: AdminSettings): void;
}

/** One entry of a list made from data: an account, a group, a source, a file. */
export interface Row<T> {
  element: HTMLElement;
  update(item: T): void;
  unsaved?(): boolean;
}

/** A list whose entries are made once and then updated, each only when its own data changed. */
export function rowList<T>(host: Element, key: (item: T) => string | number, make: (item: T) => Row<T>): {
  show(items: readonly T[]): void;
  unsaved(): boolean;
} {
  let kept = new Map<string | number, { seen: string; row: Row<T> }>();
  return {
    show(items) {
      const next: typeof kept = new Map();
      for (const item of items) {
        const id = key(item);
        const seen = JSON.stringify(item);
        const old = kept.get(id);
        if (old && old.seen !== seen) old.row.update(item);
        next.set(id, { seen, row: old?.row ?? make(item) });
      }
      kept = next;
      placeChildren(host, Array.from(next.values(), ({ row }) => row.element));
    },
    unsaved: () => Array.from(kept.values()).some(({ row }) => row.unsaved?.() === true)
  };
}

/** The line beside a button that says how it went. */
export function outcomeLine(className = "form-status"): { element: HTMLElement; say(text: string, tone?: "" | "success" | "error"): void } {
  const element = el("span", { className, attrs: { role: "status" } });
  return {
    element,
    say(text, tone = "") {
      element.className = className + (tone ? ` is-${tone}` : "");
      element.textContent = text;
    }
  };
}

/** A switch that is saved at once, with its answer in the line beside it; a refusal turns it back. */
export function savedAtOnce(box: HTMLInputElement, outcome: ReturnType<typeof outcomeLine>, save: (on: boolean) => Promise<string>, after?: () => void): void {
  box.addEventListener("change", () => {
    box.disabled = true;
    outcome.say(t("Zapisywanie…"));
    save(box.checked)
      .then((text) => outcome.say(text, "success"), (error: unknown) => {
        box.checked = !box.checked;
        outcome.say(failureText(error, t("Nie udało się zapisać ustawień.")), "error");
      })
      .finally(() => {
        box.disabled = false;
        after?.();
      });
  });
}

export function sectionHeading(eyebrow: string, title: string, copy: string, level: "h2" | "h3" = "h2"): HTMLElement {
  return el("div", { className: "section-heading" },
    el("div", {}, el("span", { className: "eyebrow", text: eyebrow }), el(level, { text: title })),
    copy ? el("p", { text: copy }) : null);
}

export function sectionPanel(heading: HTMLElement, ...children: HTMLElement[]): HTMLElement {
  return el("section", { className: "panel admin-section" }, heading, ...children);
}

export function table(columns: readonly string[], body: HTMLElement): HTMLElement {
  return el("div", { className: "table-wrap" }, el("table", { className: "data-table" },
    el("thead", {}, el("tr", {}, ...columns.map((text) => el("th", { text })))), body));
}

export function metric(name: IconName, value: number, label: string): HTMLElement {
  return el("article", { className: "admin-metric" },
    el("span", { className: "admin-metric__icon" }, icon(name)),
    el("div", {}, el("strong", { text: formatCount(value) }), el("span", { text: label })));
}

/** A catalogue path a person can read: arrows with room around them instead of one long word. */
/** What the service wrote down about a failure, its sentence in the reader's language. */
export function told({ text, detail }: ToldNote): (Node | string)[] {
  return [t(text), ...(detail ? [" ", el("span", { className: "admin-note__detail", text: detail })] : [])];
}

export function prettyPath(path: string): string {
  return path.replace(/\\/g, "/").split("/").filter(Boolean).join("  ›  ");
}

export function fileCount(count: number): string {
  return tn(count, { one: "{count} plik", few: "{count} pliki", many: "{count} plików" });
}
