import { el } from "./dom";
import { icon, type IconName } from "./icons";
import { dismiss } from "./motion";
import { openLayer } from "./places";
import { placeMenu } from "./action-menu-place";

/** One of several choices, of which one holds: it carries a tick instead of an icon. */
interface MenuChoice {
  label: string;
  /** A second, quieter line: what the choice does, where its name alone does not say. */
  hint?: string;
  checked: boolean;
  run: () => void;
}

export interface MenuAction {
  label: string;
  icon: IconName;
  /** Runs when the entry is chosen; the menu has closed by then. */
  run: () => void;
  /** Said of an entry that is a state as well as an action (a favourite that is one already). */
  active?: boolean;
  /** The glyph turned to point up or down (the icon set has a chevron, and it points right). */
  turn?: "up" | "down";
}

interface ActionMenuOptions {
  /** What the menu is of, for a screen reader ("Więcej: Ritual"). */
  label: string;
  actions: (MenuAction | MenuChoice)[];
  /** Something to stand above the entries: a card too small for its stars carries them here. */
  header?: HTMLElement | null;
}

let closeOpenMenu: (() => void) | null = null;

/**
 * A short menu that opens at the control that asked for it: the rest of what can be done with a card, behind its
 * "⋯". It is laid on <body>, not inside the card — a card clips what it holds — and placed beside its button:
 * below and flush with it where there is room, above where there is not, never past the edge of the screen. The
 * arrow keys walk the entries and, up from the first, what stands above them; Home and End jump; Tab closes and
 * goes on from the button, as if the menu had not been there.
 */
function openActionMenu(anchor: HTMLElement, options: ActionMenuOptions, onClose?: () => void): () => void {
  closeOpenMenu?.();
  const menu = el("div", { className: "action-menu", attrs: { tabindex: "-1", "aria-hidden": "false" }, dataset: { modalExempt: "true" } });
  const events = new AbortController();
  let closed = false;
  const close = (returnFocus = false): void => {
    if (closed) return;
    closed = true;
    closeOpenMenu = null;
    leaveLayer?.();
    events.abort();
    anchor.setAttribute("aria-expanded", "false");
    if (returnFocus) anchor.focus({ preventScroll: true });
    dismiss(menu);
    onClose?.();
  };

  if (options.header) menu.append(el("div", { className: "action-menu__header" }, options.header));
  const entries: HTMLButtonElement[] = options.actions.map((action) => {
    const choice = "checked" in action;
    const entry = el(
      "button",
      {
        className: "action-menu__item" + (!choice && action.active ? " is-active" : ""),
        attrs: {
          type: "button",
          tabindex: "-1",
          ...(choice ? { role: "menuitemradio", "aria-checked": String(action.checked) } : { role: "menuitem" })
        },
        ...(!choice && action.turn ? { dataset: { turn: action.turn } } : {})
      },
      !choice ? icon(action.icon) : action.checked ? icon("check") : el("span", { className: "icon" }),
      el("span", {}, action.label, choice && action.hint ? el("small", { text: action.hint }) : null)
    );
    entry.addEventListener("click", () => {
      close(true);
      action.run();
    });
    return entry;
  });
  if (entries.length > 0) menu.append(el("div", { className: "action-menu__entries", attrs: { role: "menu", "aria-label": options.label } }, ...entries));
  document.body.append(menu);
  const above = options.header?.querySelector<HTMLElement>("[tabindex]:not([tabindex='-1']), button, input") ?? null;

  // Beside the button that opened it, inside the screen.
  const from = anchor.getBoundingClientRect();
  const position = placeMenu(from, { width: menu.offsetWidth, height: menu.offsetHeight }, { width: window.innerWidth, height: window.innerHeight });
  menu.style.left = `${position.left}px`;
  menu.style.top = `${position.top}px`;
  menu.dataset.side = position.above ? "above" : "below";
  anchor.setAttribute("aria-expanded", "true");
  (entries[Math.max(0, options.actions.findIndex((action) => "checked" in action && action.checked))] ?? above ?? menu).focus({ preventScroll: true });

  const { signal } = events;
  document.addEventListener("pointerdown", (event) => {
    // A press on the button itself is the button's to answer (it closes what it opened).
    if (!(event.target instanceof Node) || menu.contains(event.target) || anchor.contains(event.target)) return;
    close();
  }, { signal, capture: true });
  // On the document: a menu of stars alone may leave the focus on its button.
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.defaultPrevented) return;
    event.preventDefault();
    close(true);
  }, { signal });
  menu.addEventListener("keydown", (event) => {
    const index = entries.indexOf(document.activeElement as HTMLButtonElement);
    const move = (to: number): void => {
      event.preventDefault();
      entries[(to + entries.length) % entries.length]?.focus({ preventScroll: true });
    };
    if (event.key === "Tab") {
      // From the stars down to the entries; from the entries on along the page.
      if (index < 0 && !event.shiftKey && entries.length > 0) move(0);
      else close(true);
    } else if (entries.length === 0 || (index < 0 && document.activeElement !== menu)) {
      return;
    } else if (event.key === "ArrowDown") {
      move(index + 1);
    } else if (event.key === "ArrowUp" && index <= 0 && above) {
      event.preventDefault();
      above.focus({ preventScroll: true });
    } else if (event.key === "ArrowUp") {
      move(index < 0 ? entries.length - 1 : index - 1);
    } else if (event.key === "Home") {
      move(0);
    } else if (event.key === "End") {
      move(entries.length - 1);
    }
  }, { signal });
  // It stands at a fixed place on the screen: when what it belongs to moves away, it goes.
  window.addEventListener("scroll", () => {
    const now = anchor.getBoundingClientRect();
    if (Math.abs(now.top - from.top) > 2 || Math.abs(now.left - from.left) > 2) close();
  }, { signal, capture: true, passive: true });
  window.addEventListener("resize", () => close(), { signal });
  document.addEventListener("media:route-will-change", () => close(), { signal });

  closeOpenMenu = close;
  // Where Back is how things are closed; a mouse has no use for it, and every layer costs the Forward button what it held.
  const leaveLayer = window.matchMedia("(pointer: coarse)").matches ? openLayer(() => close(true)) : null;
  return () => close();
}

/**
 * Make a button open a menu: pressed, it opens; pressed again, it closes. The
 * entries are asked for each time, so they say what is true at that moment.
 */
export function attachActionMenu(anchor: HTMLElement, options: () => ActionMenuOptions): void {
  anchor.setAttribute("aria-haspopup", "menu");
  anchor.setAttribute("aria-expanded", "false");
  let close: (() => void) | null = null;
  anchor.addEventListener("click", (event) => {
    event.stopPropagation();
    if (close) {
      close();
      return;
    }
    close = openActionMenu(anchor, options(), () => { close = null; });
  });
}
