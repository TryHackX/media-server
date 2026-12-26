import assert from "node:assert/strict";
import { test } from "node:test";

const { MscopesAudio } = await import("./audio.ts");

const RATE = 48_000;
const SECONDS = 8;

/** A kick every half second and a snare between two of them, over a quiet hum. */
function drums(seconds: number): number {
  if (seconds < 0) return 0;
  const kick = seconds % 0.5;
  const snare = (seconds + 0.25) % 0.5;
  // The same noise for the same moment, whichever frame reads it.
  const noise = Math.sin(Math.round(seconds * RATE) * 12.9898) * 43758.5453;
  return 0.7 * Math.exp(-kick * 22) * Math.sin(2 * Math.PI * 55 * kick)
    + 0.35 * Math.exp(-snare * 30) * (2 * (noise - Math.floor(noise)) - 1) + 0.01 * Math.sin(2 * Math.PI * 220 * seconds);
}

/** The hits heard at `fps` frames a second from an analyser that keeps `kept` samples: right ones and false ones. */
function heard(fps: number, kept: number): Record<"kick" | "snare", { right: number; wrong: number }> {
  let now = 0;
  const node = {
    fftSize: kept, context: { sampleRate: RATE, get currentTime() { return now; } },
    getFloatTimeDomainData(out: Float32Array) { for (let at = 0; at < out.length; at += 1) out[at] = drums(now - (out.length - at) / RATE); }
  };
  const analyser = { node, update() {} };
  const audio = new MscopesAudio(analyser as never);
  audio.timeSource = () => now * 1000;
  const hits = { kick: { right: 0, wrong: 0 }, snare: { right: 0, wrong: 0 } };
  for (let frame = 1; frame <= SECONDS * fps; frame += 1) {
    now = frame / fps;
    analyser.update();
    const { kickHit, snareHit } = audio.frame();
    // How long ago each drum was struck, at the latest.
    if (kickHit) hits.kick[now % 0.5 < 0.2 ? "right" : "wrong"] += 1;
    if (snareHit) hits.snare[(now + 0.25) % 0.5 < 0.2 ? "right" : "wrong"] += 1;
  }
  return hits;
}

test("the drums are heard as well at 20 frames a second as at 60", () => {
  const all = SECONDS * 2;
  for (const fps of [60, 30, 20]) {
    const hits = heard(fps, 4096);
    for (const drum of ["kick", "snare"] as const) {
      assert.ok(hits[drum].right >= all - 2 && hits[drum].wrong <= 1, `${drum} at ${fps}: ${JSON.stringify(hits[drum])} of ${all}`);
    }
  }
});

test("where samples are missed all the same, no drum is heard that was not there", () => {
  for (const fps of [30, 20]) {
    const { kick, snare } = heard(fps, 1024);
    assert.ok(kick.wrong <= 1 && snare.wrong <= 1, `${fps}: ${JSON.stringify({ kick, snare })}`);
  }
});
