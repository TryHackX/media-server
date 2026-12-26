import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { canvases, card, clock, type FakeCanvas, FakeNode, forget, settled, voltvizFrame } from "../../../scripts/test-fakes.mjs";

const { voltvizCatalog } = await import("./voltviz/catalog.ts");
const scene = async (name: string) => (await import(`./voltviz/visualizers/impl/${name}.ts`)).default;

/** The adapter's ratio for a 4K panel: a picture of 1440p at most. */
const LARGE = { width: 3840, height: 2160, dpr: Math.sqrt((2560 * 1440) / (3840 * 2160)) };
const TRACK = { title: "A Title", artist: "Somebody", artwork_url: null };
const settings = { sensitivity: 1, scale: 1, speed: 1, hueShift: 0 };

beforeEach(() => {
  forget();
  canvases.length = 0;
  card.slow = () => false;
});

/** A scene that is told the sound's loudness; `counted` tells what its canvases were asked for in the last frame. */
async function play(factory: (context: never) => unknown, { width, height, dpr } = { width: 1280, height: 720, dpr: 1 }) {
  const container = new FakeNode();
  type Instance = { resize?(width: number, height: number, dpr: number): void; frame(input: never): void; dispose(): void };
  let made: Instance | null = null;
  const starting = Promise.resolve(factory({ container, width, height, dpr, settings, metadata: TRACK, gpuBackend: "webgl" } as never)).then((it) => { made = it as Instance; });
  for (let turn = 0; turn < 500 && !made; turn += 1) await clock.pass(5, 5);
  const instance = made ?? assert.fail("never started");
  await starting;
  instance.resize?.(width, height, dpr);
  await settled();
  const calls = new Map<string, number>();
  const watched = new Set<unknown>();
  const watch = (): void => {
    for (const canvas of canvases) {
      const context = canvas.getContext("2d") as unknown as Record<string, unknown> | null;
      if (!context || watched.has(context)) continue;
      watched.add(context);
      for (const name of ["drawImage", "ellipse", "stroke", "fill", "fillText", "fillRect", "lineTo"]) {
        context[name] = () => { calls.set(name, (calls.get(name) ?? 0) + 1); };
      }
      let blur = 0;
      Object.defineProperty(context, "shadowBlur", {
        configurable: true,
        get: () => blur,
        set: (value: number) => {
          blur = value;
          if (value > 0) calls.set("blur", (calls.get("blur") ?? 0) + 1);
        }
      });
    }
  };
  const onCard = (): number => canvases.reduce((sum, { gl }) => sum + (gl?.state.draws ?? 0), 0);
  let before = onCard();
  let time = 0;
  return {
    container, instance,
    counted: (name: string): number => calls.get(name) ?? 0,
    /** What the last frame drew, on canvases and on the graphics card. */
    drawn: (): number => [...calls.values()].reduce((sum, count) => sum + count, 0) + onCard() - before,
    frame(level: number, dt = 1 / 60): void {
      watch();
      calls.clear();
      before = onCard();
      time += dt;
      const spectrum = ({ fftSize = 2048 } = {}): Uint8Array => new Uint8Array(fftSize / 2).fill(level);
      instance.frame({ audio: voltvizFrame({ spectrum }), settings, metadata: TRACK, time, dt, width, height, dpr } as never);
    }
  };
}

test("every scene draws, and on a 4K screen none paints more than a 1440p picture", async () => {
  // Your Logo is on the list only where the owner has put logos.
  const all = [...voltvizCatalog, { id: "yourlogo", load: () => import("./voltviz/visualizers/impl/YourLogo.ts") }];
  for (const { id, load } of all) {
    const { container, drawn, frame, instance } = await play((await load()).default as never, LARGE);
    (instance as { api?: { loadPaths?(paths: object[]): void } }).api?.loadPaths?.([{ path: [[-1, -1], [1, -1], [1, 1], [-1, -1]], colorHex: null }]);
    // One that shows a picture has to have it first.
    for (let turn = 0; turn < 60 && !drawn(); turn += 1) {
      await clock.pass(16, 16);
      frame(200);
    }
    assert.ok(drawn() > 0, `${id} drew nothing`);
    const areas = (container.querySelectorAll("canvas") as unknown as FakeCanvas[]).map(({ width, height }) => width * height);
    assert.ok(areas.length > 0 && Math.max(...areas) <= 2560 * 1440 * 1.01, `${id}: ${Math.max(...areas)} pixels`);
    instance.dispose();
  }
});

