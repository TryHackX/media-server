/** What the build plug-ins share: reading the owner's packs, the conversion cache, conversion in worker threads, the files beside the bundle. */
import { createHash } from "node:crypto";
import { copyFileSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { availableParallelism } from "node:os";
import { dirname, isAbsolute, join, relative, sep } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { Worker } from "node:worker_threads";

export const hash = (data) => createHash("sha256").update(data).digest("hex");

export const slug = (name) => name.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");

export const slashes = (path) => path.replace(/\\/g, "/");

export const reason = (error) => (error instanceof Error ? error.message : String(error));

/** Whether `path` stays in `folder`: a name written in somebody's pack may not lead out of it. */
export function inside(folder, path) {
  const way = relative(folder, path);
  return way !== ".." && !way.startsWith(`..${sep}`) && !isAbsolute(way);
}

/**
 * The files below `root`, folder by folder in the order of their names. Links are not followed:
 * they and what cannot be read are named in `left`. `hidden` says which entry to leave out without a word.
 */
export function listFiles(root, { left = [], hidden = (entry) => entry.name.startsWith(".") } = {}) {
  const files = [];
  const visit = (folder) => {
    let entries;
    try {
      entries = readdirSync(folder, { withFileTypes: true });
    } catch (error) {
      left.push(`${slashes(relative(root, folder)) || "."}: ${reason(error)}`);
      return;
    }
    for (const entry of entries.sort((a, b) => (a.name < b.name ? -1 : 1))) {
      if (hidden(entry)) continue;
      const path = join(folder, entry.name);
      if (entry.isDirectory()) visit(path);
      else if (entry.isFile()) files.push({ name: entry.name, folder, path });
      else left.push(`${slashes(relative(root, path))}: a link, not followed`);
    }
  };
  visit(root);
  return files;
}

/** The links below `root`: a pack from somewhere else has no use for one, and it may lead anywhere. */
export function linksIn(root) {
  return readdirSync(root, { withFileTypes: true, recursive: true })
    .filter((entry) => entry.isSymbolicLink()).map((entry) => slashes(relative(root, join(entry.parentPath, entry.name)))).sort();
}

/** Where conversions wait for the next build: not in node_modules, which npm ci empties. MEDIA_BUILD_CACHE moves them. */
export function cacheFolder(root, name) {
  return join(process.env.MEDIA_BUILD_CACHE || join(root, ".cache"), name);
}

export function readCache(file, salt) {
  try {
    const cache = JSON.parse(readFileSync(file, "utf8"));
    if (cache.salt === salt && cache.entries && typeof cache.entries === "object") return cache.entries;
  } catch { /* missing or unreadable: everything is converted again */ }
  return {};
}

/** Keeps conversions for the next build. A file that cannot be written costs time then, never the presets now. */
export async function writeCache(file, salt, entries, logger) {
  const temporary = `${file}.${process.pid}.tmp`;
  try {
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(temporary, JSON.stringify({ salt, entries }));
    for (let attempt = 1; ; attempt += 1) {
      try {
        renameSync(temporary, file);
        return;
      } catch (error) {
        // Windows: a virus scanner or the search index may hold the old file for a moment.
        if (attempt === 5) throw error;
        await delay(100);
      }
    }
  } catch (error) {
    rmSync(temporary, { force: true });
    logger.warn(`Conversions not kept for the next build: ${reason(error)}`);
  }
}

/** A list for whoever builds (failed.txt), empty when there is nothing to say: an old one must not outlive its cause. */
export function writeList(file, lines, logger) {
  try {
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, lines.length ? `${lines.join("\n")}\n` : "");
  } catch (error) {
    logger.warn(`${file} not written: ${reason(error)}`);
  }
}

export const strictBuild = () => process.env.MEDIA_BUILD_STRICT === "1";

/**
 * Says which packs lost more than a twentieth of their presets. With MEDIA_BUILD_STRICT=1 a pack
 * that lost all of them stops the build. `packs`: { name, total, converted }.
 */
export function reportPacks(kind, packs, list, logger) {
  const empty = packs.filter((pack) => pack.total > 0 && pack.converted === 0);
  if (empty.length && strictBuild()) {
    throw new Error(`${kind}: not one preset of ${empty.map((pack) => pack.name).join(", ")} could be used, see ${list}`);
  }
  for (const { name, total, converted } of packs) {
    if (total - converted > total * 0.05) logger.warn(`${kind}: ${name} has ${converted} of its ${total} presets, see ${list}`);
  }
}

/**
 * Converts `jobs` (`{ key, … }`) in worker threads running `converter`, one at a time each: a file
 * that crashes it, or keeps it longer than `timeout`, costs that file alone, and a new worker takes
 * over the rest. A worker answers `{ key, … }`; what the tool itself failed at comes back as
 * `{ key, error, transient: true }` and is to be tried again by the next build.
 */
export function convertInWorkers({ converter, jobs, onResult, workers = Math.max(1, Math.min(availableParallelism() - 1, 8)), timeout = 20_000 }) {
  return new Promise((resolve) => {
    let next = 0;
    let running = 0;
    let stalls = 0;
    let answered = false;
    let lastError = "";
    const fail = (job, why) => onResult({ key: job.key, error: `${why}${lastError ? `: ${lastError}` : ""}`, transient: true });
    const finish = () => {
      if (running > 0) return;
      for (; next < jobs.length; next += 1) fail(jobs[next], "converter unavailable");
      resolve();
    };
    const start = () => {
      running += 1;
      let current = null;
      let converted = 0;
      let online = false;
      let timer;
      const worker = new Worker(converter, { workerData: { task: "convert" } });
      const watch = () => {
        clearTimeout(timer);
        if (!online || !current) return;
        timer = setTimeout(() => {
          onResult({ key: current.key, error: "converter timed out", transient: true });
          current = null;
          // A converter that has answered before works: it was this file.
          if (answered) converted += 1;
          void worker.terminate();
        }, timeout);
      };
      const feed = () => {
        current = jobs[next] ?? null;
        if (current) next += 1;
        worker.postMessage(current ?? { done: true });
        watch();
      };
      worker.on("online", () => {
        online = true;
        watch();
      });
      worker.on("message", (message) => {
        if (message.key !== current?.key) return;
        converted += 1;
        stalls = 0;
        answered = true;
        onResult(message);
        feed();
      });
      worker.on("error", (error) => {
        lastError = reason(error);
      });
      worker.on("exit", () => {
        clearTimeout(timer);
        running -= 1;
        if (current) fail(current, "converter stopped");
        if (converted === 0) stalls += 1;
        if (next < jobs.length && stalls < 3) start();
        else finish();
      });
      feed();
    };
    const count = Math.min(workers, jobs.length);
    if (count === 0) resolve();
    for (let index = 0; index < count; index += 1) start();
  });
}

/** Writes `files` (name → text, bytes, or `{ path }` of a file to copy) beside the bundle, where Vite's report does not list thousands of them. */
export function writeFiles(output, files) {
  const directory = output.dir ?? dirname(output.file ?? "");
  for (const [name, source] of files) {
    const target = join(directory, name);
    mkdirSync(dirname(target), { recursive: true });
    if (source.path) copyFileSync(source.path, target);
    else writeFileSync(target, source);
  }
}
