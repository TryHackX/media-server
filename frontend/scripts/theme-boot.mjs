/**
 * Writes the tag that loads `public/theme-boot.js` where a page says `<!--theme-boot-->`, with a hash of the file
 * in the address: the server lets every `.js` be kept for a year.
 */
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { isAbsolute, join } from "node:path";

export const THEME_BOOT_MARK = "<!--theme-boot-->";

/** The tag for a given base path and file contents. */
export function themeBootTag(base, source) {
  const version = createHash("sha256").update(source).digest("hex").slice(0, 10);
  return `<script src="${base}theme-boot.js?v=${version}"></script>`;
}

export function themeBoot({ file = "public/theme-boot.js", base = "/" } = {}) {
  let root = process.cwd();
  return {
    name: "tryhackx-theme-boot",
    configResolved(config) {
      root = config.root;
    },
    transformIndexHtml(html) {
      if (!html.includes(THEME_BOOT_MARK)) return html;
      const source = readFileSync(isAbsolute(file) ? file : join(root, file));
      return html.replaceAll(THEME_BOOT_MARK, themeBootTag(base, source));
    }
  };
}
