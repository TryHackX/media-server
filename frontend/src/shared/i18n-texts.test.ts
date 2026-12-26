import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import admin from "./i18n-en/admin.ts";
import app from "./i18n-en/app.ts";
import genres from "./i18n-en/genres.ts";
import pages from "./i18n-en/pages.ts";
import server from "./i18n-en/server.ts";
import visualizers from "./i18n-en/visualizers.ts";

const { parseSync } = await import("vite");
const root = fileURLToPath(new URL("../../../", import.meta.url));
const source = join(root, "frontend/src");
const read = (folder: string, extension: string): string[] => readdirSync(join(root, folder), { recursive: true, encoding: "utf8" })
  .filter((file) => file.endsWith(extension) && !file.endsWith(".test.ts") && !file.includes("i18n-en"))
  .map((file) => join(root, folder, file));
const parts: Record<string, Record<string, string>> = { app, server, genres, admin, visualizers };
const english = { ...pages, ...admin, ...visualizers };

interface Node { type: string; [key: string]: unknown }

/** The texts an expression can come to: a literal, either branch of a choice, literals joined with "+". */
function texts(node: Node | undefined): string[] {
  if (node?.type === "Literal") return typeof node.value === "string" ? [node.value] : [];
  if (node?.type === "TemplateLiteral") {
    const [only, ...more] = node.quasis as { value: { cooked: string } }[];
    return only && more.length === 0 ? [only.value.cooked] : [];
  }
  if (node?.type === "ConditionalExpression") return [...texts(node.consequent as Node), ...texts(node.alternate as Node)];
  if (node?.type === "LogicalExpression") return [...texts(node.left as Node), ...texts(node.right as Node)];
  if (node?.type === "BinaryExpression") return texts(node.left as Node).flatMap((left) => texts(node.right as Node).map((right) => left + right));
  return [];
}

function walk(value: unknown, visit: (node: Node) => void): void {
  if (Array.isArray(value)) for (const part of value) walk(part, visit);
  else if (value !== null && typeof value === "object") {
    if (typeof (value as Node).type === "string") visit(value as Node);
    for (const part of Object.values(value)) walk(part, visit);
  }
}

/** What the pages translate and where, every text there is anywhere in them, and the files each file brings along. */
const asked: [file: string, text: string][] = [];
const written = new Set<string>();
const brings = new Map<string, string[]>();
for (const file of read("frontend/src", ".ts")) {
  const brought: string[] = [];
  brings.set(file, brought);
  walk(parseSync(file, readFileSync(file, "utf8")).program, (node) => {
    for (const text of texts(node)) written.add(text);
    const types = node.importKind === "type" || node.exportKind === "type";
    for (const name of /^(Import|Export)\w*(Declaration|Expression)$/.test(node.type) && !types ? texts(node.source as Node) : []) {
      const path = join(dirname(file), name);
      const found = name.startsWith(".") && [`${path}.ts`, join(path, "index.ts")].find((candidate) => existsSync(candidate));
      if (found) brought.push(found);
    }
    if (node.type !== "CallExpression") return;
    const callee = node.callee as Node, args = node.arguments as Node[];
    if (callee.name === "t") asked.push(...texts(args[0]).map((text): [string, string] => [file, text]));
    // English has two forms, so the Polish one for a few ("2 pliki") is never looked up.
    if (callee.name === "tn" && args[1]?.type === "ObjectExpression") {
      for (const form of args[1].properties as Node[]) if ((form.key as Node).name !== "few") asked.push(...texts(form.value as Node).map((text): [string, string] => [file, text]));
    }
  });
}

/** Everything that comes with these files, sooner or later, short of what `without` names. */
function reach(from: string[], without: string[] = []): Set<string> {
  const reached = new Set<string>(), next = [...from];
  for (let file = next.pop(); file !== undefined; file = next.pop()) {
    if (reached.has(file) || without.includes(file)) continue;
    reached.add(file);
    next.push(...brings.get(file) ?? []);
  }
  return reached;
}

const values = (text: string): string[] => [...new Set(text.match(/\{\w+\}/g) ?? [])].sort();

test("every text has its English among the words fetched with the code that shows it", () => {
  const panel = join(source, "pages/admin/panel.ts"), kit = join(source, "shared/visualizations/kit.ts");
  const everyPage = reach([...brings.keys()].filter((file) => dirname(file) === join(source, "pages")), [panel, kit]);
  const withVisualizers = reach([kit]);
  assert.ok(asked.length > 1500 && everyPage.size > 100 && withVisualizers.size > 100);
  const fetched = (file: string): Record<string, string> => everyPage.has(file) ? pages : withVisualizers.has(file) ? { ...pages, ...visualizers } : english;
  assert.deepEqual(asked.filter(([file, text]) => !(text in fetched(file))).map(([file, text]) => `${relative(source, file)}: ${text}`), []);
});

test("a text is translated in one place", () => {
  const places = new Map<string, string[]>();
  for (const [name, words] of Object.entries(parts)) for (const text of Object.keys(words)) places.set(text, [...places.get(text) ?? [], name]);
  assert.deepEqual([...places].filter(([, names]) => names.length > 1), []);
});

test("an English text takes the same values as the Polish one", () => {
  // "{count}" may give way to a word ("a minute", "in one place"), never the other way round.
  const wrong = Object.entries(english).filter(([polish, words]) => !values(words).every((value) => values(polish).includes(value))
    || !values(polish).every((value) => value === "{count}" || values(words).includes(value)));
  assert.deepEqual(wrong, []);
});

test("nothing in the dictionary is left over from a text that is gone", () => {
  // Sentences of the bridge and the service arrive as they are written there; genres come from the database.
  const elsewhere = [...read("integrations/php", ".php"), ...read("src", ".py"), ...read("migrations", ".sql")]
    .map((file) => readFileSync(file, "utf8").replaceAll("\\'", "'").replace(/"\s*\n\s*"/g, "")).join("\n");
  assert.deepEqual(Object.keys(english).filter((text) => !written.has(text) && !elsewhere.includes(text)), []);
});
