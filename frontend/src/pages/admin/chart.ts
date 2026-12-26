import { el } from "../../shared/dom";
import { t } from "../../shared/i18n";

/** One series as an area. Every chart has its own scale, printed on it. */
export function areaChart(values: number[], label: string, format: (value: number) => string): HTMLElement {
  const width = 720;
  const height = 120;
  // The scale needs a floor to divide by; the caption must not borrow it. A
  // chart of an idle hour printed "szczyt 1" — a peak that never happened.
  const observed = Math.max(0, ...values);
  const peak = Math.max(1, observed);
  const step = values.length > 1 ? width / (values.length - 1) : width;
  const point = (value: number, index: number): string =>
    `${(index * step).toFixed(1)},${(height - (value / peak) * (height - 8) - 2).toFixed(1)}`;
  const line = values.map(point).join(" ");
  // Built node by node, so no label is ever read as HTML.
  const shape = (name: string, attributes: Record<string, string>): SVGElement => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [attribute, value] of Object.entries(attributes)) node.setAttribute(attribute, value);
    return node;
  };
  const svg = shape("svg", { viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: "none", role: "img", "aria-label": label });
  svg.append(
    shape("polygon", { class: "stats-chart__area", points: `0,${height} ${line} ${width},${height}` }),
    shape("polyline", { class: "stats-chart__line", points: line })
  );
  const figure = el("figure", { className: "stats-chart" });
  figure.append(svg);
  figure.append(el("figcaption", { className: "stats-chart__caption" },
    el("span", { text: label }),
    el("span", { className: "stats-chart__peak", text: t("szczyt {value}", { value: format(observed) }) })));
  return figure;
}
