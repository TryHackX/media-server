import assert from "node:assert/strict";
import test from "node:test";

import { clock } from "../../../../../scripts/test-fakes.mjs";
import { stub } from "../../../../../scripts/test-hooks.mjs";

stub("virtual:avs-presets", {
  default: null,
  resources: "/assets/avs/resources/",
  images: [["avsres_texer_circle_heavyblur_21x21.bmp", "0123456789"], ["Raz sonic #1.bmp", "abcdef0123"], ["constructor", "9999999999"]]
});
const asked: string[] = [];
type Picture = { onload: (() => void) | null; onerror: (() => void) | null };
const pictures: Picture[] = [];
Object.assign(globalThis, {
  Image: class {
    onload = null;
    onerror = null;
    set src(url: string) {
      asked.push(url);
      pictures.push(this);
    }
  }
});
const { default: ResourceManager } = await import("./ResourceManager.ts");
const { default: builtinPack } = await import("./builtinResourcePack.ts");

const address = (name: string, own?: Record<string, string>): string => {
  const manager = new ResourceManager(builtinPack);
  if (own) manager.registerUri(own);
  const before = asked.length;
  manager.getImage(name, () => undefined);
  assert.equal(asked.length, before + 1, name);
  return asked.at(-1)!;
};

test("a bitmap is fetched from the address the build gave it, whatever the case of its name", () => {
  assert.equal(address("Raz sonic #1.bmp"), "/assets/avs/resources/abcdef0123/Raz%20sonic%20%231.bmp");
  assert.equal(address("RAZ SONIC #1.BMP"), "/assets/avs/resources/abcdef0123/Raz%20sonic%20%231.bmp");
  assert.equal(address("Raz sonic #1.bmp", { "Raz sonic #1.bmp": "/own/copy.bmp" }), "/own/copy.bmp");
});

test("a bitmap no pack has is drawn as a soft dot", () => {
  const dot = "/assets/avs/resources/0123456789/avsres_texer_circle_heavyblur_21x21.bmp";
  assert.equal(address("gone.bmp"), dot);
  assert.equal(address("toString"), dot);
  const manager = new ResourceManager(builtinPack);
  assert.deepEqual(["raz sonic #1.bmp", "gone.bmp", "toString"].map((name) => manager.hasImage(name)), [true, false, false], "an effect can ask first");
});

test("a bitmap that never comes does not hold the preset for ever", async () => {
  const manager = new ResourceManager(builtinPack);
  let given = false;
  manager.getImage("Raz sonic #1.bmp", () => { given = true; });
  await clock.pass(10_000, 1000);
  assert.equal(manager.ready, false);
  await clock.pass(15_000, 1000);
  assert.deepEqual([manager.ready, given], [true, false]);
});

test("a bitmap several effects want is fetched once, and each of them gets it", () => {
  const manager = new ResourceManager(builtinPack);
  const given: string[] = [];
  let ready = 0;
  manager.on("ready", () => { ready += 1; });
  const before = asked.length;
  for (const effect of ["a", "b", "c"]) {
    manager.getImage("Raz sonic #1.bmp", () => {
      given.push(effect);
      if (effect === "a") throw new Error("this one cannot use it");
    });
  }
  assert.deepEqual([asked.length - before, manager.ready], [1, false]);
  pictures.at(-1)!.onload!();
  assert.deepEqual([given, manager.ready, ready], [["a", "b", "c"], true, 1]);
  manager.getImage("Raz sonic #1.bmp", () => given.push("later"));
  assert.deepEqual([given.at(-1), asked.length - before, manager.ready], ["later", 1, true]);
});

test("the bitmaps of the preset before neither start the next one early nor come to effects that are gone", () => {
  const manager = new ResourceManager(builtinPack);
  const given: string[] = [];
  for (const effect of ["a", "b", "c"]) manager.getImage("Raz sonic #1.bmp", () => given.push(effect));
  const late = pictures.at(-1)!;
  manager.clear(["Raz sonic #1.bmp"]);
  manager.getImage("other.bmp", () => given.push("next"));
  assert.deepEqual([late.onload, manager.ready], [null, false]);
  pictures.at(-1)!.onerror!();
  assert.deepEqual([given, manager.ready], [[], true], "one that fails holds nobody up either");
});

test("a film's page is not kept once it is on the graphics card", () => {
  const manager = new ResourceManager(builtinPack);
  const before = asked.length;
  let given = 0;
  for (const _ of [1, 2]) {
    manager.getImage("Raz sonic #1.bmp", () => { given += 1; }, false);
    pictures.at(-1)!.onload!();
  }
  assert.deepEqual([given, asked.length - before, manager.ready], [2, 2, true]);
});
