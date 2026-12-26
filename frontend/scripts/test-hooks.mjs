/** Loads the front end's modules in plain Node for `npm test`: TypeScript as Vite compiles it, with stand-ins for what only Vite makes. */
import { existsSync, readFileSync, statSync } from "node:fs";
import { createRequire, registerHooks } from "node:module";
import { fileURLToPath } from "node:url";

const vite = createRequire(createRequire(import.meta.url).resolve("vite/package.json"));
let compiler;

function compile(path) {
  compiler ??= (({ TsconfigCache, transformSync }) => ({ transformSync, cache: new TsconfigCache() }))(vite("rolldown/utils"));
  const { code, map, errors } = compiler.transformSync(path, readFileSync(path, "utf8"), { sourcemap: Boolean(process.sourceMapsEnabled) }, compiler.cache);
  if (errors.length) throw new SyntaxError(`${path}: ${errors.map((error) => error.message).join("\n")}`);
  return map ? `${code}\n//# sourceMappingURL=data:application/json;base64,${Buffer.from(JSON.stringify(map)).toString("base64")}` : code;
}

const STUB = "test-stub:";
const ASSET = "test-asset:";
const stubs = globalThis.__testStubs ??= new Map(Object.entries({
  "virtual:avs-apes": { default: null },
  "virtual:avs-presets": { default: null, resources: "", images: [] },
  "virtual:icon-packs": { default: { pro: null } },
  "virtual:milkdrop-presets": { default: null },
  "virtual:retro-cthugha": { default: null },
  "virtual:shader-visualizers": { default: null },
  "virtual:voltviz-extra": { default: [] },
  "virtual:voltviz-logos": { default: [] }
}));

/** How many times each module was given other exports: whatever is imported afterwards gets the last ones. */
const given = globalThis.__testStubsGiven ??= new Map();
const stubUrl = (name) => `${STUB}${name}#${given.get(name) ?? 0}`;

/** Other exports in place of `module`: what the code imports, or a file of the project as a URL. Call it before importing what uses it. */
export function stub(module, exports) {
  const name = String(module);
  stubs.set(name, exports);
  given.set(name, (given.get(name) ?? 0) + 1);
}

/** JSON as Vite gives it: the whole as default, each key of an object by its name. */
function jsonModule(text) {
  const keys = Object.keys(JSON.parse(text) ?? {}).filter((key) => key !== "default" && /^\D/.test(key));
  return [`const data = ${text};`, "export default data;", ...keys.map((key, at) => `const v${at} = data[${JSON.stringify(key)}]; export { v${at} as ${JSON.stringify(key)} };`)].join("\n");
}

const isFile = (url) => {
  const path = fileURLToPath(url);
  return existsSync(path) && statSync(path).isFile();
};

/** `?visit=2` after a module's path: the module itself, afresh, as another opening of the page has it. */
const VISIT = /\?visit=\d+$/;

registerHooks({
  resolve(asked, context, next) {
    const visit = VISIT.exec(asked)?.[0] ?? "";
    const specifier = asked.replace(VISIT, "");
    if (stubs.has(specifier)) return { url: stubUrl(specifier), format: "module", shortCircuit: true };
    if (/\.(css|jpg|png|svg|webp)$|\?/.test(specifier)) {
      return { url: ASSET + (specifier.startsWith(".") ? new URL(specifier, context.parentURL).pathname : specifier), format: "module", shortCircuit: true };
    }
    let tail = "";
    if (/^\.\.?(\/|$)/.test(specifier) && context.parentURL?.startsWith("file:")) {
      const near = new URL(specifier, context.parentURL).href;
      tail = ["", ".ts", "/index.ts"].find((end) => isFile(near + end)) ?? "";
      if (!visit && stubs.has(near + tail)) return { url: stubUrl(near + tail), format: "module", shortCircuit: true };
    }
    try {
      const found = next(specifier + tail, context);
      return visit ? { ...found, url: found.url + visit } : found;
    } catch (error) {
      if (/^[@\w]/.test(specifier) && !/\.\w+$/.test(specifier)) return next(`${specifier}.js`, context);
      throw error;
    }
  },
  load(url, context, next) {
    if (url.startsWith(STUB)) {
      const name = url.slice(STUB.length, url.lastIndexOf("#"));
      const names = Object.keys(stubs.get(name));
      const source = [`const exported = globalThis.__testStubs.get(${JSON.stringify(name)});`, ...names.map((key) =>
        (key === "default" ? "export default exported.default;" : `export const ${key} = exported.${key};`))].join("\n");
      return { format: "module", source, shortCircuit: true };
    }
    if (url.startsWith(ASSET)) return { format: "module", source: `export default ${JSON.stringify(url.slice(ASSET.length))};`, shortCircuit: true };
    if (url.startsWith("file:") && !url.includes("/node_modules/")) {
      const file = url.replace(VISIT, "");
      if (file.endsWith(".json")) return { format: "module", source: jsonModule(readFileSync(fileURLToPath(url), "utf8")), shortCircuit: true };
      if (file.endsWith(".ts") && !file.endsWith(".test.ts")) return { format: "module", source: compile(fileURLToPath(url)), shortCircuit: true };
    }
    return next(url, context);
  }
});
