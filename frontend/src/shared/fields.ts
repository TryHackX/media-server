import { el } from "./dom";
import { t } from "./i18n";

type Control = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

export function field(label: string, control: HTMLElement): HTMLElement {
  return el("label", { className: "field" }, el("span", { className: "field__label", text: label }), control);
}

/** A setting that is on or off, drawn as a switch. */
export function toggle(box: HTMLInputElement, label: string): HTMLElement {
  box.setAttribute("role", "switch");
  return el("label", { className: "toggle-field" }, box, el("span", { text: label }));
}

/** One of many things to pick, a tick. */
export function tick(box: HTMLInputElement, label: string): HTMLElement {
  return el("label", { className: "tick-field" }, box, el("span", { text: label }));
}

export function checkbox(checked: boolean): HTMLInputElement {
  const box = el("input", { attrs: { type: "checkbox" } });
  box.checked = checked;
  return box;
}

export function numberInput(value: number, min: number, max: number, step = 1): HTMLInputElement {
  return el("input", { className: "input", attrs: { type: "number", min, max, step, value: String(value) } });
}

/** What a number field holds, kept within its own limits; the fallback when it holds no number. */
export function numberValue(input: HTMLInputElement, fallback: number): number {
  const value = input.value.trim() === "" ? Number.NaN : Number(input.value);
  return Number.isFinite(value) ? Math.min(Number(input.max), Math.max(Number(input.min), value)) : fallback;
}

export function choice<T extends string>(options: ReadonlyArray<readonly [T, string]>, chosen: T, label?: string): HTMLSelectElement {
  const select = el("select", { className: "input", attrs: { "aria-label": label } },
    ...options.map(([value, text]) => el("option", { text, attrs: { value, selected: value === chosen } })));
  return select;
}

/** Shows or hides a part of a form. Hidden fields are switched off too: the browser goes on checking them and refuses the form without a word. */
export function setShown(part: HTMLElement, shown: boolean): void {
  part.classList.toggle("hidden", !shown);
  for (const control of Array.from(part.querySelectorAll<Control>("input, select, textarea"))) control.disabled = !shown;
}

/** Two fields that have to hold the same password: until they do, the browser itself stops the form. */
export function passwordPair(password: HTMLInputElement, again: HTMLInputElement): void {
  const compare = (): void => again.setCustomValidity(password.value === again.value ? "" : t("Hasła nie są identyczne."));
  password.addEventListener("input", compare);
  again.addEventListener("input", compare);
}

/** Tells whether anybody changed the fields inside `root` since `keep()` (or since they were made). */
export function fieldChanges(root: HTMLElement): { changed(): boolean; keep(): void } {
  const read = (): string => JSON.stringify(Array.from(
    root.querySelectorAll<Control>("input, select, textarea"),
    (control) => [control.value, control instanceof HTMLInputElement && control.checked]
  ));
  let kept = read();
  return { changed: () => read() !== kept, keep: () => { kept = read(); } };
}
