import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { FakeCanvas, FakeNode, forget, settled, voltvizFrame } from "../../../scripts/test-fakes.mjs";

const THREE = await import("three");
const scene = async (name: string) => (await import(`./voltviz/visualizers/impl/${name}.ts`)).default;

beforeEach(() => { forget(); });

type Written = { text: string; left: number; right: number; y: number; size: number };
const TRACK = { title: "A Title of Some Seventy Letters, as Long as Those on Classical Records Are", artist: "Somebody & the Others", artwork_url: null };

/** A scene in a window of this size, with what it writes, fills and draws lines to, frame by frame. */
async function mount(name: string, width: number, height: number, dpr = 1) {
  const container = new FakeNode();
  const settings = { sensitivity: 1, scale: 1, speed: 1, hueShift: 0 };
  const instance = await (await scene(name))({ container, width, height, dpr, settings, metadata: TRACK } as never);
  instance.resize(width, height, dpr);
  const seen = { texts: [] as Written[], fills: [] as string[], points: [] as [number, number][] };
  for (const canvas of container.querySelectorAll("canvas") as unknown as FakeCanvas[]) {
    const context = canvas.getContext("2d") as unknown as Record<string, unknown> | null;
    if (!context) continue;
    const letter = (): number => Number(/([\d.]+)px/.exec(String(context.font ?? "10px"))![1]) * 0.6;
    context.measureText = (text: string) => ({ width: Array.from(text).length * letter() });
    let shown: [number, number] = [-Infinity, Infinity];
    let path = shown;
    const kept: [number, number][] = [];
    context.rect = (x: number, _y: number, wide: number) => { path = [x, x + wide]; };
    context.clip = () => { shown = path; };
    context.save = () => { kept.push(shown); };
    context.restore = () => { shown = kept.pop() ?? shown; };
    context.fillText = (text: string, x: number, y: number) => {
      const long = Array.from(text).length * letter();
      const left = context.textAlign === "center" ? x - long / 2 : context.textAlign === "right" ? x - long : x;
      seen.texts.push({ text, left: Math.max(left, shown[0]), right: Math.min(left + long, shown[1]), y, size: letter() / 0.6 });
    };
    context.fillRect = () => { seen.fills.push(String(context.fillStyle)); };
    context.moveTo = context.lineTo = (x: number, y: number) => { seen.points.push([x, y]); };
  }
  let time = 0;
  return {
    seen, instance,
    frame(audio: object = {}): void {
      for (const list of Object.values(seen)) list.length = 0;
      time += 1 / 60;
      instance.frame({ audio: voltvizFrame(audio), settings, metadata: TRACK, time, dt: 1 / 60, width, height, dpr } as never);
    }
  };
}
const loud = (level: number, bins = 1024) => ({ spectrum: () => new Uint8Array(bins).fill(level) });

/** Words over one another, or outside the window. */
function clashes(texts: Written[], width: number): string[] {
  const found = texts.filter(({ left, right }) => left < -1 || right > width + 1).map(({ text }) => `outside: ${text}`);
  for (const [at, one] of texts.entries()) {
    for (const other of texts.slice(at + 1)) {
      if (Math.abs(one.y - other.y) < Math.min(one.size, other.size) * 0.7 && one.left < other.right - 1 && other.left < one.right - 1) found.push(`${one.text} / ${other.text}`);
    }
  }
  return found;
}

test("MS Defrag has room for the beat's blocks for as long as it plays", async () => {
  const { seen, frame } = await mount("MsDefrag", 660, 420);
  const [EMPTY, WRITING] = ["rgb(0,0,99)", "rgb(255,255,26)"];
  const count = (colour: string): number => seen.fills.filter((each) => each === colour).length - 1;
  frame();
  // All but the background, the header and the legend.
  const cells = seen.fills.length - 9;
  let fewest = 1;
  let weakest = Infinity;
  for (let index = 0; index < 60 * 75; index += 1) {
    const beat = index % 30 === 0;
    const before = count(WRITING);
    frame({ spectrum: () => new Uint8Array(512).map((_, bin) => (bin < 128 ? 150 : 10)), beat: { ...voltvizFrame().beat, isBeat: beat, strength: beat ? 1 : 0, sinceBeat: (index % 30) / 60 } });
    // Only free blocks are written to: a yellow one still counts as free.
    fewest = Math.min(fewest, (count(EMPTY) + count(WRITING)) / cells);
    if (beat && index) weakest = Math.min(weakest, count(WRITING) - before);
  }
  assert.ok(cells > 300 && fewest > 0.2, `${fewest} of the ${cells} blocks free at the least`);
  assert.ok(weakest > 5, `${weakest} more yellow blocks on the weakest beat`);
});

test("words stay apart and inside the window on a phone and on a desktop", async () => {
  for (const name of ["MsDefrag", "RawAudio", "Sungalizer", "VinylSendspin"]) {
    for (const [width, height] of [[390, 760], [412, 915], [844, 390], [1280, 720]] as const) {
      const playing = await mount(name, width, height);
      await settled();
      playing.frame();
      playing.frame();
      assert.ok(playing.seen.texts.length, name);
      assert.deepEqual(clashes(playing.seen.texts, width), [], `${name}, ${width} × ${height}`);
      playing.instance.dispose();
    }
  }
});

