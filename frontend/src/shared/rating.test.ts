import assert from "node:assert/strict";
import { test } from "node:test";

import { clock, settled } from "../../scripts/test-fakes.mjs";
import { stub } from "../../scripts/test-hooks.mjs";

const said: string[] = [];
stub(new URL("./api.ts", import.meta.url), { failureText: (_error: unknown, fallback: string) => fallback });
stub(new URL("./toast.ts", import.meta.url), { showToast: (text: string) => { said.push(text); } });
const { ratingPicker } = await import("./rating.ts");

/** Presses keys on the stars of an account that gave `own`; what was asked to be saved. */
async function pressed(own: number | null, keys: string[], save: () => Promise<void> = async () => undefined): Promise<{ saved: (number | null)[]; stars: HTMLElement }> {
  const saved: (number | null)[] = [];
  const picker = ratingPicker({ own, average: 4.3, summary: "", ariaLabel: "Ocena", onSelect: (value) => { saved.push(value); return save(); } });
  const stars = picker.querySelector<HTMLElement>(".rating-picker__stars")!;
  for (const key of keys) stars.dispatchEvent(Object.assign(new Event("keydown", { cancelable: true, bubbles: true }), { key }));
  await clock.step(1000);
  await settled();
  return { saved, stars };
}

test("keys take a rating back only when they are asked to", async () => {
  const cases: [number | null, string[], (number | null)[]][] = [
    [4, ["ArrowRight", "ArrowLeft"], []], [5, ["ArrowRight"], []], [5, ["End"], []], [3, ["Enter"], []], [null, ["Enter"], []], [null, [" "], []],
    [3, ["5"], [5]], [3, ["ArrowRight", "Enter"], [3.5]], [null, ["ArrowRight"], [0.5]], [4, ["Delete"], [null]], [4, ["Backspace"], [null]], [null, ["Delete"], []]
  ];
  for (const [own, keys, expected] of cases) assert.deepEqual((await pressed(own, keys)).saved, expected, `${own} ${keys.join(" ")}`);
});

test("without a rating of one's own the average is drawn and not said to be one", async () => {
  const { stars } = await pressed(null, []);
  assert.equal(stars.getAttribute("aria-valuenow"), "0");
  assert.equal(stars.getAttribute("aria-valuetext"), "Brak oceny, średnia 4,3");
});

test("a rating that was not saved is taken off the stars and said", async () => {
  said.length = 0;
  const { saved, stars } = await pressed(2, ["4"], () => Promise.reject(new Error("500")));
  assert.deepEqual([saved, said], [[4], ["Nie udało się zapisać oceny."]]);
  assert.equal(stars.getAttribute("aria-valuenow"), "2");
});
