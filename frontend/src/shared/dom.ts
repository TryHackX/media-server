export type Child = Node | string | number | false | null | undefined;

interface ElementOptions {
  className?: string;
  text?: string;
  attrs?: Record<string, string | number | boolean | null | undefined>;
  dataset?: Record<string, string | number | null | undefined>;
}

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  options: ElementOptions = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (options.className) {
    node.className = options.className;
  }
  if (options.text !== undefined) {
    node.textContent = options.text;
  }
  for (const [name, value] of Object.entries(options.attrs ?? {})) {
    if (value === false || value === null || value === undefined) {
      continue;
    }
    node.setAttribute(name, value === true ? "" : String(value));
  }
  for (const [name, value] of Object.entries(options.dataset ?? {})) {
    if (value !== null && value !== undefined) {
      node.dataset[name] = String(value);
    }
  }
  for (const child of children) {
    if (child === false || child === null || child === undefined) {
      continue;
    }
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/** Make these the element's children, touching only what is not in its place: a child taken out and put back loses the focus and its scroll. */
export function placeChildren(host: Element, wanted: readonly Element[]): void {
  const staying = new Set(wanted);
  for (const child of Array.from(host.children)) if (!staying.has(child)) child.remove();
  let next = host.firstElementChild;
  for (const node of wanted) {
    if (node === next) next = next.nextElementSibling;
    else host.insertBefore(node, next);
  }
}

/** The stagger in styles/motion.css: eleven steps of 24 ms, then 300 ms for the last child to land. */
const ARRIVAL_MS = 11 * 24 + 300 + 60;

/**
 * Let a list that has just been drawn arrive: its children rise into place, the first dozen one after another
 * (styles/motion.css, `[data-entering]`). Only a *new* listing calls this; the same one drawn again does not.
 */
export function arrive<T extends HTMLElement>(container: T): T {
  container.dataset.entering = "true";
  window.setTimeout(() => { delete container.dataset.entering; }, ARRIVAL_MS);
  return container;
}

export function requireRoot(): HTMLDivElement {
  const root = document.querySelector<HTMLDivElement>("#app");
  if (!root) {
    throw new Error("Brak kontenera aplikacji.");
  }
  return root;
}

