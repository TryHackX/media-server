import assert from "node:assert/strict";
import test from "node:test";

const { decimate, rateFactor, scaledFftSize, stereoTap } = await import("./audio-rate.ts");

test("44.1 and 48 kHz are read as they are, faster contexts down to them", () => {
  assert.equal(rateFactor(44100), 1);
  assert.equal(rateFactor(48000), 1);
  assert.equal(rateFactor(88200), 2);
  assert.equal(rateFactor(96000), 2);
  assert.equal(rateFactor(176400), 4);
  assert.equal(rateFactor(192000), 4);
  // Below 44.1 kHz nothing is stretched either.
  assert.equal(rateFactor(22050), 1);
});

test("the analyser grows with the factor, up to what an AnalyserNode takes", () => {
  assert.equal(scaledFftSize(1024, 1), 1024);
  assert.equal(scaledFftSize(1024, 4), 4096);
  assert.equal(scaledFftSize(16384, 4), 32768);
});

test("decimating keeps the newest samples, each the mean of its neighbours", () => {
  const source = new Float32Array([9, 9, 1, 3, 5, 7, -2, -4]);
  assert.deepEqual([...decimate(source, 2, new Float32Array(3))], [2, 6, -3]);
  // Factor 1: the newest samples unchanged.
  assert.deepEqual([...decimate(source, 1, new Float32Array(3))], [7, -2, -4]);
  // Bytes are rounded, not cut: (128 + 131) / 2 = 129.5 → 130.
  const bytes = new Uint8Array([128, 131, 100, 101]);
  assert.deepEqual([...decimate(bytes, 2, new Uint8Array(2))], [130, 101]);
});

test("a sine read at 192 kHz comes out as the same sine at 48 kHz", () => {
  const rate = 192000;
  const factor = rateFactor(rate);
  const raw = new Float32Array(4096);
  for (let index = 0; index < raw.length; index += 1) raw[index] = Math.sin((2 * Math.PI * 100 * index) / rate);
  const out = decimate(raw, factor, new Float32Array(576));
  // 576 samples at 48 kHz: 12 ms, 1.2 periods of 100 Hz — as Winamp's 576 at 44.1 kHz were.
  const crossings = out.reduce((count, value, index) => count + (index && Math.sign(value) !== Math.sign(out[index - 1]!) ? 1 : 0), 0);
  assert.ok(crossings >= 2 && crossings <= 3, `crossings ${crossings}`);
  assert.ok(Math.max(...out) > 0.95);
});

test("samples that are no numbers are silence, and what follows them is heard again", () => {
  const damaged = new Float32Array([0.5, Number.NaN, Number.POSITIVE_INFINITY, 0.25]);
  assert.deepEqual([...decimate(damaged, 1, new Float32Array(4))], [0.5, 0, 0, 0.25]);
  assert.deepEqual([...decimate(damaged, 2, new Float32Array(2))], [0.25, 0.125]);
});

/** As much of Web Audio as decides what an analyser hears: channels pass on, mixed as the node taking them says. */
class Piece {
  channelCount = 2;
  channelCountMode = "max";
  channelInterpretation = "speakers";
  fftSize = 2048;
  smoothingTimeConstant = 0.8;
  #from: { piece: Piece; output: number }[] = [];
  readonly #make: (heard: number[]) => number[][];
  readonly context: object;
  constructor(context: object, make: (heard: number[]) => number[][] = (heard) => [heard]) {
    this.context = context;
    this.#make = make;
  }
  connect(to: Piece, output = 0): Piece { to.#from.push({ piece: this, output }); return to; }
  disconnect(to?: Piece): void { if (to) to.#from = to.#from.filter(({ piece }) => piece !== this); }
  get outputs(): number[][] { return this.#make(this.heard); }
  get heard(): number[] {
    const [source] = this.#from;
    const channels = source ? source.piece.outputs[source.output] ?? [] : [];
    return channels.length === 1 && this.channelCountMode === "explicit" && this.channelCount === 2 ? [channels[0]!, channels[0]!] : channels;
  }
}

test("a mono track is heard on both sides, a stereo one as it is, and closing lets go of it", () => {
  const context: Record<string, unknown> = {};
  Object.assign(context, {
    createAnalyser: () => new Piece(context), createGain: () => new Piece(context),
    createChannelSplitter: () => new Piece(context, (heard) => [[heard[0] ?? 0], [heard[1] ?? 0]])
  });
  for (const [track, left, right] of [[[0.5], 0.5, 0.5], [[0.5, -0.25], 0.5, -0.25]] as const) {
    const player = new Piece(context, () => [[...track]]);
    const tap = stereoTap(player as never, 1024);
    const heard = (node: AnalyserNode): number => (node as unknown as Piece).heard[0] ?? 0;
    assert.deepEqual([heard(tap.left), heard(tap.right)], [left, right], `${track.length} channels`);
    assert.deepEqual([tap.left.fftSize, tap.right.smoothingTimeConstant], [1024, 0]);
    tap.disconnect();
    assert.deepEqual([heard(tap.left), heard(tap.right)], [0, 0]);
  }
});
