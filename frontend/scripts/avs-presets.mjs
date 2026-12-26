/**
 * Winamp AVS presets, for an owner who has some.
 *
 * Preset packs are the work of their authors and come with no licence that
 * would let a public repository carry them, so — like Font Awesome Pro — they
 * live in `frontend/vendor/avs-presets/` (git-ignored) and only on the server
 * that uses them. Without the folder the build has only the packs of the repository
 * itself (ownPacks below).
 *
 * Every folder there is a pack, as MilkDrop's packs are (milkdrop-presets.mjs):
 * an author's folder from the VISBOT archive holding their packs
 * (`<author>/<pack>/…`), or one pack on its own (AVSociety's). Its first level of
 * folders are the categories the panel offers, deeper ones the headings of its
 * list.
 *
 * Each `.avs` file is converted by avs-convert.mjs into the JSON webvs reads —
 * once: results are kept in .cache/avs-presets by the file's content, so a
 * rebuild converts only what is new or changed. Thirteen thousand presets must
 * not reach a browser at once, so the build writes one index (every pack's
 * presets by category and group) and chunks of a few dozen presets, fetched when
 * one of them is about to play.
 *
 * A preset keeps the name it always had — its file name, then the folders it
 * sits in after a dash ("Name — Anthology / 01 - Mirror Us CD1"), because two
 * packs may well share a title; favourites and the remembered choice store it.
 */
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { basename, dirname, isAbsolute, join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

import {
  cacheFolder, convertInWorkers, hash, inside, listFiles, readCache, reason, reportPacks, slashes, slug, strictBuild, writeCache, writeFiles, writeList
} from "./lib/build-files.mjs";
import { packAssets } from "./milkdrop-presets.mjs";

const VIRTUAL_ID = "virtual:avs-presets";
const RESOLVED_ID = `\0${VIRTUAL_ID}`;
/** Bumped by hand when the cached form changes in a way the converter's sources do not show. */
const CACHE_FORMAT = 2;
const CONVERTER = fileURLToPath(new URL("./avs-convert.mjs", import.meta.url));
const WEBVSC = fileURLToPath(new URL("./webvsc/", import.meta.url));
/** A chunk: a few dozen presets of one folder, at most this many bytes (a preset larger alone). */
export const CHUNK_LIMITS = { maxBytes: 192 * 1024, maxPresets: 40 };
const IMAGE = /\.(bmp|png|jpe?g|gif)$/i;

export function findPresets(directory, left = []) {
  // Hidden folders and files (.git, .DS_Store) are no presets, but a preset's name may start
  // with dots: "... and what become.avs" (Tonic — B&W Power).
  const hidden = (entry) => entry.name.startsWith(".") && (entry.isDirectory() || !/\.avs$/i.test(entry.name));
  return listFiles(directory, { left, hidden }).filter(({ name }) => /\.avs$/i.test(name)).map(({ path }) => path).sort();
}

/** The images in `directory`, `{ name, path }`, folder by folder. */
export function findAllImages(directory, left = []) {
  return existsSync(directory) ? listFiles(directory, { left }).filter(({ name }) => IMAGE.test(name)).map(({ name, path }) => ({ name, path })) : [];
}

/**
 * The bitmaps presets name (Texer, Texer II and Picture; AVS looked them up by name in its one
 * folder): webvs's own (`builtin`), then those that came with the packs (`all`), the first of each
 * name. `list` has them as `[name, digest]`, each served as `resources/<digest>/<name>`: a changed
 * picture gets a new address, because browsers keep these files for a year.
 *
 * Two packs may use a name for different pictures. A preset takes the copy nearest to it — its own
 * folder, then the ones above — and where that is not the shared one, `uris(file, preset)` tells
 * where its copy is (`resources.uris`, which webvs's ResourceManager reads before the shared names);
 * null when it needs nothing of its own. `served` maps every address used to its file.
 */
export function packImages(builtin, all, prefix, base, left = []) {
  const byName = new Map();
  const add = (image, own) => {
    let digest;
    try {
      digest = hash(readFileSync(image.path)).slice(0, 10);
    } catch (error) {
      left.push(`${slashes(image.path)}: ${reason(error)}`);
      return;
    }
    const key = image.name.toLowerCase();
    if (!byName.has(key)) byName.set(key, []);
    byName.get(key).push({ ...image, digest, own });
  };
  for (const image of builtin) add(image, false);
  for (const image of all) add(image, true);
  const served = new Map();
  const serve = (copy) => {
    served.set(`${prefix}resources/${copy.digest}/${copy.name}`, { path: copy.path });
    return `${base}${prefix}resources/${copy.digest}/${encodeURIComponent(copy.name)}`;
  };
  const list = [...byName.values()].map(([shared]) => {
    serve(shared);
    return [shared.name, shared.digest];
  });
  const clashes = new Map([...byName].filter(([, copies]) => new Set(copies.map((copy) => copy.digest)).size > 1));
  const uris = (file, preset) => {
    if (clashes.size === 0) return null;
    const names = new Map();
    const walk = (value) => {
      if (typeof value === "string") {
        const key = value.toLowerCase();
        if (clashes.has(key)) names.set(value, key);
      } else if (value && typeof value === "object") {
        for (const item of Object.values(value)) walk(item);
      }
    };
    walk(preset.components);
    let result = null;
    for (const [written, key] of names) {
      const copies = clashes.get(key);
      // The nearest copy: the longest folder of the preset's path that holds one.
      let nearest = null;
      for (const copy of copies) {
        const folder = dirname(copy.path);
        if (!copy.own || !file.startsWith(folder + sep)) continue;
        if (!nearest || folder.length > dirname(nearest.path).length) nearest = copy;
      }
      if (!nearest || nearest.digest === copies[0].digest) continue;
      result ??= {};
      result[written] = serve(nearest);
    }
    return result;
  };
  return { list, served, uris };
}

/**
 * The AVI clips of the packs (Render / AVI played `g_path\name`): frame atlases made from the
 * packs' .avi files in a folder mirroring vendor/avs-presets — `<name>.json` and its WebP pages.
 * `{ name, folder, meta, pages: [path] }`.
 */
export function findVideos(directory, left = []) {
  if (!directory || !existsSync(directory)) return [];
  const found = [];
  for (const { name, folder, path } of listFiles(directory, { left, hidden: () => false })) {
    if (!/\.avi\.json$/i.test(name)) continue;
    try {
      const meta = JSON.parse(readFileSync(path, "utf8"));
      const pages = (meta.pages ?? []).map((page) => join(folder, page));
      if (!pages.every((page) => inside(directory, page))) left.push(`${slashes(relative(directory, path))}: its pictures lie outside the pack`);
      else if (pages.length && pages.every((page) => existsSync(page))) found.push({ name: meta.file ?? name.slice(0, -5), folder, meta, pages });
    } catch {
      // not a clip's map
    }
  }
  return found;
}

/**
 * Each AVI effect's clip: the copy of its file name nearest the preset (its pack's own, as the
 * pack's installer put it into the AVS folder), else any copy. Returns the preset with `video`
 * set on its AVI effects (a copy; null when nothing changed), the pages to serve and the names
 * no pack carried.
 */
export function videoResolver(videos, presetsDirectory, videosDirectory, prefix, base) {
  const byName = new Map();
  for (const video of videos) {
    const key = video.name.toLowerCase();
    if (!byName.has(key)) byName.set(key, []);
    byName.get(key).push({ ...video, relative: relative(videosDirectory, video.folder) });
  }
  const served = new Map();
  const missing = new Map();
  const pageUrl = (page) => {
    const digest = hash(readFileSync(page)).slice(0, 10);
    served.set(`${prefix}videos/${digest}/${basename(page)}`, { path: page });
    return `${base}${prefix}videos/${digest}/${encodeURIComponent(basename(page))}`;
  };
  const resolve = (file, preset) => {
    const folder = relative(presetsDirectory, dirname(file));
    let changed = false;
    const walk = (components) => (components ?? []).map((component) => {
      if (!component || typeof component !== "object") return component;
      let next = component;
      if (component.type === "AVI" && typeof component.file === "string" && component.file) {
        const name = component.file.split(/[\\/]/).pop().toLowerCase();
        const copies = byName.get(name) ?? [];
        let nearest = null;
        for (const copy of copies) {
          if (!(folder === copy.relative || folder.startsWith(copy.relative + sep))) continue;
          if (!nearest || copy.relative.length > nearest.relative.length) nearest = copy;
        }
        nearest ??= copies[0] ?? null;
        if (nearest) {
          const { width, height, length, cols, rows, map } = nearest.meta;
          next = { ...component, video: { pages: nearest.pages.map(pageUrl), width, height, length, cols, rows, map } };
          changed = true;
        } else {
          missing.set(name, (missing.get(name) ?? 0) + 1);
        }
      }
      if (Array.isArray(component.components)) {
        const inner = walk(component.components);
        if (inner !== component.components) {
          next = next === component ? { ...component } : next;
          next.components = inner;
        }
      }
      return next;
    });
    const components = walk(preset.components);
    return changed ? { ...preset, components } : null;
  };
  return { resolve, served, missing };
}

const AVS_FOLDER = new URL("../src/shared/visualizations/avs/", import.meta.url);

/**
 * The packs of the repository itself, which every build has: "Starter", made for this project, and mscopes' own
 * presets (GarAlex/mscopes, BSD-3), converted by hand from its core/effects/Presets.cpp into the JSON webvs reads.
 */
function ownPacks(converted) {
  const read = (file) => JSON.parse(readFileSync(new URL(file, AVS_FOLDER), "utf8"));
  const pack = (id, name, source) => ({
    id, name,
    presets: Object.entries(source).map(([title, { category = "", ...preset }]) => {
      const entry = { name: title, category, group: "", folder: category };
      converted.set(entry, preset);
      return entry;
    })
  });
  return [pack("starter", "Starter", read("starter.json").presets), pack("mscopes", "mscopes", read("webvs/mscopes/presets.json"))];
}

/**
 * What a preset is called: its name, then its pack and folders after a dash — the name presets
 * always had (shared/visualizations/avs/packs.ts says it the same way).
 */
export function presetId(name, pack, folder = "") {
  const where = [pack, ...folder.split("/")].filter(Boolean).join(" / ");
  return where ? `${name} — ${where}` : name;
}

/**
 * The packs in `directory`: each top-level folder, its presets placed in a category (the
 * first folder below it — an author's pack) and group (the folders below that, joined with
 * " / "). `folder` is where the file is, below the pack, and stays part of its name.
 */
export function findAvsPacks(directory, left = []) {
  if (!existsSync(directory)) return [];
  const packs = [];
  const taken = new Set(["starter", "mscopes"]);
  const folders = readdirSync(directory, { withFileTypes: true }).filter((entry) => entry.isDirectory() && !entry.name.startsWith("."));
  for (const folder of folders.map((entry) => entry.name).sort()) {
    const root = join(directory, folder);
    const passed = [];
    const files = findPresets(root, passed);
    left.push(...passed.map((line) => `${folder}/${line}`));
    if (files.length === 0) continue;
    let id = slug(folder) || `pack-${packs.length + 1}`;
    for (let suffix = 2; taken.has(id); suffix += 1) id = `${slug(folder) || "pack"}-${suffix}`;
    taken.add(id);
    packs.push({
      id,
      name: folder,
      root,
      presets: files.map((file) => {
        const folders = relative(root, dirname(file)).split(sep).filter(Boolean);
        return {
          file,
          name: basename(file).replace(/\.avs$/i, ""),
          category: folders[0] ?? "",
          group: folders.slice(1).join(" / "),
          folder: folders.join("/")
        };
      })
    });
  }
  return packs;
}

/** Every source of the converter: a change there converts everything again. */
function converterSalt() {
  const sources = [CONVERTER, ...listFiles(WEBVSC).filter(({ name }) => name.endsWith(".js")).map(({ path }) => path)];
  return hash(`${CACHE_FORMAT}\n${sources.map((file) => readFileSync(file, "utf8")).join("\n")}`);
}

/**
 * Everything the plugin serves: the virtual module's value (`info` and `imageList`) and the
 * `files` beside the bundle: the index, the chunks, the images and the clips.
 */
export async function buildAvsPacks({
  directory, resourceDirectory, videoDirectory, cacheDirectory, prefix, base, logger, limits = CHUNK_LIMITS, workers, converter = CONVERTER, timeout
}) {
  const started = performance.now();
  const failures = [];
  const vendorPacks = findAvsPacks(directory, failures);
  const cacheFile = join(cacheDirectory, "presets.json");
  const salt = converterSalt();
  const cache = vendorPacks.length ? readCache(cacheFile, salt) : {};
  const keys = new Map();
  const results = new Map();
  const jobs = [];
  let fromCache = 0;
  for (const preset of vendorPacks.flatMap((pack) => pack.presets)) {
    let key;
    try {
      key = hash(readFileSync(preset.file));
    } catch (error) {
      failures.push(`${slashes(relative(directory, preset.file))}: ${reason(error)}`);
      continue;
    }
    keys.set(preset, key);
    if (cache[key]) fromCache += 1;
    if (results.has(key)) continue;
    results.set(key, cache[key]);
    if (!cache[key]) jobs.push({ key, path: preset.file, name: preset.name });
  }
  await convertInWorkers({
    converter, jobs, workers, timeout,
    onResult: ({ key, preset, error, transient }) => results.set(key, error === undefined ? preset : { error, ...(transient ? { transient } : {}) })
  });
  const kept = Object.fromEntries([...results].filter(([, result]) => !result.transient));
  if (vendorPacks.length && (jobs.length || Object.keys(cache).length !== results.size)) await writeCache(cacheFile, salt, kept, logger);

  const builtin = findAllImages(resourceDirectory, failures);
  const images = packImages(builtin, findAllImages(directory), prefix, base, failures);
  // The AVI effects' clips (vendor/avs-videos), the nearest copy of each name.
  const videos = videoResolver(findVideos(videoDirectory, failures), directory, videoDirectory ?? directory, prefix, base);
  const converted = new Map();
  const own = ownPacks(converted);
  let withImages = 0;
  let withVideo = 0;
  for (const [preset, key] of keys) {
    let value = results.get(key);
    if (value.error) {
      failures.push(`${slashes(relative(directory, preset.file))}: ${value.error}`);
      continue;
    }
    const uris = images.uris(preset.file, value);
    if (uris) {
      value = { ...value, resources: { uris } };
      withImages += 1;
    }
    const resolved = videos.resolve(preset.file, value);
    if (resolved) withVideo += 1;
    converted.set(preset, resolved ?? value);
  }
  const list = join(cacheDirectory, "failed.txt");
  writeList(list, failures.sort(), logger);
  reportPacks("AVS", vendorPacks.map((pack) => ({
    name: pack.name, total: pack.presets.length, converted: pack.presets.filter((preset) => converted.has(preset)).length
  })), list, logger);

  const files = new Map();
  const index = { packs: {} };
  const info = [];
  let count = 0;
  for (const pack of [...vendorPacks, ...own]) {
    const assets = packAssets(pack.presets, converted, `${prefix}${pack.id}/`, limits);
    if (assets.count === 0) continue;
    const packIndex = JSON.parse(assets.files.get(assets.indexName));
    assets.files.delete(assets.indexName);
    for (const [name, source] of assets.files) files.set(name, source);
    index.packs[pack.id] = { chunks: packIndex.chunks.map((chunk) => `${pack.id}/${chunk}`), groups: packIndex.groups };
    info.push({ id: pack.id, name: pack.name, count: assets.count, categories: assets.categories });
    count += assets.count;
  }
  const indexSource = JSON.stringify(index);
  const indexName = `${prefix}index-${hash(indexSource).slice(0, 12)}.json`;
  files.set(indexName, indexSource);
  const chunks = files.size - 1;
  const megabytes = (bytes) => (bytes / 1048576).toFixed(1);
  const sizeOf = (served) => megabytes([...served.values()].reduce((total, { path }) => total + statSync(path).size, 0));
  logger.info(`AVS: ${count} presets in ${info.length} packs — ${jobs.length} converted now, ${fromCache} from cache, `
    + `${((performance.now() - started) / 1000).toFixed(1)} s; index ${(indexSource.length / 1024).toFixed(0)} kB, `
    + `${chunks} chunks, ${megabytes([...files.values()].reduce((total, source) => total + source.length, 0))} MB; `
    + `${images.list.length} images, ${sizeOf(images.served)} MB`
    + (withImages ? ` (${images.served.size - images.list.length} more copies of a name another pack uses, for ${withImages} presets)` : "")
    + (withVideo ? `; AVI clips for ${withVideo} presets, ${videos.served.size} pages, ${sizeOf(videos.served)} MB` : "")
    + (videos.missing.size ? ` (not in any pack: ${[...videos.missing.keys()].sort().join(", ")})` : "")
    + (failures.length ? `; ${failures.length} left out, why: ${relative(process.cwd(), list)}` : ""));
  for (const served of [images.served, videos.served]) for (const [name, source] of served) files.set(name, source);
  return { info: { index: `${base}${indexName}`, count, packs: info }, files, imageList: images.list };
}

export function avsPresets(options) {
  let settings = null;
  let built = null;
  const prepare = () => {
    built ??= buildAvsPacks(settings).catch((error) => {
      if (strictBuild()) throw error;
      settings.logger.warn(`AVS: the packs were left out — ${reason(error)}`);
      return buildAvsPacks({ ...settings, directory: "", videoDirectory: null });
    });
    return built;
  };
  return {
    name: "tryhackx-avs-presets",
    configResolved(config) {
      const resolve = (path) => (isAbsolute(path) ? path : join(config.root, path));
      settings = {
        directory: resolve(options.directory),
        resourceDirectory: resolve(options.resources),
        videoDirectory: options.videos ? resolve(options.videos) : null,
        cacheDirectory: cacheFolder(config.root, "avs-presets"),
        prefix: `${config.build.assetsDir}/avs/`,
        base: config.base,
        logger: config.logger,
        limits: options.limits
      };
    },
    async buildStart() {
      await prepare();
    },
    resolveId(id) {
      return id === VIRTUAL_ID ? RESOLVED_ID : null;
    },
    async load(id) {
      if (id !== RESOLVED_ID) return null;
      const { info, imageList } = await prepare();
      return `export default ${JSON.stringify(info)};`
        + `\nexport const resources = ${JSON.stringify(`${settings.base}${settings.prefix}resources/`)};`
        + `\nexport const images = ${JSON.stringify(imageList)};`;
    },
    async writeBundle(output) {
      writeFiles(output, (await prepare()).files);
    }
  };
}
