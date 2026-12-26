/** An SVG logo as the paths Your Logo draws: every outline that shows, where it shows. */
import { outlinePaths, type OutlinedShape, type TracedPath } from "./logo";
import { outlineOf, type OutlinePoint } from "./outline";

const SVG = "http://www.w3.org/2000/svg";
const SHAPES = "path, circle, ellipse, rect, polygon, polyline, line";
/** What stands in these shows only where something refers to it. */
const UNSEEN = "defs, clipPath, mask, symbol, pattern, marker";

type Lengths = Record<string, SVGAnimatedLength | undefined>;

/**
 * A shape's outline as path data, which outline.ts measures once; the browser measures the whole shape
 * anew for every point it is asked for, and a lettered logo froze the page for up to half a minute.
 */
export function dataOf(shape: Pick<SVGElement, "localName" | "getAttribute">): string {
  const at = (name: string): number => (shape as unknown as Lengths)[name]?.baseVal.value ?? 0;
  const rounded = (x: number, y: number, width: number, height: number, rx: number, ry: number): string => {
    const corner = (dx: number, dy: number): string => `a${rx} ${ry} 0 0 1 ${dx} ${dy}`;
    const [across, down] = [width - 2 * rx, height - 2 * ry];
    return `M${x + rx} ${y}h${across}${corner(rx, ry)}v${down}${corner(-rx, ry)}h${-across}${corner(-rx, -ry)}v${-down}${corner(rx, -ry)}Z`;
  };
  switch (shape.localName) {
    case "path":
      return shape.getAttribute("d") ?? "";
    case "line":
      return `M${at("x1")} ${at("y1")}L${at("x2")} ${at("y2")}`;
    case "polygon":
    case "polyline": {
      const points = Array.from((shape as unknown as SVGPolygonElement).points, ({ x, y }) => `${x} ${y}`);
      return points.length ? `M${points.join("L")}${shape.localName === "polygon" ? "Z" : ""}` : "";
    }
    case "rect": {
      const [width, height] = [at("width"), at("height")];
      if (!(width > 0 && height > 0)) return "";
      const rx = Math.min(width / 2, at(shape.getAttribute("rx") === null ? "ry" : "rx"));
      const ry = Math.min(height / 2, at(shape.getAttribute("ry") === null ? "rx" : "ry"));
      return rounded(at("x"), at("y"), width, height, rx, ry);
    }
    default: {
      const [rx, ry] = shape.localName === "circle" ? [at("r"), at("r")] : [at("rx"), at("ry")];
      return rx > 0 && ry > 0 ? rounded(at("cx") - rx, at("cy") - ry, rx * 2, ry * 2, rx, ry) : "";
    }
  }
}

/** Puts a copy of what each `<use>` refers to in its place. */
function unfold(root: Element): void {
  for (let most = 500; most > 0; most -= 1) {
    const use = Array.from(root.querySelectorAll<SVGUseElement>("use")).find((each) => !each.closest(UNSEEN));
    if (!use) return;
    const group = document.createElementNS(SVG, "g");
    group.setAttribute("transform", `${use.getAttribute("transform") ?? ""} translate(${use.x.baseVal.value} ${use.y.baseVal.value})`);
    const id = (use.getAttribute("href") ?? use.getAttribute("xlink:href") ?? "").slice(1);
    const shown = id ? root.querySelector(`[id="${CSS.escape(id)}"]`) : null;
    if (shown && !shown.contains(use)) {
      const copy = shown.cloneNode(true) as Element;
      group.append(...(copy.localName === "symbol" ? Array.from(copy.childNodes) : [copy]));
    }
    use.replaceWith(group);
  }
}

export function svgLogo(text: string): TracedPath[] {
  const parsed = new DOMParser().parseFromString(text, "image/svg+xml").documentElement;
  for (const active of parsed.querySelectorAll("script, foreignObject, image")) active.remove();
  // In a shadow root, so that its styles do not reach the page; in the page, so that it has a layout.
  const host = document.createElement("div");
  host.style.cssText = "position:absolute;width:0;height:0;overflow:hidden;visibility:hidden";
  const root = document.importNode(parsed, true);
  host.attachShadow({ mode: "open" }).append(root);
  document.body.append(host);
  try {
    unfold(root);
    const shapes: OutlinedShape[] = [];
    for (const shape of root.querySelectorAll<SVGGraphicsElement>(SHAPES)) {
      const matrix = shape.closest(UNSEEN) ? null : shape.getScreenCTM?.();
      if (!matrix) continue;
      const { a, b, c, d, e, f } = matrix;
      shapes.push({
        outline: outlineOf("path", { d: dataOf(shape) })!,
        place: ({ x, y }: OutlinePoint) => ({ x: a * x + c * y + e, y: b * x + d * y + f })
      });
    }
    return outlinePaths(shapes);
  } finally {
    host.remove();
  }
}
