import assert from "node:assert/strict";
import { test } from "node:test";

import { fakeAnalyser, music } from "../../../scripts/test-fakes.mjs";

const { AudioEngine } = await import("./voltviz/audio/AudioEngine.ts");
const { AnalysisCore } = await import("./voltviz/audio/host/analysisCore.ts");

/** The beats heard in twelve seconds of a band at 120 BPM, once the tempo is found. */
function beats(rate: number): number[] {
  const { left, right } = music(12, 120, { parts: ["kick", "snare", "hats", "bass"], rate });
  const heard: number[] = [];
  const core = new AnalysisCore(rate, (message) => {
    if (message.type === "analysis") for (const event of message.events) if (event.type === "beat") heard.push(event.time);
  });
  for (let at = 0; at + 128 <= left.length; at += 128) core.process([left.subarray(at, at + 128), right.subarray(at, at + 128)], 128, at / rate);
  return heard.filter((time) => time > 6);
}

test("the beats fall on the kicks, whatever the sound card's rate", () => {
  for (const rate of [44_100, 48_000, 96_000, 192_000]) {
    const heard = beats(rate);
    assert.ok(heard.length >= 11 && heard.length <= 13, `${rate} Hz: ${heard.length} beats in six seconds`);
    for (const time of heard) assert.ok(Math.abs(time * 2 - Math.round(time * 2)) < 0.12, `${rate} Hz: a beat at ${time.toFixed(3)} s`);
  }
});

test("the engine taps the player's sound once, however often it rests, and lets go of nothing but its taps", async () => {
  const node = fakeAnalyser() as unknown as { context: { close(): void }; connect(target: unknown): unknown; disconnect(target?: unknown): void };
  const taps: unknown[] = ["the loudspeakers"];
  node.context.close = () => assert.fail("the player's sound was closed");
  node.connect = (target) => { taps.push(target); return target; };
  node.disconnect = (target) => {
    const at = taps.indexOf(target);
    assert.ok(at > 0, "it let go of what is not its own");
    taps.splice(at, 1);
  };
  const engine = await AudioEngine.attach(node as never, { autoGain: false });
  const own = [...taps];
  assert.equal(own.length, 3);
  for (let turn = 0; turn < 3; turn += 1) {
    engine.suspend();
    engine.suspend();
    assert.deepEqual(taps, ["the loudspeakers"]);
    engine.resume();
    engine.resume();
    assert.deepEqual(taps, own);
  }
  engine.frame();
  engine.dispose();
  engine.dispose();
  engine.resume();
  assert.deepEqual(taps, ["the loudspeakers"]);
});
