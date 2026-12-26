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

/** Other exports in place of `module`: what the code imports, or a file of the project as a URL. Call it before importing what uses it. */
export function stub(module, exports) {
  stubs.set(String(module), exports);
}

const isFile = (url) => {
  const path = fileURLToPath(url);
  return existsSync(path) && statSync(path).isFile();
};

registerHooks({
  resolve(specifier, context, next) {
    if (stubs.has(specifier)) return { url: STUB + specifier, format: "module", shortCircuit: true };
    if (/\.(css|jpg|png|svg|webp)$|\?/.test(specifier)) {
      return { url: ASSET + (specifier.startsWith(".") ? new URL(specifier, context.parentURL).pathname : specifier), format: "module", shortCircuit: true };
    }
    let tail = "";
    if (/^\.\.?(\/|$)/.test(specifier) && context.parentURL?.startsWith("file:")) {
      const near = new URL(specifier, context.parentURL).href;
      tail = ["", ".ts", "/index.ts"].find((end) => isFile(near + end)) ?? "";
      if (stubs.has(near + tail)) return { url: STUB + near + tail, format: "module", shortCircuit: true };
    }
    try {
      return next(specifier + tail, context);
    } catch (error) {
      if (/^[@\w]/.test(specifier) && !/\.\w+$/.test(specifier)) return next(`${specifier}.js`, context);
      throw error;
    }
  },
  load(url, context, next) {
    if (url.startsWith(STUB)) {
      const name = JSON.stringify(url.slice(STUB.length));
      const names = Object.keys(stubs.get(url.slice(STUB.length)));
      const source = [`const exported = globalThis.__testStubs.get(${name});`, ...names.map((key) =>
        (key === "default" ? "export default exported.default;" : `export const ${key} = exported.${key};`))].join("\n");
      return { format: "module", source, shortCircuit: true };
    }
    if (url.startsWith(ASSET)) return { format: "module", source: `export default ${JSON.stringify(url.slice(ASSET.length))};`, shortCircuit: true };
    if (url.startsWith("file:") && !url.includes("/node_modules/")) {
      if (url.endsWith(".json")) return { format: "module", source: `export default ${readFileSync(fileURLToPath(url), "utf8")};`, shortCircuit: true };
      if (url.endsWith(".ts") && !url.endsWith(".test.ts")) return { format: "module", source: compile(fileURLToPath(url)), shortCircuit: true };
    }
    return next(url, context);
  }
});
