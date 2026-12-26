import { el } from "./dom";
import { formatCount } from "./format";
import { icon } from "./icons";
import { t } from "./i18n";

interface CollapsibleFilters {
  /** Stands where the panel would, and holds it. */
  wrapper: HTMLElement;
  /** The "Filters" switch. CSS shows it only on narrow screens. */
  toggle: HTMLButtonElement;
  /** How many filters differ from their default — shown on the switch. */
  setActiveCount(count: number): void;
}

let sequence = 0;

/**
 * Fold a panel of filters away on a phone, behind a "Filters" switch that counts how many are set, so a filtered
 * view never looks unfiltered. On wide screens the CSS ignores the folded state.
 */
export function collapsibleFilters(panel: HTMLElement): CollapsibleFilters {
  const id = panel.id || `filter-panel-${++sequence}`;
  panel.id = id;
  const wrapper = el(
    "div",
    { className: "filter-fold", dataset: { collapsed: "true" } },
    el("div", { className: "filter-fold__inner" }, panel)
  );
  const badge = el("span", { className: "filter-toggle__badge hidden", attrs: { "aria-hidden": "true" } });
  const label = el("span", { className: "filter-toggle__label", text: t("Filtry") });
  const toggle = el(
    "button",
    {
      className: "button button--secondary filter-toggle",
      attrs: { type: "button", "aria-expanded": "false", "aria-controls": id }
    },
    icon("filter"),
    label,
    badge
  );
  toggle.addEventListener("click", () => {
    const opening = wrapper.dataset.collapsed === "true";
    wrapper.dataset.collapsed = String(!opening);
    toggle.setAttribute("aria-expanded", String(opening));
  });
  return {
    wrapper,
    toggle,
    setActiveCount(count: number): void {
      badge.textContent = count > 0 ? formatCount(count) : "";
      badge.classList.toggle("hidden", count === 0);
      toggle.classList.toggle("is-active", count > 0);
      // The number is decoration for the eye; the name says it for everyone else.
      toggle.setAttribute("aria-label", count > 0 ? t("Filtry (aktywne: {count})", { count }) : t("Filtry"));
    }
  };
}
