import assert from "node:assert/strict";
import { test } from "node:test";

const { NodeAnalyser } = await import("./analyser.ts");

const RATE = 44_100;

/** How many of a kick drum's beats are found in thirty seconds, drawn `fps` times a second. */
function found(tempo: number, fps: number): number {
  let now = 0;
  const kick = (seconds: number): number => {
    const since = seconds % (60 / tempo);
    return seconds < 0 ? 0 : 0.8 * Math.exp(-since * 14) * Math.sin(2 * Math.PI * 55 * since) + 0.03 * Math.sin(2 * Math.PI * 440 * seconds);
  };
  const analyser = new NodeAnalyser({
    context: { sampleRate: RATE }, fftSize: 2048,
    getFloatTimeDomainData: (out: Float32Array) => { for (let at = 0; at < out.length; at += 1) out[at] = kick(now - (out.length - at) / RATE); }
  } as never);
  let beats = 0;
  for (let frame = 1; frame <= 30 * fps; frame += 1) {
    now = frame / fps;
    analyser.update(1000 + now * 1000);
    if (analyser.isBeat()) beats += 1;
  }
  return beats;
}

test("a beat is a beat on a slow screen too", () => {
  for (const tempo of [90, 120, 140, 174]) {
    const all = tempo / 2;
    for (const fps of [60, 30, 20]) {
      const beats = found(tempo, fps);
      assert.ok(beats >= all * 0.85 && beats <= all * 1.05, `${tempo} a minute, ${fps} frames: ${beats} of ${all}`);
    }
  }
});
