import { el } from "./dom";
import { checkbox, toggle } from "./fields";
import { t, tn } from "./i18n";

/** Genres to tick, as many as wanted, with how many are ticked and a way to clear them. */
export function genrePicker(genres: ReadonlyArray<{ id: number; name_pl: string }>, picked: readonly number[] = []): { element: HTMLElement; read(): number[] } {
  const boxes = genres.map((genre) => {
    const box = checkbox(picked.includes(genre.id));
    box.value = String(genre.id);
    return { id: genre.id, name: t(genre.name_pl), box };
  }).sort((left, right) => left.name.localeCompare(right.name, "pl"));
  const read = (): number[] => boxes.filter(({ box }) => box.checked).map(({ id }) => id);
  const count = el("span", { className: "muted", attrs: { role: "status" } });
  const clear = el("button", { className: "button button--ghost", attrs: { type: "button" } }, t("Wyczyść"));
  const say = (): void => {
    const picked = read().length;
    count.textContent = picked === 0 ? t("Nic nie wybrano") : tn(picked, { one: "Wybrano {count} gatunek", few: "Wybrano {count} gatunki", many: "Wybrano {count} gatunków" });
    clear.disabled = picked === 0;
  };
  const list = el("div", { className: "genre-picker__list" }, ...boxes.map(({ box, name }) => toggle(box, name)));
  clear.addEventListener("click", () => {
    for (const { box } of boxes) box.checked = false;
    boxes[0]?.box.focus();
    say();
  });
  say();
  const element = el("fieldset", { className: "genre-picker" },
    el("legend", { className: "field__label", text: t("Gatunki") }),
    list,
    el("div", { className: "genre-picker__foot" }, count, clear));
  element.addEventListener("change", say);
  return { element, read };
}
