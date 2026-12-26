import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { rename } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, test } from "node:test";

import { buildBeside, takeItsPlace } from "./build.mjs";

const root = mkdtempSync(join(tmpdir(), "media-build-"));
after(() => rmSync(root, { recursive: true, force: true }));

function site(folder, files) {
  for (const [name, text] of Object.entries(files)) {
    mkdirSync(dirname(join(folder, name)), { recursive: true });
    writeFileSync(join(folder, name), text);
  }
}

const listed = (folder) => readdirSync(folder, { recursive: true, withFileTypes: true })
  .filter((entry) => entry.isFile()).map((entry) => join(entry.parentPath, entry.name).slice(folder.length + 1).replaceAll("\\", "/")).sort();

const OLD = { "index.html": "old", "assets/old-1.js": "1", "assets/packs/gone.json": "{}" };
const NEW = { "index.html": "new", "login/index.html": "login", "assets/new-2.js": "2" };

test("a build that fails half way leaves the site as it was", async () => {
  const target = join(root, "fails", "build");
  site(target, OLD);
  await assert.rejects(buildBeside(target, async (next) => { site(next, { "assets/new-2.js": "2" }); throw new Error("disk full"); }), /disk full/);
  await assert.rejects(buildBeside(target, async (next) => site(next, { "assets/new-2.js": "2" })), /no index\.html/);
  assert.deepEqual(listed(target), Object.keys(OLD).sort());
  assert.equal(readFileSync(join(target, "index.html"), "utf8"), "old");
  assert.deepEqual(readdirSync(dirname(target)), ["build"]);
});

test("a finished build takes the place of the old one, and nothing is left beside it", async () => {
  const target = join(root, "works", "build");
  await buildBeside(target, async (next) => site(next, OLD));
  await buildBeside(target, async (next) => site(next, NEW));
  assert.deepEqual(listed(target), Object.keys(NEW).sort());
  assert.deepEqual(readdirSync(dirname(target)), ["build"]);
});

test("a folder Windows will not move is filled in place: the pages last, the old files gone", async () => {
  const target = join(root, "held", "build");
  const next = `${target}.next`;
  site(target, OLD);
  site(next, NEW);
  await takeItsPlace(next, target, async (from, to) => {
    if (from === target) throw Object.assign(new Error("EPERM"), { code: "EPERM" });
    await rename(from, to);
  });
  assert.deepEqual(listed(target), Object.keys(NEW).sort());
  assert.equal(readFileSync(join(target, "index.html"), "utf8"), "new");
  assert.ok(!existsSync(join(target, "assets", "packs")) && !existsSync(next));
});

test("when the new folder cannot be moved in, the old one comes back", async () => {
  const target = join(root, "stuck", "build");
  const next = `${target}.next`;
  site(target, OLD);
  site(next, NEW);
  await assert.rejects(takeItsPlace(next, target, async (from, to) => {
    if (from === next) throw new Error("EBUSY");
    await rename(from, to);
  }), /EBUSY/);
  assert.equal(readFileSync(join(target, "index.html"), "utf8"), "old");
});
