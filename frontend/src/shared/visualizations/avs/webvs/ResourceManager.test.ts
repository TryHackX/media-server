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
Object.assign(globalThis, {
  Image: class {
    set src(url: string) {
      asked.push(url);
    }
  }
});
const { default: ResourceManager } = await import("./ResourceManager.ts");
const { default: builtinPack } = await import("./builtinResourcePack.ts");

const address = (name: string, own?: Record<string, string>): string => {
  const manager = new ResourceManager(builtinPack);
  if (own) manager.registerUri(own);
  manager.getImage(name, () => undefined);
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
