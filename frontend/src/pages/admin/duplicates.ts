import { failureText, getDuplicates } from "../../shared/api";
import { el } from "../../shared/dom";
import { formatBytes } from "../../shared/format";
import { t, tn } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import { outcomeLine, prettyPath, sectionHeading } from "./parts";

/** Files that lie in the library twice, looked for when somebody asks. Nothing is deleted from here. */
export function duplicatesPanel(): HTMLElement {
  const outcome = outcomeLine();
  const list = el("ul", { className: "admin-failures__list" });
  const found = el("div", { className: "admin-failures hidden" }, list);
  const label = el("span", { text: t("Poszukaj powtórek") });
  const look = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("search"), label);
  let page = 1;
  look.addEventListener("click", () => {
    look.disabled = true;
    outcome.say(t("Szukanie…"));
    getDuplicates(page).then((answer) => {
      if (page === 1) list.replaceChildren();
      list.append(...answer.groups.map(({ size_bytes: size, files }) => el("li", { className: "admin-failures__row" },
        el("div", { className: "admin-failures__words" }, ...files.map((file) => el("span", { className: "admin-lookup__path", text: prettyPath(`${file.root}/${file.path}`) }))),
        el("strong", { text: formatBytes(size) }))));
      found.classList.toggle("hidden", answer.total === 0);
      outcome.say(answer.total === 0 ? t("Nic nie leży tu dwa razy.") : tn(answer.total, {
        one: "{count} plik leży tu więcej niż raz. Do odzyskania: {size}.",
        few: "{count} pliki leżą tu więcej niż raz. Do odzyskania: {size}.",
        many: "{count} plików leży tu więcej niż raz. Do odzyskania: {size}."
      }, { size: formatBytes(answer.spare_bytes) }), "success");
      page = answer.has_more ? page + 1 : 1;
      label.textContent = answer.has_more ? t("Pokaż więcej") : t("Poszukaj jeszcze raz");
    }, (error: unknown) => outcome.say(failureText(error, t("Nie udało się poszukać powtórek.")), "error"))
      .finally(() => { look.disabled = false; });
  });
  return el("article", { className: "panel admin-card" },
    sectionHeading(t("Porządki"), t("Powtórki w bibliotece"), t("Filmy i utwory, które leżą na dysku dwa razy, od największych. Serwer porównuje tylko część każdego pliku, więc są prawie na pewno takie same: zajrzyj do obu, zanim któryś usuniesz. Sam niczego nie usuwa, a skasowaną kopię zdejmie z listy następny skan."), "h3"),
    found,
    el("div", { className: "admin-card__actions" }, look, outcome.element));
}
