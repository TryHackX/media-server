import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { askForCalm, FakeCanvas, FakeNode, forget, storage } from "../../../scripts/test-fakes.mjs";

let visits = 0;
beforeEach(() => { forget(); });

/** The page opened afresh. */
const visit = async () => await import(`./calm.ts?visit=${visits += 1}`) as typeof import("./calm");

test("the calm mode follows the system, at once, until the listener decides otherwise", async () => {
  const calm = await visit();
  let told = 0;
  calm.onCalmChange(() => { told += 1; });
  assert.equal(calm.calmMode(), false);
  askForCalm(true);
  assert.deepEqual([calm.calmMode(), told], [true, 1]);
  calm.setCalmMode(false);
  assert.deepEqual([calm.calmMode(), told], [false, 2]);
  assert.equal((await visit()).calmMode(), false, "and it is remembered");
});

test("switched back to what the system asks for, it follows the system again", async () => {
  const calm = await visit();
  calm.setCalmMode(true);
  calm.setCalmMode(false);
  assert.equal(storage.size, 0);
  askForCalm(true);
  assert.equal(calm.calmMode(), true);
});

// ---- the picture

/** A canvas of one pixel: what is drawn on it adds up as in a browser, in steps of an 8-bit colour unless `fine`. */
function onePixel(fine: boolean): void {
  FakeCanvas.prototype.getContext = function (this: FakeCanvas & { light?: number }) {
    const round = (value: number): number => (fine ? value : Math.round(value * 255) / 255);
    return {
      globalAlpha: 1,
      globalCompositeOperation: "source-over",
      getContextAttributes: () => ({ colorType: fine ? "float16" : "unorm8" }),
      fillRect: () => { this.light = round((this.light ?? 0) * (1 - contextOf(this).globalAlpha)); },
      drawImage: (source: { light: number }) => { this.light = round((this.light ?? 0) + round(source.light * contextOf(this).globalAlpha)); }
    };
  };
  const contexts = new WeakMap<object, { globalAlpha: number }>();
  const make = FakeCanvas.prototype.getContext;
  const contextOf = (canvas: object): { globalAlpha: number } => contexts.get(canvas)!;
  FakeCanvas.prototype.getContext = function (this: FakeCanvas) {
    if (!contexts.has(this)) contexts.set(this, make.call(this) as { globalAlpha: number });
    return contexts.get(this) as never;
  };
}

/** How often a second the light changes by a tenth and back: WCAG's flashes. */
function flashes(lights: readonly number[], seconds: number): number {
  let [low, high, direction, changes] = [1, 0, 0, 0];
  for (const value of lights) {
    const light = value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
    low = Math.min(low, light);
    high = Math.max(high, light);
    const up = direction <= 0 && light - low >= 0.1;
    if (!up && !(direction >= 0 && high - light >= 0.1)) continue;
    direction = up ? 1 : -1;
    changes += 1;
    low = high = light;
  }
  return changes / 2 / seconds;
}

/** What the calm picture shows of a canvas whose light changes in time, `rate` frames a second. */
async function calmOf(light: (seconds: number) => number, options: { fine?: boolean; rate?: number; seconds?: number } = {}): Promise<number[]> {
  const { fine = true, rate = 60, seconds = 6 } = options;
  const real = FakeCanvas.prototype.getContext;
  onePixel(fine);
  try {
    askForCalm(true);
    const { CalmPicture } = await import("./calm-picture.ts");
    const box = new FakeNode();
    const source = Object.assign(new FakeCanvas(), { light: 0 });
    box.append(source);
    const picture = new CalmPicture(box as never);
    const shown: number[] = [];
    for (let frame = 0; frame < seconds * rate; frame += 1) {
      source.light = light(frame / rate);
      picture.follow(1000 + frame * 1000 / rate);
      assert.equal(source.style.visibility, "hidden");
      shown.push((box.children[1] as unknown as { light: number }).light);
    }
    return shown;
  } finally {
    FakeCanvas.prototype.getContext = real;
  }
}

test("no strobe gets through the calm mode, whatever the screen's rate and the colours the browser keeps", async () => {
  for (const hertz of [3.5, 5, 8, 15]) {
    const strobe = (seconds: number): number => Number((seconds * hertz) % 1 < 0.5) * 0.9;
    assert.ok(flashes(Array.from({ length: 360 }, (_, frame) => strobe(frame / 60)), 6) > 3);
    for (const fine of [true, false]) {
      for (const rate of [30, 60, 144]) assert.ok(flashes(await calmOf(strobe, { fine, rate }), 6) <= 1, `${hertz} Hz, ${rate} frames, ${fine}`);
    }
  }
});

test("the calm picture comes to what it follows and leaves no ghost of what was there", async () => {
  for (const fine of [true, false]) {
    const shown = await calmOf((seconds) => (seconds < 2 ? 1 : 0.1), { fine, rate: 144 });
    assert.ok(shown[144]! > 0.97, "a bright one");
    assert.ok(Math.abs(shown.at(-1)! - 0.1) < 0.02, `${shown.at(-1)} after a dark one took its place`);
  }
});

test("switched off, the visualizer's own picture is back at once", async () => {
  askForCalm(true);
  const { CalmPicture } = await import("./calm-picture.ts");
  const box = new FakeNode();
  const source = new FakeCanvas();
  box.append(source);
  const picture = new CalmPicture(source as never);
  picture.follow(1000);
  assert.deepEqual([source.style.visibility, box.children.length], ["hidden", 2]);
  askForCalm(false);
  picture.follow(1016);
  assert.deepEqual([source.style.visibility, box.children.length], ["", 1]);
});
