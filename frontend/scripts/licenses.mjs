import { readdirSync, readFileSync } from "node:fs";
import { basename, join } from "node:path";

/** The licence texts that lie beside other people's code, and the one of the icon font, whose CSS carries none into the build. */
export function licenseTexts(root) {
  const beside = ["src", "scripts"].flatMap((folder) => readdirSync(join(root, folder), { recursive: true }).map((file) => join(root, folder, file)));
  return new Map([
    ...beside.filter((file) => /^(LICENSE|NOTICE)-.+\.txt$/.test(basename(file))).map((file) => [basename(file), file]),
    ["LICENSE-fontawesome-free.txt", join(root, "node_modules/@fortawesome/fontawesome-free/LICENSE.txt")]
  ]);
}

/** Puts them into every build, in `licenses/`: BSD asks for that with the compiled form, MIT and ISC with every copy. */
export function licenses() {
  let root = "";
  return {
    name: "licenses",
    apply: "build",
    configResolved(config) { root = config.root; },
    generateBundle() {
      for (const [name, file] of licenseTexts(root)) this.emitFile({ type: "asset", fileName: `licenses/${name}`, source: readFileSync(file, "utf8") });
    }
  };
}
