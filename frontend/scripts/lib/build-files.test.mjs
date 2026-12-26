import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import { cacheFolder, convertInWorkers, inside, linksIn, listFiles, readCache, reportPacks, writeCache, writeFiles } from "./build-files.mjs";

function folder(t, files = {}) {
  const root = mkdtempSync(join(tmpdir(), "build-files-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  for (const [path, text] of Object.entries(files)) {
    mkdirSync(join(root, path, ".."), { recursive: true });
    writeFileSync(join(root, path), text);
  }
  return root;
}

const listening = () => {
  const said = [];
  return { said, info: (text) => said.push(text), warn: (text) => said.push(`! ${text}`) };
};

test("a pack's files are listed folder by folder; links are named, not followed", (t) => {
  const root = folder(t, { "pack/b/two.avs": "", "pack/a.avs": "", "pack/c.avs": "", "pack/.git/x.avs": "", "secret/family.png": "" });
  symlinkSync(join(root, "secret"), join(root, "pack", "b", "elsewhere"), "junction");
  symlinkSync(join(root, "gone"), join(root, "pack", "nowhere"), "junction");
  const left = [];
  assert.deepEqual(listFiles(join(root, "pack"), { left }).map(({ name }) => name), ["a.avs", "two.avs", "c.avs"]);
  assert.deepEqual(left, ["b/elsewhere: a link, not followed", "nowhere: a link, not followed"]);
  assert.deepEqual(linksIn(join(root, "pack")), ["b/elsewhere", "nowhere"]);
  assert.deepEqual(linksIn(join(root, "secret")), []);
});

test("a name from a pack may lead into its folders, not out of the pack", () => {
  const root = join(tmpdir(), "pack");
  for (const name of ["a.frag", "textures/x.png", "a/../b.frag", "..a.frag"]) assert.ok(inside(root, join(root, name)), name);
  for (const name of ["../config.toml", "../../x", "a/../../x", ".."]) assert.ok(!inside(root, join(root, name)), name);
});

test("conversions are kept outside node_modules, or where MEDIA_BUILD_CACHE says", (t) => {
  t.after(() => delete process.env.MEDIA_BUILD_CACHE);
  delete process.env.MEDIA_BUILD_CACHE;
  assert.equal(cacheFolder(join("site", "frontend"), "packs"), join("site", "frontend", ".cache", "packs"));
  process.env.MEDIA_BUILD_CACHE = join("var", "cache");
  assert.equal(cacheFolder("anywhere", "packs"), join("var", "cache", "packs"));
});

test("conversions that cannot be kept are a warning, nothing more", async (t) => {
  const root = folder(t);
  const file = join(root, "cache", "mine.json");
  const logger = listening();
  await writeCache(file, "salt", { a: { preset: 1 } }, logger);
  assert.deepEqual(readCache(file, "salt"), { a: { preset: 1 } });
  assert.deepEqual(readCache(file, "another"), {});
  rmSync(file);
  mkdirSync(join(file, "in-the-way"), { recursive: true });
  await writeCache(file, "salt", { a: { preset: 1 } }, logger);
  assert.equal(logger.said.length, 1);
  assert.match(logger.said[0], /^! Conversions not kept for the next build: /);
  assert.deepEqual(readdirSync(join(root, "cache")), ["mine.json"], "nothing half-written stays");
});

const CONVERTER = `import { parentPort } from "node:worker_threads";
parentPort.on("message", (job) => {
  if (job.done) process.exit(0);
  if (job.does === "crash") throw new Error("boom");
  if (job.does === "hang") for (;;);
  parentPort.postMessage(job.does === "refuse" ? { key: job.key, error: "no preset" } : { key: job.key, preset: { of: job.key } });
});`;

test("a file that crashes the converter or keeps it for ever costs that file alone", { timeout: 60_000 }, async (t) => {
  const root = folder(t, { "converter.mjs": CONVERTER });
  const results = new Map();
  const jobs = ["ok", "crash", "ok", "hang", "refuse", "ok", "hang", "ok", "ok"].map((does, index) => ({ key: `${does}${index}`, does }));
  await convertInWorkers({ converter: join(root, "converter.mjs"), jobs, workers: 2, timeout: 3000, onResult: (result) => results.set(result.key, result) });
  assert.equal(results.size, jobs.length);
  for (const { key, does } of jobs) {
    const { preset, error, transient } = results.get(key);
    if (does === "ok") assert.deepEqual(preset, { of: key });
    else if (does === "refuse") assert.deepEqual([error, transient], ["no preset", undefined]);
    else assert.deepEqual([error, transient], [does === "crash" ? "converter stopped: boom" : "converter timed out", true]);
  }
});

test("a converter that never starts is given up, and every file is to be tried again", { timeout: 60_000 }, async (t) => {
  const root = folder(t, { "converter.mjs": "throw new Error('no such package');" });
  const results = [];
  await convertInWorkers({ converter: join(root, "converter.mjs"), jobs: Array.from({ length: 20 }, (_, key) => ({ key })), workers: 1, onResult: (result) => results.push(result) });
  assert.equal(results.length, 20);
  assert.ok(results.every(({ transient, error }) => transient && /no such package/.test(error)));
});

test("a pack that lost presets is named; one that lost all stops a strict build", (t) => {
  t.after(() => delete process.env.MEDIA_BUILD_STRICT);
  delete process.env.MEDIA_BUILD_STRICT;
  const packs = [{ name: "whole", total: 100, converted: 95 }, { name: "holed", total: 100, converted: 94 }, { name: "gone", total: 3, converted: 0 }, { name: "bare", total: 0, converted: 0 }];
  const logger = listening();
  reportPacks("AVS", packs, "failed.txt", logger);
  assert.deepEqual(logger.said, ["! AVS: holed has 94 of its 100 presets, see failed.txt", "! AVS: gone has 0 of its 3 presets, see failed.txt"]);
  process.env.MEDIA_BUILD_STRICT = "1";
  assert.throws(() => reportPacks("AVS", packs, "failed.txt", logger), /not one preset of gone could be used/);
  assert.doesNotThrow(() => reportPacks("AVS", packs.slice(0, 2), "failed.txt", logger));
});

test("text, bytes and files to copy land beside the bundle", (t) => {
  const root = folder(t, { "from/picture.png": "pixels" });
  writeFiles({ dir: join(root, "out") }, new Map([["a/index.json", "{}"], ["a/b.bin", Buffer.from([1])], ["c/p.png", { path: join(root, "from", "picture.png") }]]));
  assert.equal(readFileSync(join(root, "out", "a", "index.json"), "utf8"), "{}");
  assert.equal(readFileSync(join(root, "out", "c", "p.png"), "utf8"), "pixels");
  assert.ok(existsSync(join(root, "out", "a", "b.bin")));
});
