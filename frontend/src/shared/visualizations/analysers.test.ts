import assert from "node:assert/strict";
import { test } from "node:test";

import { giveAnalyser, giveProcessor, takeAnalyser, takeProcessor } from "./analysers.ts";

/** A context whose nodes know what is connected to them; it counts the ones it made. */
function sound() {
  const made = { analysers: 0, processors: 0 };
  const node = (context: object, more: object = {}) => ({
    context, targets: new Map<object, number>(), sizes: [] as number[],
    connect(target: object, output = 0) { this.targets.set(target, output); return target; },
    disconnect(target?: object) {
      if (!target) this.targets.clear();
      else if (!this.targets.delete(target)) throw new DOMException("not connected", "InvalidAccessError");
    },
    get fftSize() { return this.sizes.at(-1) ?? 2048; },
    set fftSize(size: number) { this.sizes.push(size); },
    ...more
  });
  const context = {
    createAnalyser: () => { made.analysers += 1; return node(context); },
    createScriptProcessor: () => { made.processors += 1; return node(context, { onaudioprocess: null }); }
  };
  return { made, context: context as never, source: () => node(context) as unknown as AudioNode & { targets: Map<object, number> } };
}

test("a thousand visualizers share the few analysers in use at once", () => {
  const { made, source } = sound();
  const player = source();
  let playing = [takeAnalyser(player, 2048, 0.8), takeAnalyser(player, 512, 0)];
  for (let change = 0; change < 1000; change += 1) {
    const [oldest] = playing;
    playing = [playing[1]!, takeAnalyser(player, 256 << (change % 5), change % 2 ? 0.5 : 0.8)];
    giveAnalyser(player, oldest!);
    assert.equal(new Set(playing).size, 2, "never one node in two places");
    assert.deepEqual([...player.targets.keys()].sort(), [...playing].sort());
  }
  assert.ok(made.analysers <= 3, `${made.analysers} made`);
});

test("a borrowed analyser hears what it is told, as a new one would", () => {
  const { source } = sound();
  const [first, second] = [source(), source()];
  const node = takeAnalyser(first, 1024, 0.5) as AnalyserNode & { sizes: number[] };
  node.minDecibels = -90;
  node.maxDecibels = -22;
  giveAnalyser(first, node);
  giveAnalyser(first, node);
  assert.equal(first.targets.size, 0);
  const again = takeAnalyser(second, 1024, 0, 1) as typeof node;
  assert.equal(again, node);
  assert.deepEqual(again.sizes.slice(-2), [32, 1024], "another size in between empties its memory");
  assert.deepEqual([again.smoothingTimeConstant, again.minDecibels, again.maxDecibels, second.targets.get(again)], [0, -100, -30, 1]);
  assert.notEqual(takeAnalyser(second, 1024, 0), node, "given back twice, it is still one");
});

test("one processor serves every engine that comes after another", () => {
  const { made, context } = sound();
  const node = takeProcessor(context);
  node.onaudioprocess = () => undefined;
  giveProcessor(node);
  assert.equal(node.onaudioprocess, null);
  assert.equal(takeProcessor(context), node);
  assert.notEqual(takeProcessor(context), node);
  assert.equal(made.processors, 2);
});
