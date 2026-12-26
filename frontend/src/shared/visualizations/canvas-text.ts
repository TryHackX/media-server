/** Text that has to fit: `text` in the context's font, cut to `width` with "…" when it is longer. */
export function cutText(context: CanvasRenderingContext2D, text: string, width: number): string {
  if (context.measureText(text).width <= width) return text;
  const letters = Array.from(text);
  while (letters.length && context.measureText(`${letters.join("").trimEnd()}…`).width > width) letters.pop();
  return `${letters.join("").trimEnd()}…`;
}

/** The same in at most `most` lines, broken at spaces; the last one is cut. */
export function textLines(context: CanvasRenderingContext2D, text: string, width: number, most: number): string[] {
  const words = text.split(/\s+/).filter(Boolean);
  const lines: string[] = [];
  while (words.length && lines.length < most - 1) {
    let line = words[0]!;
    let taken = 1;
    while (taken < words.length && context.measureText(`${line} ${words[taken]}`).width <= width) line += ` ${words[taken++]}`;
    if (context.measureText(line).width > width) break;
    words.splice(0, taken);
    lines.push(line);
  }
  if (words.length) lines.push(cutText(context, words.join(" "), width));
  return lines;
}
