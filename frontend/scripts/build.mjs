/**
 * `npm run build`: the new site is made beside the running one and takes its place only when it is whole.
 *
 * Vite empties the folder it writes to first. In an installation that is the folder Apache serves, so a
 * build that failed half way (a pack with a file missing, a full disk) took the site down with it.
 */
import { existsSync } from "node:fs";
import { copyFile, mkdir, readdir, rename, rm, rmdir, stat } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const frontend = dirname(dirname(fileURLToPath(import.meta.url)));

async function filesIn(folder) {
  const entries = await readdir(folder, { recursive: true, withFileTypes: true });
  return entries.filter((entry) => entry.isFile()).map((entry) => join(entry.parentPath, entry.name).slice(folder.length + 1));
}

async function removeEmptyFolders(folder) {
  for (const entry of await readdir(folder, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    const inside = join(folder, entry.name);
    await removeEmptyFolders(inside);
    if ((await readdir(inside)).length === 0) await rmdir(inside);
  }
}

/** The files of `next` over those of `target`; the pages last, so none names a file that is not there yet. */
async function copyOver(next, target) {
  const files = await filesIn(next);
  const isPage = (file) => file.endsWith(".html");
  for (const file of [...files.filter((name) => !isPage(name)), ...files.filter(isPage)]) {
    await mkdir(dirname(join(target, file)), { recursive: true });
    try {
      await copyFile(join(next, file), join(target, file));
    } catch (error) {
      // Held open by a program: its name comes from its content, so the same size is the same file.
      const there = await stat(join(target, file)).catch(() => null);
      if (there?.size !== (await stat(join(next, file))).size) throw error;
    }
  }
  const wanted = new Set(files);
  for (const file of await filesIn(target)) if (!wanted.has(file)) await rm(join(target, file), { force: true });
  await removeEmptyFolders(target);
}

export async function takeItsPlace(next, target, move = rename) {
  const old = `${target}.old`;
  await rm(old, { recursive: true, force: true });
  if (!existsSync(target)) {
    await mkdir(dirname(target), { recursive: true });
    await move(next, target);
    return;
  }
  try {
    await move(target, old);
  } catch {
    // Windows does not move a folder while a program holds one of its files open.
    await copyOver(next, target);
    await rm(next, { recursive: true, force: true });
    return;
  }
  try {
    await move(next, target);
  } catch (error) {
    await move(old, target);
    throw error;
  }
  // A file still open keeps the old folder; the next build takes it away.
  await rm(old, { recursive: true, force: true }).catch(() => undefined);
}

export async function buildBeside(target, make) {
  const next = `${target}.next`;
  try {
    await make(next);
    if (!existsSync(join(next, "index.html"))) throw new Error(`the build made no index.html in ${next}`);
  } catch (error) {
    await rm(next, { recursive: true, force: true }).catch(() => undefined);
    throw error;
  }
  await takeItsPlace(next, target);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const target = resolve(frontend, "../public/assets/build");
  const { build } = await import("vite");
  try {
    await buildBeside(target, (outDir) => build({ root: frontend, build: { outDir, emptyOutDir: true } }));
  } catch (error) {
    console.error(error);
    if (existsSync(join(target, "index.html"))) console.error("The build failed. The site built before is still in place.");
    process.exitCode = 1;
  }
}