test("light around notes, bars and letters is not blurred for each of them", async () => {
  const { spectrumVisualizers } = await import("./spectrum.ts");
  for (const name of ["SheetMusic", "Tunnel", "Razor1911", "DutchGrid", "BackgroundImageSendspin"]) {
    const { counted, frame } = await play(await scene(name));
    let most = 0;
    // The pictures of the light are made in the first frames; from then on they are there.
    for (let index = 0; index < 90; index += 1) {
      await clock.pass(17, 17);
      frame(230);
      if (index > 60) most = Math.max(most, counted("blur"));
    }
    assert.ok(counted("stroke") + counted("fill") + counted("drawImage") > 0 && most <= 2, `${name}: ${most} blurs in a frame`);
  }
  const snow = spectrumVisualizers.find(({ id }) => id === "snow-spectrum")!;
  const { counted, frame } = await play(({ container }: { container: FakeNode }) => {
    const canvas = document.createElement("canvas");
    container.append(canvas as never);
    const context = canvas.getContext("2d")!;
    return {
      resize: () => undefined, dispose: () => undefined,
      frame: ({ audio, time }: { audio: { spectrum(): Uint8Array; waveform(): Uint8Array }; time: number }) => snow.render({
        canvas, context, analyser: null, frequency: audio.spectrum(), waveform: audio.waveform(), sampleRate: 48_000, width: 1280, height: 720, time: time * 1000, delta: 17
      } as never)
    };
  });
  frame(200);
  frame(200);
  assert.ok(counted("drawImage") > 300 && counted("blur") === 0, `${counted("drawImage")} flakes, ${counted("blur")} blurs`);
});

test("on a slow machine Sheet Music does not drown in its own notes, nor Fluid Smoke in its puffs", async () => {
  const music = await play(await scene("SheetMusic"));
  let notes = 0;
  for (let index = 0; index < 900; index += 1) {
    // Two frames a second: the notes move by a tenth of a second at most, and come by the clock.
    await clock.pass(500, 500);
    music.frame(255, 0.1);
    notes = Math.max(notes, music.counted("ellipse") / 2);
  }
  assert.ok(notes > 30 && notes <= 300, `${notes} notes`);
  const smoke = await play(await scene("FluidSmoke"));
  let puffs = 0;
  for (let index = 0; index < 1200; index += 1) {
    smoke.frame(255);
    puffs = Math.max(puffs, smoke.counted("drawImage"));
  }
  assert.ok(puffs > 150 && puffs <= 400, `${puffs} puffs`);
});

test("Dutch Grid draws its map once for a window's size, and starts without looking for its towns", async () => {
  const started = performance.now();
  const grid = await play(await scene("DutchGrid"));
  grid.frame(40);
  const map = grid.counted("lineTo");
  assert.ok(map > 2000, `${map} lines of the map`);
  grid.frame(40);
  assert.ok(grid.counted("lineTo") < 50, `${grid.counted("lineTo")} lines in the next frame`);
  grid.instance.resize!(800, 600, 2);
  grid.frame(40);
  assert.ok(grid.counted("lineTo") > 2000, "drawn again for another size");
  const still = canvases.filter(({ width, height }) => width === 1600 && height === 1200);
  assert.equal(still.length, 2, "the map is as sharp as the screen");
  assert.ok(performance.now() - started < 4000);
});

test("Aurum Leaf bends its lines on the graphics card: a frame sends it no points", async () => {
  const leaf = await play(await scene("AurumLeaf"));
  for (let index = 0; index < 3; index += 1) leaf.frame(200);
  const gl = canvases.find((canvas) => canvas.gl)!.gl!;
  let sent = 0;
  gl.bufferData = gl.bufferSubData = () => { sent += 1; };
  const { draws } = gl.state;
  leaf.frame(200);
  assert.deepEqual([sent, gl.state.draws > draws], [0, true]);
});

test("a scene waits for its shaders without holding the page, then starts", async () => {
  for (const name of ["LaserShow", "TrailsStream", "Pulsar"]) {
    canvases.length = 0;
    card.slow = () => true;
    let started = false;
    const starting = play(await scene(name)).then((playing) => { started = true; return playing; });
    await settled();
    const { gl } = canvases.find((canvas) => canvas.gl)!;
    const { getProgramParameter } = gl!;
    let asked = 0;
    gl!.getProgramParameter = (program: never, what: number) => {
      if (what !== 0x91b1) asked += 1;
      return getProgramParameter(program, what);
    };
    await clock.pass(300, 10);
    assert.deepEqual([started, asked], [false, 0], `${name}: nothing that makes the page wait is asked`);
    card.slow = () => false;
    await clock.pass(50, 10);
    (await starting).frame(200);
  }
});
