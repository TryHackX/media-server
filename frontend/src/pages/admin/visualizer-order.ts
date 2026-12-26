import { el } from "../../shared/dom";
import { checkbox, toggle } from "../../shared/fields";
import { t } from "../../shared/i18n";
import { icon } from "../../shared/icons";
import { orderedVisualizerPlugins } from "../../shared/visualizations/registry";
import type { AdminSettings } from "../../shared/types";

/** The visualizers in the order the player offers them: dragged, or moved with the arrow keys, each with its switch and a preview. */
export function visualizerOrder(
  settings: Pick<AdminSettings, "visualizer_order" | "visualizer_enabled">,
  preview: (id: string) => void
): { element: HTMLElement; read(): Pick<AdminSettings, "visualizer_order" | "visualizer_enabled"> } {
  const order = orderedVisualizerPlugins(settings.visualizer_order).map((plugin) => plugin.id);
  const enabled = new Set(settings.visualizer_enabled);
  const list = el("div", { className: "admin-visualizers" });
  let dragged = "";

  const move = (from: number, to: number): void => {
    order.splice(to, 0, ...order.splice(from, 1));
    draw();
  };
  const row = (id: string, label: string, index: number): HTMLElement => {
    const shown = checkbox(enabled.has(id));
    // Its name, so that a change of the order alone is a change too (fieldChanges).
    shown.value = id;
    shown.addEventListener("change", () => {
      if (shown.checked) enabled.add(id);
      else enabled.delete(id);
    });
    const show = el("button", { className: "button button--secondary", attrs: { type: "button" } }, icon("visualizer"), t("Podgląd"));
    show.addEventListener("click", () => preview(id));
    const handle = el("button", {
      className: "admin-visualizer__drag",
      attrs: { type: "button", draggable: "true", "aria-label": t("Przeciągnij {name}; strzałki góra i dół zmieniają pozycję", { name: label }) }
    }, icon("grip"));
    const card = el("div", { className: "admin-visualizer" },
      handle,
      el("span", { className: "admin-visualizer__position", text: String(index + 1) }),
      el("strong", { text: label }),
      toggle(shown, t("Włączona")),
      show);
    handle.addEventListener("keydown", (event) => {
      const target = index + (event.key === "ArrowUp" ? -1 : event.key === "ArrowDown" ? 1 : 0);
      if (target === index) return;
      event.preventDefault();
      if (target < 0 || target >= order.length) return;
      move(index, target);
      list.querySelectorAll<HTMLButtonElement>(".admin-visualizer__drag")[target]?.focus();
    });
    handle.addEventListener("dragstart", (event) => {
      dragged = id;
      list.classList.add("is-reordering");
      card.classList.add("is-dragging");
      event.dataTransfer?.setData("text/plain", id);
      if (event.dataTransfer) event.dataTransfer.effectAllowed = "move";
    });
    handle.addEventListener("dragend", () => {
      dragged = "";
      list.classList.remove("is-reordering");
      for (const marked of Array.from(list.children)) marked.classList.remove("is-dragging", "is-drop-before", "is-drop-after");
    });
    card.addEventListener("dragover", (event) => {
      if (!dragged || dragged === id) return;
      event.preventDefault();
      const box = card.getBoundingClientRect();
      const after = event.clientY >= box.top + box.height / 2;
      card.classList.toggle("is-drop-before", !after);
      card.classList.toggle("is-drop-after", after);
      if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    });
    card.addEventListener("dragleave", (event) => {
      if (event.relatedTarget instanceof Node && card.contains(event.relatedTarget)) return;
      card.classList.remove("is-drop-before", "is-drop-after");
    });
    card.addEventListener("drop", (event) => {
      event.preventDefault();
      list.classList.remove("is-reordering");
      const from = order.indexOf(dragged);
      if (from < 0 || dragged === id) return;
      const place = order.filter((other) => other !== dragged).indexOf(id);
      move(from, place + (card.classList.contains("is-drop-after") ? 1 : 0));
    });
    return card;
  };
  const draw = (): void => list.replaceChildren(...orderedVisualizerPlugins(order).map((plugin, index) => row(plugin.id, plugin.label, index)));
  draw();
  return {
    element: list,
    read: () => ({ visualizer_order: [...order], visualizer_enabled: order.filter((id) => enabled.has(id)) })
  };
}
