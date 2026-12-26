import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { FakeNode, forget, settled } from "../../../scripts/test-fakes.mjs";

const { PresetChoice } = await import("./choice.ts");
const { FadingStage, startedLayer } = await import("./stage.ts");

const FADE = 1200;
let visualizers = 0;
beforeEach(() => { forget(); });

/** How `ease` moves an element's opacity over the fade. */
const ease = (part: number): number => {
  const bezier = (a: number, b: number, u: number): number => 3 * a * u * (1 - u) ** 2 + 3 * b * u * u * (1 - u) + u ** 3;
  let [low, high] = [0, 1];
  for (let step = 0; step < 40; step += 1) {
    const middle = (low + high) / 2;
    if (bezier(0.25, 0.25, middle) < Math.min(1, part)) low = middle;
    else high = middle;
  }
  return bezier(0.1, 1, low);
};

/** A stage whose presets are plain white boxes, and what of its light reaches the listener. */
function stageOf(members: string[], options: { broken?: Set<string>; warmup?: number } = {}) {
  const failures: string[] = [];
  const made: { id: string; frames: number; dropped: number; element: FakeNode; seenAt: number }[] = [];
  const choice = new PresetChoice({
    visualizer: `stage-${visualizers += 1}`, key: "test", options: {}, seconds: 30, members: () => members, changed: () => undefined
  });
  const stage = new FadingStage("test-stage", FADE, (id: string) => { failures.push(id); choice.fail(id); }, options.warmup);
  const start = (id: string): void => {
    const layer = { id, frames: 0, dropped: 0, element: new FakeNode("canvas"), seenAt: 0 };
    made.push(layer);
    stage.enter({
      id,
      element: layer.element as never,
      paint() {
        if (options.broken?.has(id)) throw new Error("broken");
        layer.frames += 1;
        return true;
      },
      drop() { layer.dropped += 1; }
    });
  };
  let now = 1000;
  let darkest = 1;
  const run = (ms: number): void => {
    for (const until = now + ms; now < until; now += 10) {
      stage.play(choice, now, start);
      let dark = 1;
      for (const child of (stage.element as unknown as FakeNode).children) {
        const layer = made.find((each) => child.contains(each.element))!;
        if (!child.classList.contains("is-visible")) continue;
        layer.seenAt ||= now;
        dark *= 1 - ease((now - layer.seenAt) / FADE);
      }
      darkest = Math.min(darkest, 1 - dark);
    }
  };
  return { choice, stage, run, made, failures, darkest: () => darkest, bright: () => { darkest = 1; }, children: () => stage.element.children.length };
}

test("the next preset draws unseen, fades in over the one on screen, and only then does that one go", () => {
  const { choice, run, made, children } = stageOf(["a", "b"]);
  choice.choose("a");
  run(2000);
  choice.choose("b");
  run(20);
  assert.equal(choice.current, "b");
  run(FADE / 2);
  assert.deepEqual([made[0]!.dropped, children()], [0, 2]);
  run(FADE);
  assert.deepEqual([made[0]!.dropped, made[1]!.dropped, children()], [1, 0, 1]);
});

test("stepping quickly through the list never darkens the screen", () => {
  for (const pause of [150, 300, 330, 600]) {
    const { choice, run, made, darkest, bright, children } = stageOf(["a", "b", "c", "d", "e"]);
    choice.choose("a");
    run(3000);
    bright();
    for (let step = 0; step < 4; step += 1) {
      choice.next();
      run(pause);
    }
    run(3000);
    assert.ok(darkest() > 0.97, `${pause} ms: ${darkest()}`);
    assert.equal(choice.current, "e");
    assert.equal(children(), 1);
    assert.deepEqual(made.map((layer) => layer.dropped), [1, 1, 1, 1, 0]);
  }
});

test("a preset whose first frame fails goes at once, one on screen only after thirty in a row", () => {
  const broken = new Set(["b"]);
  const { choice, run, failures, made } = stageOf(["a", "b", "c"], { broken });
  choice.choose("a");
  run(2000);
  choice.choose("b");
  run(100);
  assert.deepEqual(failures, ["b"]);
  assert.equal(made.filter((layer) => layer.id === "b").length, 1, "made once, not thirty times a second");
  choice.choose("a");
  run(3000);
  broken.add("a");
  run(200);
  broken.delete("a");
  run(200);
  assert.deepEqual(failures, ["b"], "a few bad frames are forgiven");
  broken.add("a");
  run(400);
  assert.deepEqual(failures, ["b", "a"]);
  run(3000);
  assert.equal(choice.current, "c");
});

test("what is still being fetched is closed if nobody waits for it when it comes", async () => {
  const closed: string[] = [];
  let arrive!: (value: string) => void;
  const layer = startedLayer("a", new FakeNode() as never, new Promise<string>((resolve) => { arrive = resolve; }), {
    paint: () => undefined, close: (made: string) => { closed.push(made); }
  });
  assert.equal(layer.paint(1), false);
  layer.drop();
  arrive("late");
  await settled();
  assert.deepEqual(closed, ["late"]);
  const failed = startedLayer("b", new FakeNode() as never, Promise.reject(new Error("no")), { paint: () => undefined, close: () => undefined });
  await settled();
  assert.throws(() => failed.paint(2), /no/);
});
