import { createCollection, failureText } from "../../shared/api";
import { el } from "../../shared/dom";
import { choice, field } from "../../shared/fields";
import { t } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import { canAccessLibrary } from "../../shared/permissions";
import { rulesForm, type RulesForm } from "../../shared/smart-rules";
import type { LibraryKind, SessionResponse } from "../../shared/types";

/** A new list: picked by hand, or a smart one that finds its own items by rules. `onCreated` shows it on the page. */
export function newListForm(session: SessionResponse, onCreated: (id: number) => Promise<void>): HTMLFormElement {
  const name = el("input", { className: "input", attrs: { type: "text", minlength: 2, maxlength: 191, required: true, placeholder: t("Np. Wieczorny chill") } });
  const description = el("input", { className: "input", attrs: { type: "text", maxlength: 500, placeholder: t("Krótki opis (opcjonalnie)") } });
  const kinds = ([["music", t("Playlista muzyczna")], ["movies", t("Kolekcja filmów")]] as const).filter(([library]) => canAccessLibrary(session, library));
  const kind = choice<LibraryKind>(kinds, kinds[0]?.[0] ?? "music");
  const mode = choice([["manual", t("Ręczna")], ["smart", t("Inteligentna (reguły)")]], "manual");
  const status = el("span", { className: "form-status", attrs: { role: "status" } });
  const emptyRules = (): RulesForm => rulesForm(() => kind.value as LibraryKind, (text) => { status.textContent = text; });
  let rules = emptyRules();
  const sync = (): void => rules.sync(mode.value === "smart");
  for (const select of [kind, mode]) select.addEventListener("change", sync);

  const submit = el("button", { className: "button button--primary", attrs: { type: "submit" } }, icon("check"), t("Utwórz"));
  const form = el("form", { className: "collection-create" },
    field(t("Nazwa"), name), field(t("Opis"), description), field(t("Biblioteka"), kind), field(t("Tryb"), mode),
    rules.element,
    el("div", { className: "collection-create__footer" }, submit, status));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit.disabled = true;
    status.textContent = t("Zapisywanie…");
    const wanted = name.value.trim();
    createCollection({
      name: wanted, description: description.value.trim(), media_kind: kind.value as LibraryKind, rules: mode.value === "smart" ? rules.read() : null
    }).then((id) => {
      form.reset();
      const fresh = emptyRules();
      rules.element.replaceWith(fresh.element);
      rules = fresh;
      sync();
      status.textContent = t("Utworzono listę „{name}”.", { name: wanted });
      // The list is made; failing to read it back costs its card, not the list.
      return onCreated(id).catch(() => undefined);
    }, (error: unknown) => { status.textContent = failureText(error, t("Nie udało się utworzyć listy.")); })
      .finally(() => { submit.disabled = false; });
  });
  sync();
  return form;
}