test("the Sungalizer's five buttons are wide enough for their words on a phone", async () => {
  const playing = await mount("Sungalizer", 390, 760);
  playing.frame();
  const words = playing.seen.texts.filter(({ text }) => ["SPEC", "SPECTRUM", "DPTH", "DEPTH", "TRC", "TRACE", "SCP", "SCOPE", "QUAD"].includes(text));
  assert.equal(words.length, 5);
  const middle = ({ left, right }: Written): number => (left + right) / 2;
  const button = middle(words[1]!) - middle(words[0]!) - 3;
  for (const { text, left, right } of words) assert.ok(right - left <= button, `${text}: ${right - left} on a button of ${button}`);
});

test("on the vinyl a long title takes two lines and says when it was cut", async () => {
  const playing = await mount("VinylSendspin", 390, 760);
  await settled();
  playing.frame();
  const title = playing.seen.texts.map(({ text }) => text).filter((text) => text !== TRACK.artist);
  assert.ok(title.length === 2 && TRACK.title.startsWith(title[0]!), String(title));
  assert.ok(title.join(" ") === TRACK.title || title[1]!.endsWith("…"), String(title));
});

test("the sphere and the icons look the same on the largest screens, not torn apart", async () => {
  const { random } = Math;
  /** How far from the middle its lines reach, in parts of the window's shorter side. */
  const reach = async (name: string, width: number, height: number): Promise<number> => {
    let state = 7;
    Math.random = () => (state = (state * 16807) % 2147483647) / 2147483647;
    const playing = await mount(name, width, height);
    let far = 0;
    for (let index = 0; index < 400; index += 1) {
      // Without the sparks, which do fly off: they come with the treble.
      playing.frame({ spectrum: () => new Uint8Array(256).map((_, bin) => (bin < 40 ? 255 : 0)) });
      for (const [x, y] of playing.seen.points) far = Math.max(far, Math.abs(x - width / 2) / height, Math.abs(y - height / 2) / height);
    }
    playing.instance.dispose();
    return far;
  };
  try {
    for (const name of ["PolySphere", "Icons"]) {
      const window = await reach(name, 1280, 720);
      assert.ok(window > 0.1, name);
      for (const [width, height] of [[2560, 1440], [3840, 2160]] as const) {
        const screen = await reach(name, width, height);
        assert.ok(screen < window * 1.1, `${name}: ${screen} on ${width} × ${height}, ${window} on 1280 × 720`);
      }
    }
  } finally {
    Math.random = random;
  }
});

test("a spark of Fireworks Show crackles for a frame, and never grows", async () => {
  const sizes: InstanceType<typeof THREE.BufferAttribute>[] = [];
  const own = THREE.BufferGeometry.prototype.setAttribute;
  THREE.BufferGeometry.prototype.setAttribute = function (name: string, attribute: never) {
    if (name === "size") sizes.push(attribute);
    return own.call(this, name, attribute) as never;
  } as never;
  const playing = await mount("FireworksShow", 1280, 720);
  THREE.BufferGeometry.prototype.setAttribute = own;
  const largest = (): number => Math.max(...sizes.map(({ array }) => Math.max(...array)));
  const beat = (index: number) => ({ beat: { ...voltvizFrame().beat, isBeat: index % 30 === 0, sinceBeat: (index % 30) / 60, confidence: 0 } });
  for (let index = 0; index < 240; index += 1) playing.frame({ ...loud(200, 256), ...beat(index) });
  let noise = 0;
  for (let index = 0; index < 120; index += 1) {
    playing.frame({ ...loud(255, 256), ...beat(index) });
    noise = Math.max(noise, largest());
  }
  assert.ok(noise > 6 && noise <= 24, `${noise} at the loudest`);
  playing.frame(loud(60, 256));
  assert.ok(largest() <= 12, `${largest()} after it`);
});

test("Defqon Mainstage shakes with a loud bass only, and has lasers on both sides", async () => {
  const cameras: InstanceType<typeof THREE.PerspectiveCamera>[] = [];
  const own = THREE.PerspectiveCamera.prototype.updateProjectionMatrix;
  THREE.PerspectiveCamera.prototype.updateProjectionMatrix = function () { cameras.push(this); own.call(this); };
  const placed: number[] = [];
  const setMatrixAt = THREE.InstancedMesh.prototype.setMatrixAt;
  THREE.InstancedMesh.prototype.setMatrixAt = function (index: number, matrix: InstanceType<typeof THREE.Matrix4>) {
    placed.push(matrix.elements[12]!);
    setMatrixAt.call(this, index, matrix);
  };
  const playing = await mount("DefqonMainstage", 1280, 720);
  THREE.PerspectiveCamera.prototype.updateProjectionMatrix = own;
  const camera = cameras.at(-1)!;
  const shake = (level: number): number => {
    let most = 0;
    for (let index = 0; index < 120; index += 1) {
      const before = camera.position.x;
      playing.frame(loud(level, 256));
      if (index > 60) most = Math.max(most, Math.abs(camera.position.x - before));
    }
    return most;
  };
  assert.ok(shake(128) < 0.01, "a quiet bass");
  assert.ok(shake(255) > 0.2, "a loud one");
  assert.ok(Math.min(...placed) < -50 && Math.max(...placed) > 50, `${Math.min(...placed)}…${Math.max(...placed)}`);
  THREE.InstancedMesh.prototype.setMatrixAt = setMatrixAt;
});
