import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { FakeCanvas, FakeNode, forget, voltvizFrame } from "../../../scripts/test-fakes.mjs";

const THREE = await import("three");
const { default: HexGlobe } = await import("./voltviz/visualizers/impl/HexGlobe.ts");

beforeEach(() => { forget(); });

/** Hex Globe playing music whose loudness never stands still, `time` seconds after it started. */
async function globe() {
  const container = new FakeNode();
  const settings = { sensitivity: 1, scale: 1, speed: 1, hueShift: 0 };
  const instance = await HexGlobe({ container, width: 800, height: 400, dpr: 1, settings, metadata: null } as never);
  const seen: boolean[] = [];
  let switched = 0;
  const own = THREE.BatchedMesh.prototype.setVisibleAt;
  THREE.BatchedMesh.prototype.setVisibleAt = function (id: number, visible: boolean) {
    if (seen[id] !== undefined && seen[id] !== visible) switched += 1;
    seen[id] = visible;
    return own.call(this, id, visible);
  };
  const { state } = (container.children[0] as unknown as FakeCanvas).gl!;
  return {
    /** Clouds that came or went, and draws, a frame, over four seconds of music from `from` on. */
    watch(from: number): { switched: number; draws: number } {
      const frame = (index: number): void => {
        const loud = 60 + 40 * Math.sin(index * 0.7);
        const audio = voltvizFrame({ spectrum: () => new Uint8Array(128).fill(loud) });
        instance.frame({ audio, settings, metadata: null, time: from + index / 60, dt: 1 / 60, width: 800, height: 400, dpr: 1 } as never);
      };
      for (let index = 0; index < 60; index += 1) frame(index);
      switched = 0;
      const before = state.draws;
      for (let index = 60; index < 300; index += 1) frame(index);
      return { switched: switched / 240, draws: (state.draws - before) / 240 };
    },
    close() {
      THREE.BatchedMesh.prototype.setVisibleAt = own;
      instance.dispose();
    }
  };
}

test("Hex Globe's clouds drift as calmly after half an hour as at the start, in a handful of draws", async () => {
  const playing = await globe();
  const start = playing.watch(0);
  const later = playing.watch(1800);
  playing.close();
  assert.ok(start.switched > 0, "they do drift");
  assert.ok(later.switched < start.switched * 1.5, `${later.switched} clouds a frame come or go after half an hour, ${start.switched} at the start`);
  assert.ok(start.draws > 0 && start.draws < 40, `${start.draws} draws a frame`);
});
