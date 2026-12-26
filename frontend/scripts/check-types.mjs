/**
 * The types of the whole page, strictly, and of the two engines taken from other projects as they were written:
 * each of those folders has a looser tsconfig.json of its own, and what the strict check says about it is not read.
 */
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const TSC = join(dirname(createRequire(import.meta.url).resolve("typescript/package.json")), "bin/tsc");
const ENGINES = ["src/shared/visualizations/avs/webvs", "src/shared/visualizations/voltviz"];
/** Checked by its folder's tsconfig. The rest of voltviz, taken as it was, is not checked at all (@ts-nocheck). */
const LOOSE = ["src/shared/visualizations/avs/webvs/", "src/shared/visualizations/voltviz/audio/"];

/** What tsc says about a project: every problem with the lines that explain it. */
function problems(project) {
  return new Promise((resolve, reject) => {
    const tsc = spawn(process.execPath, [TSC, "--noEmit", "--pretty", "false", "-p", project], { cwd: ROOT, stdio: ["ignore", "pipe", "inherit"] });
    let said = "";
    tsc.stdout.setEncoding("utf8").on("data", (text) => { said += text; });
    tsc.on("error", reject);
    tsc.on("close", (code) => {
      const found = said.split(/\r?\n(?=\S)/).map((text) => text.trimEnd()).filter(Boolean);
      if (code && !found.length) reject(new Error(`tsc ended with ${code}`));
      else resolve(found);
    });
  });
}

const about = (problem, folders) => folders.some((folder) => problem.replaceAll("\\", "/").startsWith(folder));
const [page, ...engines] = await Promise.all([".", ...ENGINES].map(problems));
const found = [
  ...page.filter((problem) => !about(problem, LOOSE)),
  ...engines.flat().filter((problem) => about(problem, LOOSE) || !problem.includes("): error "))
];
if (found.length) {
  process.stdout.write(`${found.join("\n")}\n`);
  process.exitCode = 1;
}
