import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import { ICON_STYLES, detectProPack, proStylesheet, usedIcons } from "./icon-packs.mjs";

const iconsCss = readFileSync(new URL("../src/styles/icons.css", import.meta.url), "utf8");
const vendor = new URL("../vendor/fontawesome-pro/", import.meta.url);
const vendorDir = decodeURIComponent(vendor.pathname).replace(/^\/([A-Za-z]:)/, "$1");

test("the interface's own icon list is what a style is checked against", () => {
  const icons = usedIcons(iconsCss);
  assert.ok(icons.size >= 40);
  assert.equal(icons.get("house"), "f015");
  assert.equal(icons.get("wand-magic-sparkles"), "e2ca");
});

test("no package, no Pro: a fresh clone builds with Free alone", () => {
  const empty = mkdtempSync(join(tmpdir(), "icon-packs-"));
  try {
    assert.equal(detectProPack(empty, usedIcons(iconsCss)), null);
    assert.equal(detectProPack(join(empty, "missing"), usedIcons(iconsCss)), null);
  } finally {
    rmSync(empty, { recursive: true, force: true });
  }
});

/** A folder shaped like Font Awesome Pro's web package, with nothing of it inside. */
function fakePack(t, { fonts = ICON_STYLES.map((style) => style.file), metadata = "icons.json", version = "7.3.1" } = {}) {
  const root = mkdtempSync(join(tmpdir(), "icon-packs-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  mkdirSync(join(root, "metadata"));
  mkdirSync(join(root, "webfonts"));
  const families = Object.fromEntries(["classic", "duotone", "sharp", "sharp-duotone"].map((family) => [family, ["solid", "regular", "light", "thin"]]));
  writeFileSync(join(root, "manifest.json"), JSON.stringify({ version }));
  writeFileSync(join(root, "metadata", metadata), JSON.stringify({ house: { unicode: "f015", families } }));
  for (const font of fonts) writeFileSync(join(root, "webfonts", font), "");
  return root;
}
const house = new Map([["house", "f015"]]);

test("a package of another layout is refused with the reason, not in silence", (t) => {
  const why = [];
  assert.equal(detectProPack(fakePack(t), house, (reason) => why.push(reason)).styles.length, 16);
  assert.deepEqual(why, []);
  assert.equal(detectProPack(fakePack(t, { metadata: "glyphs.json" }), house, (reason) => why.push(reason)), null);
  assert.equal(detectProPack(fakePack(t, { version: "next" }), house, (reason) => why.push(reason)), null);
  assert.equal(detectProPack(fakePack(t, { fonts: [] }), house, (reason) => why.push(reason)), null);
  assert.deepEqual(why.map((reason) => reason.split(" (")[0]), ["no metadata/icons.json", "no version in manifest.json", "no style is complete"]);
});

test("a style is offered only with its family's solid font, which filled marks are drawn with", (t) => {
  const pack = detectProPack(fakePack(t, { fonts: ["fa-light-300.woff2", "fa-sharp-solid-900.woff2", "fa-sharp-thin-100.woff2"] }), house);
  assert.deepEqual(pack.styles.map((style) => style.id), ["sharp-solid", "sharp-thin"]);
  assert.ok(pack.missing.includes("classic-light: no webfonts/fa-solid-900.woff2"));
  const fonts = [...proStylesheet(pack).matchAll(/url\(webfonts\/([^)]+)\)/g)].map((match) => match[1]).sort();
  assert.deepEqual(fonts, ["fa-sharp-solid-900.woff2", "fa-sharp-thin-100.woff2"]);
});

test("sixteen styles, four families in four weights, ids the server knows", () => {
  assert.equal(ICON_STYLES.length, 16);
  assert.equal(new Set(ICON_STYLES.map((style) => style.id)).size, 16);
  assert.ok(ICON_STYLES.filter((style) => style.duotone).every((style) => style.font.includes("Duotone")));
});

test("an installed package offers only styles that have every icon", { skip: !existsSync(vendorDir) && "no Font Awesome Pro in vendor/ (expected on a fresh clone)" }, () => {
  const pack = detectProPack(vendorDir, usedIcons(iconsCss));
  assert.ok(pack, "the package in vendor/ was not recognised");
  assert.match(pack.version, /^\d+\.\d+\.\d+$/);
  const css = proStylesheet(pack);
  for (const style of pack.styles) {
    assert.ok(css.includes(`[data-icon-style="${style.id}"]`), style.id);
  }
  for (const match of css.matchAll(/url\(webfonts\/([^)]+)\)/g)) {
    assert.ok(existsSync(join(vendorDir, "webfonts", match[1])), match[1]);
  }
  // Nothing from the package's own CSS — only the generated declarations.
  assert.ok(!css.includes("--fa:"), "icon code points belong to src/styles/icons.css");
  assert.ok(css.startsWith("/*!"), "the licence banner stays at the top");
});
